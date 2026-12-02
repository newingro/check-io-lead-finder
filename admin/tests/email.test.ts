import { test } from "node:test";
import assert from "node:assert/strict";
import { EMAIL_SUBJECT, buildEmailBody, renderEmailHtml, renderEmailText, sendSchema, usefulEvents } from "../src/lib/email.ts";

const URL_DISISCRIZIONE = `https://admin.check-io.it/disiscrizione/${"a".repeat(64)}`;

test("email: testo approvato con frase personalizzata e firma", () => {
  const body = buildEmailBody({ struttura: "Casa Sole", nota: "Ha un voto di 4,5 su 20 recensioni pubbliche.", firmatario: "Matteo D'Amico" });
  assert.ok(body.startsWith("Buongiorno,\nsono Matteo D'Amico di CHECK-iO (check-io.it). Siamo un property manager per gli affitti brevi"));
  assert.ok(body.includes("Ho trovato Casa Sole tra gli annunci pubblici online. Ha un voto di 4,5 su 20 recensioni pubbliche."));
  for (const service of ["annunci curati sulle piattaforme", "prezzi dinamici", "check-in e check-out", "24 ore su 24, 7 giorni su 7", "risposte alle recensioni", "registrazione CIN"]) {
    assert.ok(body.includes(service), service);
  }
  assert.ok(body.includes("Matteo D'Amico – CHECK-iO") && body.includes("P.S. Vuoi farti un'idea subito?"));
  assert.ok(!/google|maps|pulizi/i.test(body));
  assert.equal(EMAIL_SUBJECT, "Gestiamo noi il tuo affitto breve");
  // senza frase personalizzata l'email resta corretta
  assert.ok(buildEmailBody({ struttura: "Casa Sole", nota: " ", firmatario: "M" }).includes("tra gli annunci pubblici online.\n"));
});

test("email: HTML sicuro, elenco, link e piè di pagina con disiscrizione", () => {
  const body = buildEmailBody({ struttura: "Casa <b>Sole</b>", nota: "", firmatario: "Matteo" });
  const html = renderEmailHtml(body, "Casa <b>Sole</b>", URL_DISISCRIZIONE);
  assert.ok(!html.includes("<b>Sole</b>") && html.includes("Casa &lt;b&gt;Sole&lt;/b&gt;"));
  assert.equal((html.match(/<li /g) ?? []).length, 6);
  assert.ok(html.includes('href="mailto:info@check-io.it"') && html.includes('href="https://check-io.it"'));
  assert.ok(html.includes('href="https://check-io.it/#simulatore"'));
  assert.ok(html.includes(`href="${URL_DISISCRIZIONE}"`) && html.includes("clicca qui") && html.includes("check-io.it/privacy-policy"));
  const text = renderEmailText(body, "Casa Sole", URL_DISISCRIZIONE);
  assert.ok(text.includes("simulatore (https://check-io.it/#simulatore)") && text.includes(URL_DISISCRIZIONE));
  assert.ok(text.includes("Ti scriviamo perché il contatto di Casa Sole è pubblicato online."));
});

test("email: input dell'invio ed esiti di Brevo", () => {
  const ok = { id: "40000000-0000-4000-8000-000000000001", subject: EMAIL_SUBJECT, body: "x".repeat(60) };
  assert.equal(sendSchema.safeParse(ok).success, true);
  assert.equal(sendSchema.safeParse({ ...ok, id: "non-un-id" }).success, false);
  assert.equal(sendSchema.safeParse({ ...ok, body: "corto" }).success, false);
  const events = usefulEvents({
    events: [
      { messageId: "<a@brevo>", event: "delivered" },
      { messageId: "<a@brevo>", event: "requests" },
      { messageId: 3, event: "opened" },
      { messageId: "<b@brevo>", event: "hardBounces" },
    ],
  });
  assert.deepEqual(events, [{ messageId: "<a@brevo>", event: "delivered" }, { messageId: "<b@brevo>", event: "hardBounces" }]);
  assert.deepEqual(usefulEvents(null), []);
});
