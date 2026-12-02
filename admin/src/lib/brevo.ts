import "server-only";
import { BREVO_TAG, SENDER_EMAIL, usefulEvents } from "@/lib/email";

/**
 * Invio con Brevo (API transazionale). La chiave sta solo nelle variabili del server (BREVO_API_KEY).
 * Documentazione: https://developers.brevo.com/reference/sendtransacemail
 */
const API = "https://api.brevo.com/v3";
const TIMEOUT_MS = 15_000;

export class BrevoError extends Error {}

export function isBrevoConfigured() {
  return Boolean(process.env.BREVO_API_KEY);
}

function headers() {
  const key = process.env.BREVO_API_KEY;
  if (!key) throw new BrevoError("Manca la chiave di Brevo sul server (BREVO_API_KEY).");
  return { "api-key": key, accept: "application/json", "content-type": "application/json" };
}

/** Messaggio comprensibile dall'errore di Brevo (il testo di Brevo non contiene segreti). */
function explain(status: number, message: string): string {
  const text = message.toLowerCase();
  if (status === 401 || text.includes("key not found") || text.includes("unauthorized")) {
    return "Brevo non accetta la chiave API: controlla BREVO_API_KEY su Vercel.";
  }
  if (text.includes("sender") || text.includes("domain")) {
    return `Brevo non accetta ancora il mittente ${SENDER_EMAIL}: verifica il mittente e autentica il dominio check-io.it su Brevo.`;
  }
  if (status === 402 || text.includes("credit") || text.includes("limit")) {
    return "Brevo ha raggiunto il limite di invii del piano: riprova domani.";
  }
  if (text.includes("blocked") || text.includes("blacklist")) {
    return "Brevo ha bloccato questo indirizzo (si era già disiscritto o è rimbalzato).";
  }
  return `Brevo ha rifiutato l'invio (${status}${message ? `: ${message.slice(0, 160)}` : ""}).`;
}

export interface BrevoMessage {
  to: string;
  subject: string;
  html: string;
  text: string;
  senderName: string;
  oneClickUnsubscribeUrl: string;
}

/** Invia un'email e restituisce l'identificativo del messaggio di Brevo. */
export async function brevoSend(message: BrevoMessage): Promise<string> {
  let response: Response;
  try {
    response = await fetch(`${API}/smtp/email`, {
      method: "POST",
      headers: headers(),
      cache: "no-store",
      signal: AbortSignal.timeout(TIMEOUT_MS),
      body: JSON.stringify({
        sender: { name: message.senderName, email: SENDER_EMAIL },
        replyTo: { name: "CHECK-iO", email: SENDER_EMAIL },
        to: [{ email: message.to }],
        subject: message.subject,
        htmlContent: message.html,
        textContent: message.text,
        headers: {
          "List-Unsubscribe": `<${message.oneClickUnsubscribeUrl}>, <mailto:${SENDER_EMAIL}?subject=Disiscrizione>`,
          "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
        tags: [BREVO_TAG],
      }),
    });
  } catch (error) {
    if (error instanceof BrevoError) throw error;
    throw new BrevoError("Brevo non risponde. Riprova tra poco.");
  }
  const data = (await response.json().catch(() => null)) as { messageId?: unknown; message?: unknown } | null;
  if (!response.ok) {
    throw new BrevoError(explain(response.status, typeof data?.message === "string" ? data.message : ""));
  }
  if (typeof data?.messageId !== "string" || !data.messageId) {
    throw new BrevoError("Brevo non ha confermato l'invio.");
  }
  return data.messageId;
}

/** Esiti degli ultimi 30 giorni (consegnate, aperte, rimbalzi, spam, disiscrizioni). */
export async function brevoEvents(): Promise<Array<{ messageId: string; event: string }>> {
  const response = await fetch(`${API}/smtp/statistics/events?limit=2500&days=30&sort=desc`, {
    headers: headers(),
    cache: "no-store",
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  if (!response.ok) throw new BrevoError(`Esiti di Brevo non letti (${response.status}).`);
  return usefulEvents(await response.json().catch(() => null));
}
