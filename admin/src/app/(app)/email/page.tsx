import type { Metadata } from "next";
import Link from "next/link";
import { EmailQueue } from "@/components/email/EmailQueue";
import { Badge, Notice, PageHeader } from "@/components/ui";
import { isBrevoConfigured } from "@/lib/brevo";
import { EMAIL_STATUS_LABELS, EMAIL_SUBJECT, SENDER_EMAIL, buildEmailBody } from "@/lib/email";
import { loadEmailQueue, loadEmailToday, loadSentEmails, syncBrevoEvents } from "@/lib/email-data";
import { formatDateTime } from "@/lib/format";
import { requireOwner } from "@/lib/member";

export const metadata: Metadata = { title: "Email" };

const STATUS_TONE: Record<string, "neutral" | "ok" | "warn" | "off"> = {
  inviata: "neutral",
  consegnata: "ok",
  aperta: "ok",
  cliccata: "ok",
  rimbalzata: "warn",
  spam: "warn",
  disiscritto: "off",
};

export default async function EmailPage() {
  const member = await requireOwner();
  const syncProblem = await syncBrevoEvents();
  const [queue, sent, today] = await Promise.all([loadEmailQueue(), loadSentEmails(), loadEmailToday()]);
  const brevo = isBrevoConfigured();
  const limitReached = today.inviate >= today.limite;
  const items = queue.map((row) => ({
    id: row.id,
    property_id: row.property_id,
    property_name: row.property_name,
    to_email: row.to_email,
    status: row.status,
    error: row.error,
    subject: row.subject ?? EMAIL_SUBJECT,
    body: row.body ?? buildEmailBody({ struttura: row.property_name, nota: row.note, firmatario: member.name }),
    noteMissing: !row.note.trim(),
  }));

  return (
    <>
      <PageHeader
        title="Email"
        description={
          <>
            Primo contatto alle strutture con email e senza cellulare trovate dal radar. Leggi ogni email, correggila se serve e
            inviala: parte da {SENDER_EMAIL} con Brevo e le risposte arrivano lì.
          </>
        }
      />

      <div className="mb-8 space-y-3">
        {!brevo ? <Notice tone="error">Manca la chiave di Brevo sul server (BREVO_API_KEY su Vercel): l&apos;invio è spento.</Notice> : null}
        {syncProblem ? <Notice tone="info">{syncProblem}</Notice> : null}
        <Notice tone={limitReached ? "error" : "info"}>
          Oggi inviate <strong className="tabular-nums">{today.inviate}</strong> su{" "}
          <strong className="tabular-nums">{today.limite}</strong>
          {limitReached ? " — limite raggiunto, si riprende domani." : "."} Il limite si cambia nelle{" "}
          <Link href="/impostazioni" className="underline underline-offset-4">Impostazioni</Link>.
        </Notice>
      </div>

      <section aria-labelledby="da-inviare" className="mb-12">
        <h2 id="da-inviare" className="mb-4 text-lg font-semibold text-navy-900">
          Da inviare <span className="tabular-nums text-slate">({items.length})</span>
        </h2>
        <EmailQueue items={items} canSend={brevo && !limitReached} />
      </section>

      <section aria-labelledby="inviate">
        <h2 id="inviate" className="mb-4 text-lg font-semibold text-navy-900">
          Inviate <span className="tabular-nums text-slate">({sent.length})</span>
        </h2>
        {sent.length ? (
          <div className="card overflow-x-auto">
            <table className="w-full min-w-[40rem] text-left text-sm">
              <thead className="border-b border-line text-slate">
                <tr>
                  <th scope="col" className="px-4 py-3 font-semibold">Struttura</th>
                  <th scope="col" className="px-4 py-3 font-semibold">Indirizzo</th>
                  <th scope="col" className="px-4 py-3 font-semibold">Esito</th>
                  <th scope="col" className="px-4 py-3 font-semibold">Inviata</th>
                </tr>
              </thead>
              <tbody>
                {sent.map((row) => (
                  <tr key={row.id} className="border-b border-line last:border-0">
                    <td className="px-4 py-3 font-medium text-navy-900">
                      {row.property_id ? (
                        <Link href={`/memoria/${row.property_id}`} className="underline-offset-4 hover:underline">{row.property_name}</Link>
                      ) : (
                        row.property_name
                      )}
                    </td>
                    <td className="px-4 py-3 break-all text-slate">{row.to_email}</td>
                    <td className="px-4 py-3">
                      <Badge tone={STATUS_TONE[row.status] ?? "neutral"}>{EMAIL_STATUS_LABELS[row.status] ?? row.status}</Badge>
                    </td>
                    <td className="px-4 py-3 text-slate tabular-nums">
                      {formatDateTime(row.sent_at)}
                      {row.sent_by_name ? <span className="block text-xs">{row.sent_by_name}</span> : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Notice tone="info">Ancora nessuna email inviata.</Notice>
        )}
        <p className="hint mt-3">
          Gli esiti (consegnata, aperta, rimbalzata, spam, disiscritto) arrivano da Brevo a ogni apertura di questa pagina. Chi
          rimbalza, segnala spam o si disiscrive finisce tra chi non va contattato, da nessun canale.
        </p>
      </section>
    </>
  );
}
