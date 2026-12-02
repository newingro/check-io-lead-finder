"use server";

import { revalidatePath } from "next/cache";
import { z } from "zod";
import { BrevoError, brevoSend, isBrevoConfigured } from "@/lib/brevo";
import { publicBaseUrl } from "@/lib/env";
import { renderEmailHtml, renderEmailText, sendSchema } from "@/lib/email";
import { requireMember } from "@/lib/member";
import { createClient } from "@/lib/supabase/server";

export type EmailActionResult = { ok: true } | { ok: false; error: string };

const NOT_OWNER: EmailActionResult = { ok: false, error: "Solo il titolare invia le email." };

function prenotaError(code: string | undefined): string {
  switch (code) {
    case "54000":
      return "Limite di email di oggi raggiunto. Riprova domani o alza il limite nelle Impostazioni.";
    case "P0002":
      return "Questa email non è più da inviare (già inviata o scartata). Ricarica la pagina.";
    case "22023":
      return "Oggetto o testo non validi.";
    case "42501":
      return "Solo il titolare invia le email.";
    default:
      return "Invio non riuscito. Riprova.";
  }
}

/** Invia un'email in coda: prenota (limite e controlli nel database), Brevo, poi registra l'esito. */
export async function sendQueuedEmail(input: { id: string; subject: string; body: string }): Promise<EmailActionResult> {
  const member = await requireMember();
  if (member.role !== "titolare") return NOT_OWNER;
  const parsed = sendSchema.safeParse(input);
  if (!parsed.success) return { ok: false, error: parsed.error.issues[0]?.message ?? "Email non valida." };
  if (!isBrevoConfigured()) return { ok: false, error: "Manca la chiave di Brevo sul server (BREVO_API_KEY)." };

  const supabase = await createClient();
  const { id, subject, body } = parsed.data;
  const { data, error } = await supabase.rpc("email_prenota", { p_id: id, p_subject: subject, p_body: body });
  if (error) return { ok: false, error: prenotaError(error.code) };
  const row = (Array.isArray(data) ? data[0] : null) as { to_email: string; unsubscribe_token: string; property_name: string } | null;
  if (!row) {
    revalidatePath("/email");
    return { ok: false, error: "Questo indirizzo ha chiesto di non essere contattato: l'email è stata scartata." };
  }

  const base = publicBaseUrl();
  const unsubscribeUrl = `${base}/disiscrizione/${row.unsubscribe_token}`;
  let messageId: string | null = null;
  let failure: string | null = null;
  try {
    messageId = await brevoSend({
      to: row.to_email,
      subject,
      html: renderEmailHtml(body, row.property_name, unsubscribeUrl),
      text: renderEmailText(body, row.property_name, unsubscribeUrl),
      senderName: `${member.name} · CHECK-iO`,
      oneClickUnsubscribeUrl: `${base}/api/disiscrizione/${row.unsubscribe_token}`,
    });
  } catch (sendError) {
    failure = sendError instanceof BrevoError ? sendError.message : "Brevo non risponde. Riprova tra poco.";
  }
  const { error: saveError } = await supabase.rpc("email_esito", {
    p_id: id,
    p_message_id: messageId ?? "",
    p_error: failure,
  });
  revalidatePath("/email");
  revalidatePath("/memoria");
  if (failure) return { ok: false, error: failure };
  if (saveError) {
    return { ok: false, error: "Email inviata, ma l'esito non è stato salvato: non rimandarla e avvisa chi gestisce il gestionale." };
  }
  return { ok: true };
}

export async function discardQueuedEmail(id: string): Promise<EmailActionResult> {
  const member = await requireMember();
  if (member.role !== "titolare") return NOT_OWNER;
  if (!z.uuid().safeParse(id).success) return { ok: false, error: "Email non valida." };
  const supabase = await createClient();
  const { error } = await supabase.rpc("email_scarta", { p_id: id });
  if (error) return { ok: false, error: error.code === "P0002" ? "Questa email non è più in coda. Ricarica la pagina." : "Operazione non riuscita. Riprova." };
  revalidatePath("/email");
  revalidatePath("/memoria");
  return { ok: true };
}
