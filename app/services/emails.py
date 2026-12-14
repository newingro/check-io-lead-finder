"""Email di primo contatto: la coda per il gestionale.

Le strutture senza cellulare ma con email (affitto breve provato, punteggio ≥ minimo) non vanno
su Telegram: il radar le mette in coda e il titolare le invia dal gestionale, una per una, con Brevo.
L'email è quella approvata dal titolare (admin/src/lib/email.ts); qui Claude scrive solo la frase
personalizzata sulla struttura. Se la frase non supera i controlli, l'email parte senza: il resto
del testo funziona da solo.

Controlli prima di mettere in coda: indirizzo mai contattato (registro email_sends), non escluso
(opt_out), nessun'altra struttura con la stessa email già in mano a qualcuno o contattata.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.ai.client import AIError, BudgetExceeded, ClaudeJSON
from app.ai.guard import allowed_numbers, check_email_note
from app.ai.prompts import EMAIL_NOTE_SCHEMA, as_prompt, email_note_system
from app.db.repository import Repository
from app.domain.dedupe import is_mobile
from app.domain.models import MAP_LINKS, PLATFORM_NAMES, Property, Settings, short_term_proof
from app.services.messages import message_payload

if TYPE_CHECKING:
    from app.services.rounds import RoundReport

log = logging.getLogger(__name__)

EMAIL_PER_RUN = 10  # nuove email in coda per giro, al massimo
QUEUE_DAYS = 2  # la coda tiene al massimo due giorni di invii


def known_platforms(prop: Property) -> list[str]:
    """Piattaforme di affitto breve su cui sappiamo che la struttura è pubblicata (mappe escluse)."""
    return [PLATFORM_NAMES.get(key, key) for key in sorted(prop.listing_urls) if key not in MAP_LINKS]


def clean_note(text: str) -> str:
    return " ".join(str(text or "").split())


class EmailQueueService:
    def __init__(self, repo: Repository, ai: ClaudeJSON) -> None:
        self.repo = repo
        self.ai = ai

    async def write_note(self, prop: Property) -> tuple[str, list[str]]:
        """Frase personalizzata e problemi rimasti. Con problemi la frase resta vuota."""
        platforms = known_platforms(prop)
        payload = {**message_payload(prop), "piattaforme_affitto_breve_note": platforms, "cin_registrato": bool(prop.cin)}
        allowed = allowed_numbers(message_payload(prop), prop.analysis or {})
        reviews_read = ((prop.analysis or {}).get("recensioni") or {}).get("lette")
        rules = {
            "allowed": allowed,
            "reviews_read": reviews_read if isinstance(reviews_read, int) else None,
            "platforms": platforms,
        }
        prompt = as_prompt("Struttura e analisi:", payload)
        system = email_note_system(prop.name)
        result = await self.ai.ask(
            purpose="email_nota", system=system, prompt=prompt, schema=EMAIL_NOTE_SCHEMA, property_id=prop.id
        )
        note = clean_note(result.data.get("nota"))
        problems = check_email_note(note, **rules)
        if problems:
            retry_prompt = (
                prompt + "\n\nLa versione precedente non rispettava queste regole, correggi:\n- "
                + "\n- ".join(problems) + f"\n\nVersione precedente:\n{note}"
            )
            try:
                retry = await self.ai.ask(
                    purpose="email_nota_correzione", system=system, prompt=retry_prompt,
                    schema=EMAIL_NOTE_SCHEMA, property_id=prop.id,
                )
                retry_note = clean_note(retry.data.get("nota"))
                retry_problems = check_email_note(retry_note, **rules)
                if len(retry_problems) <= len(problems):
                    note, problems = retry_note, retry_problems
            except BudgetExceeded:
                raise
            except AIError:
                pass
        return ("", problems) if problems else (note, [])

    async def fill(
        self, report: RoundReport, settings: Settings, now: datetime, *, deadline: datetime | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Mette in coda le nuove email del giro (mai oltre due giorni di invii in attesa)."""
        if settings.email_daily_limit <= 0:
            return
        room = min(EMAIL_PER_RUN, settings.email_daily_limit * QUEUE_DAYS - await self.repo.email_queue_size())
        if room <= 0:
            return
        candidates = [
            p for p in await self.repo.email_candidates(settings.min_score, room * 5)
            if p.email_normalized and not is_mobile(p.phone_normalized) and short_term_proof(p.cin, p.listing_urls)
        ]
        for prop in candidates:
            if report.emails_queued >= room:
                break
            if deadline is not None and (clock or (lambda: datetime.now(UTC)))() >= deadline:
                report.unfinished = True
                break
            try:
                note, problems = await self.write_note(prop)
            except BudgetExceeded as exc:
                report.notes.append(str(exc) + " Coda email ferma.")
                break
            except AIError as exc:
                report.ai_errors += 1
                log.warning("Frase dell'email non scritta per %s: %s", prop.id, exc)
                note, problems = "", ["Nota email: non scritta (errore AI)"]
            queued = await self.repo.queue_email(
                prop.id, prop.email or prop.email_normalized or "", prop.email_normalized or "", prop.name, note
            )
            if not queued:
                continue
            await self.repo.update_property(prop.id, status="proposto", channel="email", proposed_at=now)
            await self.repo.add_property_event(
                prop.id, actor_id=None, actor_label="bot", source="bot", event_type="email_in_coda",
                from_status=prop.status, to_status="proposto",
                details={"a": prop.email or prop.email_normalized, "nota_scartata": problems},
            )
            report.emails_queued += 1
