import "server-only";
import { brevoEvents, isBrevoConfigured } from "@/lib/brevo";
import { createClient } from "@/lib/supabase/server";

export interface QueuedEmail {
  id: string;
  property_id: string | null;
  property_name: string;
  to_email: string;
  note: string;
  subject: string | null;
  body: string | null;
  status: "in_coda" | "errore" | "invio";
  error: string | null;
  queued_at: string;
}

export interface SentEmail {
  id: string;
  property_id: string | null;
  property_name: string;
  to_email: string;
  status: string;
  sent_at: string | null;
  sent_by_name: string | null;
  last_event_at: string | null;
}

export interface EmailToday {
  inviate: number;
  limite: number;
}

/** Email da inviare (e quelle con un errore da riprovare), dalla più vecchia. */
export async function loadEmailQueue(): Promise<QueuedEmail[]> {
  const supabase = await createClient();
  const { data } = await supabase
    .from("email_sends")
    .select("id, property_id, property_name, to_email, note, subject, body, status, error, queued_at")
    .in("status", ["in_coda", "errore", "invio"])
    .order("queued_at")
    .limit(100);
  return (data ?? []) as QueuedEmail[];
}

export async function loadSentEmails(): Promise<SentEmail[]> {
  const supabase = await createClient();
  const { data } = await supabase
    .from("email_sends")
    .select("id, property_id, property_name, to_email, status, sent_at, sent_by_name, last_event_at")
    .not("sent_at", "is", null)
    .order("sent_at", { ascending: false })
    .limit(200);
  return (data ?? []) as SentEmail[];
}

export async function loadEmailToday(): Promise<EmailToday> {
  const supabase = await createClient();
  const { data } = await supabase.rpc("email_oggi");
  const row = (Array.isArray(data) ? data[0] : data) as EmailToday | undefined;
  return { inviate: Number(row?.inviate ?? 0), limite: Number(row?.limite ?? 0) };
}

/**
 * Aggiorna gli esiti (consegnata, aperta, rimbalzata, spam, disiscritto) leggendoli da Brevo.
 * Si chiama solo se ci sono email degli ultimi 30 giorni ancora senza esito definitivo.
 * Restituisce un avviso da mostrare, oppure null.
 */
export async function syncBrevoEvents(): Promise<string | null> {
  if (!isBrevoConfigured()) return null;
  const supabase = await createClient();
  const since = new Date(Date.now() - 30 * 24 * 3600 * 1000).toISOString();
  const { count } = await supabase
    .from("email_sends")
    .select("id", { count: "exact", head: true })
    .in("status", ["inviata", "consegnata", "aperta", "cliccata"])
    .gte("sent_at", since);
  if (!count) return null;
  try {
    const events = await brevoEvents();
    if (events.length) {
      const { error } = await supabase.rpc("email_eventi", { p_events: events });
      if (error) return "Esiti di Brevo letti ma non salvati: riprova più tardi.";
    }
    return null;
  } catch {
    return "Esiti di Brevo non aggiornati in questo momento: riprova più tardi.";
  }
}
