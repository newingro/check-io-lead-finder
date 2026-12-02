"use client";

import Link from "next/link";
import { useState, useTransition } from "react";
import { Mail, Send, Trash2 } from "lucide-react";
import { discardQueuedEmail, sendQueuedEmail } from "@/app/(app)/email/actions";
import { Badge, Button, Notice } from "@/components/ui";

export interface QueueItem {
  id: string;
  property_id: string | null;
  property_name: string;
  to_email: string;
  status: "in_coda" | "errore" | "invio";
  error: string | null;
  subject: string;
  body: string;
  noteMissing: boolean;
}

type Confirm = "send" | "discard" | null;

function QueueCard({ item, canSend }: { item: QueueItem; canSend: boolean }) {
  const [subject, setSubject] = useState(item.subject);
  const [body, setBody] = useState(item.body);
  const [confirm, setConfirm] = useState<Confirm>(null);
  const [pending, startTransition] = useTransition();
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(
    item.status === "errore" && item.error ? { tone: "error", text: `Ultimo tentativo non riuscito: ${item.error}` } : null,
  );
  const stuck = item.status === "invio";
  const subjectId = `oggetto-${item.id}`;
  const bodyId = `testo-${item.id}`;

  function run(kind: Exclude<Confirm, null>) {
    setConfirm(null);
    startTransition(async () => {
      const result = kind === "send" ? await sendQueuedEmail({ id: item.id, subject, body }) : await discardQueuedEmail(item.id);
      setMessage(
        result.ok
          ? { tone: "ok", text: kind === "send" ? `Email inviata a ${item.to_email}.` : "Email scartata: questa struttura non verrà contattata." }
          : { tone: "error", text: result.error },
      );
    });
  }

  return (
    <article className="card p-5 sm:p-6" aria-labelledby={`titolo-${item.id}`}>
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <h3 id={`titolo-${item.id}`} className="text-base font-semibold text-navy-900">
            {item.property_id ? (
              <Link href={`/memoria/${item.property_id}`} className="underline-offset-4 hover:underline">
                {item.property_name}
              </Link>
            ) : (
              item.property_name
            )}
          </h3>
          <p className="mt-1 flex items-center gap-2 text-sm break-all text-slate">
            <Mail aria-hidden="true" className="size-4 shrink-0" strokeWidth={1.75} />
            {item.to_email}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {item.status === "errore" ? <Badge tone="warn">Da riprovare</Badge> : null}
          {stuck ? <Badge tone="warn">Invio in corso</Badge> : null}
          {item.noteMissing ? <Badge tone="off">Senza frase personalizzata</Badge> : null}
        </div>
      </div>

      <div className="mt-5 space-y-4">
        <div>
          <label className="label" htmlFor={subjectId}>Oggetto</label>
          <input id={subjectId} value={subject} maxLength={200} onChange={(e) => setSubject(e.target.value)} disabled={pending || stuck} className="input" />
        </div>
        <div>
          <label className="label" htmlFor={bodyId}>Testo</label>
          <textarea id={bodyId} value={body} rows={Math.max(18, body.split("\n").length + 1)} maxLength={8000} onChange={(e) => setBody(e.target.value)} disabled={pending || stuck} className="input font-[inherit] leading-relaxed" />
          <p className="hint">
            In fondo si aggiunge da solo: «Ti scriviamo perché il contatto di {item.property_name} è pubblicato online. Se non vuoi altri
            messaggi, clicca qui: non ti scriveremo più. Informativa privacy: check-io.it/privacy-policy».
          </p>
        </div>
      </div>

      {message ? (
        <div className="mt-4">
          <Notice tone={message.tone}>{message.text}</Notice>
        </div>
      ) : null}

      {stuck ? (
        <p className="hint mt-4">Invio iniziato e non concluso: controlla su Brevo se l&apos;email è partita prima di fare altro.</p>
      ) : confirm ? (
        <div className="mt-5 flex flex-col gap-3 rounded-md border border-line bg-mist/60 p-4 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-sm text-navy-900">
            {confirm === "send" ? (
              <>Confermi l&apos;invio a <strong className="break-all">{item.to_email}</strong>?</>
            ) : (
              <>Scartare questa email? La struttura non verrà contattata.</>
            )}
          </p>
          <div className="flex gap-2">
            <Button type="button" variant={confirm === "send" ? "primary" : "danger"} onClick={() => run(confirm)} disabled={pending}>
              {confirm === "send" ? "Sì, invia" : "Sì, scarta"}
            </Button>
            <Button type="button" variant="secondary" onClick={() => setConfirm(null)} disabled={pending}>
              Annulla
            </Button>
          </div>
        </div>
      ) : (
        <div className="mt-5 flex flex-wrap gap-2">
          <Button type="button" onClick={() => setConfirm("send")} disabled={pending || !canSend}>
            <Send aria-hidden="true" className="size-4" strokeWidth={1.75} />
            {pending ? "Invio…" : "Invia"}
          </Button>
          <Button type="button" variant="ghost" onClick={() => setConfirm("discard")} disabled={pending}>
            <Trash2 aria-hidden="true" className="size-4" strokeWidth={1.75} />
            Scarta
          </Button>
        </div>
      )}
    </article>
  );
}

export function EmailQueue({ items, canSend }: { items: QueueItem[]; canSend: boolean }) {
  if (!items.length) {
    return (
      <Notice tone="info">
        Nessuna email da inviare. Il radar aggiunge qui, a ogni giro, le strutture con email e senza cellulare (affitto breve
        provato, punteggio sopra il minimo, mai contattate).
      </Notice>
    );
  }
  return (
    <div className="space-y-6">
      {items.map((item) => (
        <QueueCard key={item.id} item={item} canSend={canSend} />
      ))}
    </div>
  );
}
