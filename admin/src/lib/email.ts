import { z } from "zod";

/**
 * L'email di primo contatto approvata dal titolare il 2/12/2026.
 * Il radar scrive solo la frase personalizzata sulla struttura (`nota`); tutto il resto è fisso.
 * Il piè di pagina (perché scriviamo, disiscrizione, privacy) si aggiunge all'invio e non si modifica.
 */

export const SENDER_EMAIL = "info@check-io.it";
export const SITE_URL = "https://check-io.it";
export const SIMULATOR_URL = "https://check-io.it/#simulatore";
export const PRIVACY_URL = "https://check-io.it/privacy-policy";
export const EMAIL_SUBJECT = "Gestiamo noi il tuo affitto breve";
export const BREVO_TAG = "primo-contatto";

export interface EmailParts {
  struttura: string;
  nota: string;
  firmatario: string;
}

export function buildEmailBody({ struttura, nota, firmatario }: EmailParts): string {
  const found = `Ho trovato ${struttura} tra gli annunci pubblici online.${nota.trim() ? ` ${nota.trim()}` : ""}`;
  return [
    "Buongiorno,",
    `sono ${firmatario} di CHECK-iO (check-io.it). Siamo un property manager per gli affitti brevi: gestiamo per conto del proprietario tutto l'affitto della sua casa, dall'inizio alla fine.`,
    "",
    found,
    "",
    "Ecco cosa facciamo per te:",
    "• annunci curati sulle piattaforme: foto, descrizioni e servizi inclusi",
    "• prezzi dinamici, che seguono la domanda",
    "• check-in e check-out degli ospiti",
    "• assistenza agli ospiti 24 ore su 24, 7 giorni su 7",
    "• risposte alle recensioni",
    "• registrazione CIN",
    "",
    "La casa resta tua: al resto pensiamo noi.",
    "Se ti va, rispondi a questa email e ti chiamiamo per 10 minuti quando ti è comodo.",
    "",
    "Un saluto,",
    `${firmatario} – CHECK-iO`,
    `${SENDER_EMAIL} · check-io.it`,
    "",
    "P.S. Vuoi farti un'idea subito? Sul nostro sito c'è il simulatore: scopri quanto può rendere la tua casa.",
  ].join("\n");
}

export function footerText(struttura: string, unsubscribeUrl: string): string {
  return (
    `Ti scriviamo perché il contatto di ${struttura} è pubblicato online. ` +
    `Se non vuoi altri messaggi, clicca qui: ${unsubscribeUrl} e non ti scriveremo più. ` +
    `Informativa privacy: ${PRIVACY_URL}`
  );
}

export function renderEmailText(body: string, struttura: string, unsubscribeUrl: string): string {
  const withLink = body.replace(/\bsimulatore\b/, `simulatore (${SIMULATOR_URL})`);
  return `${withLink.trim()}\n\n—\n${footerText(struttura, unsubscribeUrl)}\n`;
}

const escapeHtml = (text: string) =>
  text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");

/** Collegamenti nel testo già sicuro: email, sito, simulatore (una volta). */
function linkify(safe: string): string {
  let out = safe.replace(
    /(^|[\s(])info@check-io\.it\b/g,
    `$1<a href="mailto:${SENDER_EMAIL}" style="color:#007a71">${SENDER_EMAIL}</a>`,
  );
  out = out.replace(/(^|[\s(])check-io\.it\b(?![\w/@-])/g, `$1<a href="${SITE_URL}" style="color:#007a71">check-io.it</a>`);
  return out.replace(/\bsimulatore\b/, `<a href="${SIMULATOR_URL}" style="color:#007a71">simulatore</a>`);
}

export function renderEmailHtml(body: string, struttura: string, unsubscribeUrl: string): string {
  const blocks = body
    .trim()
    .split(/\n\s*\n/)
    .map((block) => {
      const lines = block.split("\n").map((line) => line.trim()).filter(Boolean);
      const bullets = lines.filter((line) => line.startsWith("•"));
      const plain = lines.filter((line) => !line.startsWith("•"));
      const parts: string[] = [];
      if (plain.length) {
        parts.push(`<p style="margin:0 0 16px">${plain.map((line) => linkify(escapeHtml(line))).join("<br>")}</p>`);
      }
      if (bullets.length) {
        const items = bullets.map((line) => `<li style="margin:0 0 6px">${linkify(escapeHtml(line.replace(/^•\s*/, "")))}</li>`);
        parts.push(`<ul style="margin:0 0 16px;padding-left:20px">${items.join("")}</ul>`);
      }
      return parts.join("");
    })
    .join("");
  const footer =
    `Ti scriviamo perché il contatto di ${escapeHtml(struttura)} è pubblicato online. ` +
    `Se non vuoi altri messaggi, <a href="${escapeHtml(unsubscribeUrl)}" style="color:#61717d">clicca qui</a>: non ti scriveremo più. ` +
    `Informativa privacy: <a href="${PRIVACY_URL}" style="color:#61717d">check-io.it/privacy-policy</a>`;
  return (
    `<!doctype html><html lang="it"><body style="margin:0;padding:0;background:#ffffff">` +
    `<div style="max-width:600px;margin:0 auto;padding:24px 20px;font-family:Arial,Helvetica,sans-serif;font-size:15px;line-height:1.55;color:#06111d">` +
    blocks +
    `<hr style="border:none;border-top:1px solid #e8eef0;margin:24px 0 16px">` +
    `<p style="margin:0;font-size:12px;line-height:1.5;color:#61717d">${footer}</p>` +
    `</div></body></html>`
  );
}

export const sendSchema = z.object({
  id: z.uuid(),
  subject: z.string().trim().min(3, "Oggetto troppo corto.").max(200, "Oggetto troppo lungo."),
  body: z.string().trim().min(50, "Testo troppo corto.").max(8000, "Testo troppo lungo."),
});

/** Esiti di Brevo utili al registro (gli altri si ignorano). */
const USEFUL_EVENTS = new Set(["delivered", "opened", "uniqueOpened", "clicks", "hardBounces", "invalid", "blocked", "spam", "unsubscribed"]);

export function usefulEvents(raw: unknown): Array<{ messageId: string; event: string }> {
  const list = (raw as { events?: unknown } | null)?.events;
  if (!Array.isArray(list)) return [];
  return list.flatMap((item) => {
    const messageId = (item as { messageId?: unknown }).messageId;
    const event = (item as { event?: unknown }).event;
    return typeof messageId === "string" && typeof event === "string" && USEFUL_EVENTS.has(event) && messageId.length <= 300
      ? [{ messageId, event }]
      : [];
  });
}

export const EMAIL_STATUS_LABELS: Record<string, string> = {
  in_coda: "Da inviare",
  invio: "In invio",
  inviata: "Inviata",
  consegnata: "Consegnata",
  aperta: "Aperta",
  cliccata: "Link aperto",
  rimbalzata: "Rimbalzata",
  spam: "Segnalata come spam",
  disiscritto: "Disiscritto",
  errore: "Errore",
  scartata: "Scartata",
};
