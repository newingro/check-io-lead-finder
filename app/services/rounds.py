"""Il giro completo del Lead Finder (fasi 2, 3 e 4).

1. Ricerca: il radar sceglie le celle, Google Places cerca, la memoria scarta le già viste.
2. Sito: per le strutture nuove si legge il sito proprio (email, CIN, portali).
3. Analisi: Claude analizza le strutture nuove (con le recensioni, se Google le manda).
4. Schede: le migliori (punteggio ≥ minimo) vanno a chi è di turno, con i messaggi pronti.
   Se la scheda singola di Google manda le recensioni (lo dicono le ultime letture), prima di
   mandarle si leggono le recensioni delle candidate e si rifà l'analisi: una richiesta ciascuna.
5. Email: le strutture senza cellulare ma con email vanno in coda nel gestionale (app/services/emails.py).
6. Riepilogo al titolare, con la spesa del giro e del mese.

Tetti di spesa: prima di ogni ricerca e di ogni chiamata AI si controlla la spesa del mese.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Protocol
from zoneinfo import ZoneInfo

import httpx

from app.ai.client import AIError, BudgetExceeded, month_start
from app.db.repository import Repository
from app.domain.dedupe import Candidate, fingerprints, is_mobile, normalize_email
from app.domain.models import LeadFinder, Property, short_term_proof
from app.domain.shifts import on_shift
from app.integrations.google_places import MAX_PAGES, FoundPlace, PlacesClient, PlacesError
from app.integrations.website import check_website
from app.services.analysis import AnalysisService
from app.services.emails import EmailQueueService
from app.services.google_quota import QUOTA_NOTE, daily_status, is_quota_error
from app.services.messages import MessageService
from app.services.radar import RadarService

log = logging.getLogger(__name__)

# Una ricerca = una sola richiesta a Google (fino a 20 strutture per cella): spesa prevedibile.
PAGES_PER_SEARCH = 1
DETAILS_QUERY = "dettagli scheda"  # lettura della scheda singola durante un giro
TEST_QUERY = "prova recensioni"  # prova da una richiesta (all'avvio o con /verifica recensioni)
DETAILS_WINDOW = 5  # se nelle ultime 5 letture nessuna ha portato recensioni, non si legge più
FAIR_WINDOW = timedelta(days=7)  # le schede si dividono in parti uguali su questo periodo
UNSENT_AFTER = timedelta(minutes=15)  # scheda assegnata ma non arrivata dopo 15 minuti: torna in coda
FILL_MARGIN = 10  # se sopra il punteggio minimo non bastano, si completano le schede fino a 10 punti sotto
CONTINUE_NOTE = "Tempo del controllo finito: il giro continua da solo al prossimo controllo (entro 5 minuti)."


class Notifier(Protocol):
    async def send_card(self, member: LeadFinder, prop: Property) -> tuple[int, int] | None: ...
    async def notify_owners(self, text: str) -> None: ...


@dataclass
class RoundReport:
    trigger: str
    started_at: datetime
    searches: int = 0
    pages: int = 0
    results: int = 0
    new: int = 0
    known: int = 0
    excluded: int = 0
    analyzed: int = 0
    discarded: int = 0
    ai_errors: int = 0
    proposed: int = 0
    waiting: int = 0
    search_cost: Decimal = Decimal(0)
    ai_cost: Decimal = Decimal(0)
    month_search: Decimal = Decimal(0)
    month_ai: Decimal = Decimal(0)
    search_budget: Decimal = Decimal(0)
    ai_budget: Decimal = Decimal(0)
    google_requests: int = 0
    google_limit: int = 0
    reviews_raw: int = 0
    reviews_text: int = 0
    details_requests: int = 0
    details_reviews: int = 0
    reanalyzed: int = 0
    emails_queued: int = 0
    google_day_used: int = 0
    google_day_limit: int = 0
    google_blocked: bool = False
    source: str = "Google"  # fonte delle ricerche: Google o OpenStreetMap
    below_min: int = 0  # schede sotto il punteggio minimo, per arrivare al numero di schede del giro
    unfinished: bool = False  # fermato dal tempo massimo: continua al controllo dopo
    notes: list[str] = field(default_factory=list)


@dataclass
class GoogleBudget:
    """Richieste Google ancora disponibili nel giro: tetto gratuito del mese e/o tetto in euro."""

    limit: int
    used: int
    price_set: bool
    page_cost: Decimal
    month_search: Decimal
    search_budget: Decimal
    day_limit: int = 0  # limite giornaliero di Google (0 = nessuno)
    day_used: int = 0
    blocked: bool = False  # Google ha già risposto «quota superata» oggi

    def can_spend(self, pages: int = 1) -> bool:
        if self.blocked or (self.day_limit > 0 and self.day_used + pages > self.day_limit):
            return False
        if self.limit <= 0 and not self.price_set:
            return False
        if self.limit > 0 and self.used + pages > self.limit:
            return False
        return not (self.price_set and self.month_search + self.page_cost * pages > self.search_budget)

    def spend(self, cost: Decimal, pages: int = 1) -> None:
        self.used += pages
        self.day_used += pages
        self.month_search += cost


@dataclass(frozen=True)
class DetailsRead:
    reviews: list[dict]
    raw: int
    cost: Decimal
    error: str | None = None


@dataclass(frozen=True)
class DetailsTest:
    """Esito della prova da una richiesta sulla scheda singola."""

    outcome: str  # recensioni | senza_testo | nessuna | errore | spenta | limite | limite_giorno | nessuna_struttura | giro_in_corso
    name: str = ""
    ratings: int = 0
    raw: int = 0
    text: int = 0
    used: int = 0
    limit: int = 0
    error: str = ""


def euro(value: Decimal) -> str:
    return f"{value:.2f} €".replace(".", ",")


def format_report(r: RoundReport, timezone: ZoneInfo) -> str:
    when = r.started_at.astimezone(timezone).strftime("%H:%M")
    lines = [f"🛰 Giro delle {when} ({r.trigger})"]
    google = r.source == "Google"
    pages = f" ({r.pages} pagine)" if google else ""
    lines.append(f"🔎 Ricerche {r.source}: {r.searches}{pages} · strutture trovate {r.results}")
    if r.google_limit:
        lines.append(f"   Richieste {r.source} del mese: {r.google_requests} su {r.google_limit}" + (" (gratuite)" if google else ""))
    if r.google_day_limit:
        lines.append(f"   Richieste {r.source} di oggi: {r.google_day_used} su {r.google_day_limit} (limite giornaliero)")
    if r.results:
        lines.append(f"   nuove {r.new} · già in memoria {r.known} · escluse {r.excluded}")
        if google:
            lines.append(f"   recensioni ricevute da Google: {r.reviews_text}")
    if r.details_requests:
        lines.append(
            f"   schede singole lette: {r.details_requests} · recensioni trovate {r.details_reviews}"
            f" · analisi rifatte {r.reanalyzed}"
        )
    lines.append(f"🧠 Analizzate {r.analyzed} · scartate {r.discarded}" + (f" · errori {r.ai_errors}" if r.ai_errors else ""))
    lines.append(f"📨 Schede inviate {r.proposed}" + (f" · in attesa di qualcuno di turno {r.waiting}" if r.waiting else ""))
    if r.below_min:
        lines.append(f"   di cui {r.below_min} sotto il punteggio minimo (al massimo {FILL_MARGIN} punti sotto), per completare il giro")
    if r.emails_queued:
        lines.append(f"✉️ Email pronte da inviare dal gestionale: {r.emails_queued}")
    lines.append(f"💶 Spesa del giro: ricerche {euro(r.search_cost)} · AI {euro(r.ai_cost)}")
    lines.append(
        f"   Mese: ricerche {euro(r.month_search)} su {euro(r.search_budget)} · AI {euro(r.month_ai)} su {euro(r.ai_budget)}"
    )
    notes = list(r.notes)
    if google and r.results and not r.reviews_text and not r.details_reviews:
        notes.append(
            "Google non ha mandato recensioni: l'analisi si basa su voto, numero di recensioni, canali e sito. "
            "Per le strutture migliori potete incollarle voi col pulsante «📝 Aggiungi recensioni»."
        )
    lines += [f"⚠️ {note}" for note in notes]
    return "\n".join(lines)


def wants_details(prop: Property) -> bool:
    """Ha senso leggere la scheda singola: ci sono recensioni su Google ma nessun testo letto."""
    if not prop.google_place_id or not (prop.google_rating.get("recensioni") or 0):
        return False
    read = ((prop.analysis or {}).get("recensioni") or {}).get("lette")
    return not read


def contactable(prop: Property, mode: str) -> bool:
    """Schede solo per chi ha un cellulare (WhatsApp) e affitta davvero sulle piattaforme (annunci o CIN)."""
    return is_mobile(prop.phone_normalized) and bool(short_term_proof(prop.cin, prop.listing_urls))


class RoundService:
    def __init__(
        self,
        repo: Repository,
        radar: RadarService,
        notifier: Notifier,
        *,
        analysis: AnalysisService | None,
        messages: MessageService | None,
        places: PlacesClient | None,
        http: httpx.AsyncClient | None,
        search_price_usd_per_1000: Decimal | None,
        eur_per_usd: Decimal,
        timezone: ZoneInfo,
        clock: Callable[[], datetime] | None = None,
        pages_per_search: int = PAGES_PER_SEARCH,
        emails: EmailQueueService | None = None,
    ) -> None:
        self.repo = repo
        self.radar = radar
        self.notifier = notifier
        self.analysis = analysis
        self.messages = messages
        self.emails = emails
        self.places = places
        self.http = http
        self.price = search_price_usd_per_1000
        self.eur_per_usd = eur_per_usd
        self.timezone = timezone
        self.clock = clock or (lambda: datetime.now(UTC))
        self.lock = asyncio.Lock()
        self.pages_per_search = max(1, min(MAX_PAGES, pages_per_search))

    @property
    def page_cost(self) -> Decimal:
        return (self.price or Decimal(0)) / Decimal(1000) * self.eur_per_usd

    async def run(
        self, trigger: str, *, search: bool = True, deadline: datetime | None = None, notify: bool = True,
        cards_limit: int | None = None, round_start: datetime | None = None,
    ) -> RoundReport | None:
        """Esegue un giro. None se ce n'è già uno in corso.

        Senza server (Vercel) ogni chiamata ha un tempo massimo: con `deadline` il giro si ferma in modo
        ordinato (report.unfinished) e la chiamata dopo lo continua con search=False e le schede rimaste.
        """
        if self.lock.locked():
            return None
        async with self.lock:
            try:
                report = await self._run(
                    trigger, search=search, deadline=deadline, cards_limit=cards_limit, round_start=round_start
                )
            except Exception as exc:  # noqa: BLE001 - il titolare deve saperlo, il bot resta acceso
                log.exception("Giro interrotto")
                report = RoundReport(trigger=trigger, started_at=self.clock())
                report.notes.append(f"Giro interrotto da un errore imprevisto ({exc.__class__.__name__}). Riprovo al prossimo giro.")
        if report.unfinished and CONTINUE_NOTE not in report.notes:
            report.notes.append(CONTINUE_NOTE)
        if notify:
            try:
                await self.notifier.notify_owners(format_report(report, self.timezone))
            except Exception:  # noqa: BLE001 - il riepilogo non deve far fallire il giro
                log.exception("Riepilogo del giro non inviato")
        return report

    @property
    def source(self) -> str:
        return str(getattr(self.places, "name", "Google"))

    @property
    def paid_source(self) -> bool:
        """Google si paga oltre la soglia gratuita; OpenStreetMap è gratis."""
        return bool(getattr(self.places, "paid", True))

    @property
    def has_details(self) -> bool:
        """Scheda singola con le recensioni: c'è solo su Google."""
        return self.places is not None and bool(getattr(self.places, "has_details", True))

    def _late(self, deadline: datetime | None) -> bool:
        return deadline is not None and self.clock() >= deadline

    async def _run(
        self, trigger: str, *, search: bool = True, deadline: datetime | None = None, cards_limit: int | None = None,
        round_start: datetime | None = None,
    ) -> RoundReport:
        now = self.clock()
        settings = await self.repo.get_settings()
        state = await self.repo.get_state()
        since = month_start(now)
        month_search, month_ai_before = await self.repo.month_costs(since)
        report = RoundReport(
            trigger=trigger,
            started_at=now,
            search_budget=Decimal(settings.monthly_search_budget_eur),
            ai_budget=Decimal(settings.monthly_ai_budget_eur),
        )
        reviews: dict[str, list[dict]] = {}
        source = self.source
        report.source = source
        limit = settings.google_monthly_requests
        google_used = await self.repo.month_google_requests(since)
        report.google_limit = limit
        day = await daily_status(self.repo, settings, now)
        report.google_day_limit = day.limit

        # 1. Ricerca (non nei seguiti di un giro già iniziato)
        if not search:
            pass
        elif self.places is None:
            report.notes.append("Ricerca su Google spenta: manca GOOGLE_MAPS_API_KEY nelle variabili del server (Vercel → Settings → Environment Variables).")
        elif self.paid_source and self.price is None and settings.google_monthly_requests <= 0:
            report.notes.append(
                "Ricerca su Google spenta: nel gestionale (Impostazioni) imposta il massimo di richieste Google al mese "
                "(le gratuite)."
            )
        elif settings.searches_per_run <= 0:
            report.notes.append("Ricerche per giro impostate a 0 nel gestionale.")
        else:
            targets = await self.radar.next_targets(
                settings.searches_per_run, now, queries=getattr(self.places, "queries", None)
            )
            if not targets:
                report.notes.append("Nessuna zona attiva da cercare: impostala dal gestionale (Zone).")
            failures = 0
            for target in targets:
                if self._late(deadline):
                    break  # tempo del controllo quasi finito: le ricerche rimaste al prossimo giro
                if day.exhausted():
                    report.google_blocked = True
                    report.notes.append(day.note(source))
                    break
                max_pages = self.pages_per_search
                remaining_today = day.remaining()
                if remaining_today is not None:
                    max_pages = min(max_pages, remaining_today)
                if limit > 0:
                    max_pages = min(self.pages_per_search, limit - google_used)
                    if max_pages <= 0:
                        report.notes.append(
                            f"Raggiunte le {limit} richieste {source} del mese: ricerche ferme fino al mese prossimo."
                        )
                        break
                if self.price is not None and month_search + self.page_cost * max_pages > report.search_budget:
                    report.notes.append("Tetto di spesa del mese per le ricerche raggiunto: ricerche ferme.")
                    break
                run_id = await self.repo.start_search_run(
                    zone=target.zone, query=target.query, cell=target.cell, provincia=target.provincia
                )
                try:
                    result = await self.places.search(target.query, target.bounds, max_pages=max_pages)
                except (PlacesError, httpx.HTTPError) as exc:
                    failures += 1
                    google_used += 1  # per prudenza si conta anche la richiesta fallita
                    day.used += 1
                    await self.repo.finish_search_run(
                        run_id, status="errore", results=0, new=0, known=0, excluded=0, pages=1,
                        cost_eur=Decimal(0), error=str(exc)[:500],
                    )
                    if is_quota_error(str(exc)):
                        # quota giornaliera di Google finita: inutile riprovare fino a domani
                        day.blocked = True
                        report.google_blocked = True
                        report.notes.append(QUOTA_NOTE)
                        break
                    if failures >= 2:
                        report.notes.append(f"{source} non risponde correttamente: {str(exc)[:200]}")
                        break
                    continue
                cost = self.page_cost * result.pages
                google_used += result.pages
                day.used += result.pages
                month_search += cost
                report.search_cost += cost
                report.searches += 1
                report.pages += result.pages
                report.results += len(result.places)
                by_place: dict[str, FoundPlace] = {
                    fp.candidate.google_place_id: fp for fp in result.places if fp.candidate.google_place_id
                }
                excluded = [fp for fp in result.places if fp.exclusion]
                for fp in excluded:  # si ricordano solo le impronte, senza salvare i dati
                    prints = fingerprints(fp.candidate)
                    if prints:
                        await self.repo.touch_property(None, prints)
                keep = [fp.candidate for fp in result.places if not fp.exclusion and fp.candidate.name]
                outcome = await self.radar.record_results(target, keep, now)
                for candidate, property_id in outcome.new_pairs:
                    found = by_place.get(candidate.google_place_id or "")
                    reviews[property_id] = found.reviews if found else []
                report.new += len(outcome.new_ids)
                report.known += outcome.already_known
                report.excluded += len(excluded) + outcome.opted_out
                await self.repo.finish_search_run(
                    run_id, status="completata", results=len(result.places), new=len(outcome.new_ids),
                    known=outcome.already_known, excluded=len(excluded) + outcome.opted_out,
                    pages=result.pages, cost_eur=cost, reviews_raw=result.reviews_raw, reviews_text=result.reviews_text,
                )
                report.reviews_raw += result.reviews_raw
                report.reviews_text += result.reviews_text

        # 2. Sito delle strutture nuove
        if reviews and self.http is not None:
            semaphore = asyncio.Semaphore(4)

            async def check(property_id: str) -> None:
                async with semaphore:
                    try:
                        await self.check_site(property_id)
                    except Exception:  # noqa: BLE001 - un sito non deve fermare il giro
                        log.exception("Controllo del sito non riuscito (%s)", property_id)

            await asyncio.gather(*(check(pid) for pid in reviews))

        budget = GoogleBudget(
            limit=limit, used=google_used, price_set=self.price is not None, page_cost=self.page_cost,
            month_search=month_search, search_budget=report.search_budget,
            day_limit=day.limit, day_used=day.used, blocked=day.blocked,
        )
        details_ok = self.places is not None and self.has_details and await self.details_available()

        # 3. Analisi
        if self.analysis is None:
            report.notes.append("Analisi AI spenta: manca ANTHROPIC_API_KEY nelle variabili del server (Vercel → Settings → Environment Variables).")
        else:
            queue_size = max(settings.cards_per_run * 3, len(reviews), 10)
            queue = await self.repo.properties_by_status("nuovo", queue_size)
            queue.sort(key=lambda p: p.id not in reviews)  # prima quelle appena trovate
            for prop in queue:
                if self._late(deadline):
                    report.unfinished = True
                    break
                if prop.website and prop.website_check is None and self.http is not None and prop.id not in reviews:
                    # rimasta in coda senza il controllo del sito (giro interrotto): si legge adesso
                    try:
                        await self.check_site(prop.id)
                    except Exception:  # noqa: BLE001
                        log.exception("Controllo del sito non riuscito (%s)", prop.id)
                    prop = await self.repo.get_property(prop.id) or prop
                    if prop.status != "nuovo":
                        continue  # doppione o non contattare
                prop_reviews = reviews.get(prop.id)
                if prop_reviews is None and details_ok and wants_details(prop) and budget.can_spend():
                    # rimasta in coda da un giro precedente: si rileggono le recensioni (una richiesta)
                    prop_reviews = await self._read_details(prop, budget, report)
                try:
                    analyzed = await self.analysis.analyze(prop, prop_reviews or [])
                except BudgetExceeded as exc:
                    report.notes.append(str(exc) + " Analisi ferme fino al mese prossimo o a un tetto più alto.")
                    break
                if analyzed.status == "analizzato":
                    report.analyzed += 1
                elif analyzed.status == "scartato":
                    report.discarded += 1
                else:
                    report.ai_errors += 1

        # 4. Schede a chi è di turno
        cards = settings.cards_per_run  # a testa, per ognuno di turno
        if self.messages is not None and cards > 0 and (cards_limit is None or cards_limit > 0) and not self._late(deadline):
            await self.propose(
                report, settings.min_score, cards, state.mode, now,
                budget=budget if details_ok else None, deadline=deadline,
                round_start=round_start, total_limit=cards_limit,
            )
        elif self._late(deadline):
            report.unfinished = True

        # 5. Email in coda per il gestionale (strutture senza cellulare)
        if self.emails is not None and not self._late(deadline):
            await self.emails.fill(report, settings, now, deadline=deadline, clock=self.clock)

        _, month_ai = await self.repo.month_costs(since)
        report.month_search = budget.month_search
        report.month_ai = month_ai
        report.google_requests = budget.used
        report.google_day_used = budget.day_used
        report.ai_cost = month_ai - month_ai_before
        return report

    async def check_site(self, property_id: str) -> None:
        prop = await self.repo.get_property(property_id)
        if prop is None or not prop.website or self.http is None:
            return
        site = await check_website(prop.website, self.http)
        fields: dict = {"website_check": site}
        new_prints: list[tuple[str, str]] = []
        if site.get("email") and not prop.email:
            fields["email"] = site["email"][0]
            fields["email_normalized"] = normalize_email(site["email"][0])
            new_prints += fingerprints(Candidate(name="", email=site["email"][0]))
        if site.get("cin") and not prop.cin:
            cin_prints = fingerprints(Candidate(name="", cin=site["cin"][0]))
            owner = next((pid for pid in (await self.repo.find_fingerprints(cin_prints)).values() if pid), None)
            if owner and owner != property_id:
                # stesso CIN di una struttura già in memoria (sulla mappa può esserci due volte, o è lo stesso
                # proprietario): si tiene quella, questa si archivia come doppione
                await self.repo.touch_property(owner, cin_prints)
                await self.repo.update_property(
                    property_id, website_check=site, status="scartato", discard_reason="doppione"
                )
                return
            fields["cin"] = site["cin"][0]
            new_prints += cin_prints
        if site.get("portali"):
            fields["listing_urls"] = {**site["portali"], **prop.listing_urls}
        await self.repo.update_property(property_id, **fields)
        if new_prints:
            await self.repo.touch_property(property_id, new_prints)
        if fields.get("email_normalized") and await self.repo.is_opted_out(None, fields["email_normalized"]):
            await self.repo.update_property(property_id, status="scartato", discard_reason="opt_out")

    async def details_available(self) -> bool:
        """La scheda singola di Google manda le recensioni? Lo dicono le ultime letture registrate."""
        return any(n > 0 for n in await self.repo.recent_details_runs(DETAILS_WINDOW))

    async def _read_details(self, prop: Property, budget: GoogleBudget, report: RoundReport) -> list[dict]:
        read = await self.fetch_details(prop)
        budget.spend(read.cost)
        report.search_cost += read.cost
        report.details_requests += 1
        report.details_reviews += len(read.reviews)
        return read.reviews

    async def fetch_details(self, prop: Property, query: str = DETAILS_QUERY) -> DetailsRead:
        """Legge la scheda singola (con le recensioni): una richiesta, registrata come ricerca."""
        run_id = await self.repo.start_search_run(zone=prop.zone or "", query=query, cell=None, provincia=None)
        try:
            found = await self.places.details(prop.google_place_id)  # type: ignore[union-attr, arg-type]
        except (PlacesError, httpx.HTTPError) as exc:
            await self.repo.finish_search_run(
                run_id, status="errore", results=0, new=0, known=0, excluded=0, pages=1, cost_eur=Decimal(0),
                error=str(exc)[:500],
            )
            return DetailsRead([], 0, Decimal(0), str(exc)[:200])
        cost = self.page_cost
        await self.repo.finish_search_run(
            run_id, status="completata", results=1, new=0, known=1, excluded=0, pages=1, cost_eur=cost,
            reviews_raw=found.reviews_raw, reviews_text=len(found.reviews),
        )
        return DetailsRead(found.reviews, found.reviews_raw, cost)

    async def test_details(self) -> DetailsTest:
        """Prova da una sola richiesta: la scheda singola di Google manda le recensioni?

        Si usa la struttura in memoria con più recensioni su Google (più probabile che ne arrivino).
        """
        if self.places is None:
            return DetailsTest("spenta")
        if self.lock.locked():
            return DetailsTest("giro_in_corso")
        async with self.lock:
            settings = await self.repo.get_settings()
            limit = settings.google_monthly_requests
            used = await self.repo.month_google_requests(month_start(self.clock()))
            if limit <= 0 and self.price is None:
                return DetailsTest("spenta")
            if limit > 0 and used >= limit:
                return DetailsTest("limite", used=used, limit=limit)
            day = await daily_status(self.repo, settings, self.clock())
            if day.exhausted():
                return DetailsTest("limite_giorno", used=day.used, limit=day.limit)
            pool = [
                p for status in ("analizzato", "proposto", "approvato", "contattato")
                for p in await self.repo.properties_by_status(status, 500)
                if p.google_place_id and (p.google_rating.get("recensioni") or 0) > 0
            ]
            if not pool:
                return DetailsTest("nessuna_struttura", used=used, limit=limit)
            prop = max(pool, key=lambda p: p.google_rating.get("recensioni") or 0)
            read = await self.fetch_details(prop, TEST_QUERY)
            ratings = int(prop.google_rating.get("recensioni") or 0)
            common = {"name": prop.name, "ratings": ratings, "used": used + 1, "limit": limit}
            if read.error:
                return DetailsTest("errore", error=read.error, **common)
            if read.reviews:
                outcome = "recensioni"
            elif read.raw:
                outcome = "senza_testo"
            else:
                outcome = "nessuna"
            return DetailsTest(outcome, raw=read.raw, text=len(read.reviews), **common)

    async def eligible_members(self, now: datetime) -> list[LeadFinder]:
        local = now.astimezone(self.timezone)
        return [
            m for m in await self.repo.list_members()
            if m.is_active and m.telegram_chat_id and m.receives_cards and on_shift(m.shifts, local)
        ]

    async def propose(
        self, report: RoundReport, min_score: int, limit: int, mode: str, now: datetime,
        budget: GoogleBudget | None = None, deadline: datetime | None = None,
        round_start: datetime | None = None, total_limit: int | None = None,
    ) -> None:
        """Schede a chi è di turno: `limit` a testa per ogni giro (con il seguito di un giro, `round_start` è
        l'inizio del giro e conta quelle già mandate). Con `budget` (la scheda singola manda le recensioni)
        prima di scrivere i messaggi si leggono le recensioni della candidata e si rifà l'analisi."""
        released = await self.repo.release_unsent_cards(now - UNSENT_AFTER)
        if released:
            report.notes.append(f"{released} schede assegnate ma mai arrivate su Telegram: rimesse in coda.")
        floor = max(0, min_score - FILL_MARGIN)  # ordinate per punteggio: prima sempre quelle sopra la soglia
        members = await self.eligible_members(now)
        candidates = [
            p for p in await self.repo.proposal_candidates(floor, limit * max(1, len(members)) * 10) if contactable(p, mode)
        ]
        if not candidates:
            return
        if not members:
            report.waiting = min(len(candidates), limit)
            report.notes.append("Nessuno di turno adesso: le schede partono al prossimo giro con qualcuno di turno.")
            return
        # `limit` schede a testa in ogni giro: quelle già mandate in questo giro (seguito) contano
        in_round: dict[str, int] = {}
        if round_start is not None:
            in_round = {mid: n for mid, (n, _) in (await self.repo.recent_cards(round_start)).items()}
        capacity = sum(max(0, limit - in_round.get(m.id, 0)) for m in members)
        if total_limit is not None:
            capacity = min(capacity, total_limit)
        # a parità: a chi ne ha ricevute meno negli ultimi 7 giorni, poi a chi l'ha avuta meno di recente
        recent = await self.repo.recent_cards(now - FAIR_WINDOW)
        oldest = datetime.min.replace(tzinfo=UTC)
        sent_now = 0
        for prop in candidates:
            if sent_now >= capacity:
                break
            if self._late(deadline):
                report.unfinished = True
                break
            if budget is not None and self.analysis is not None and wants_details(prop) and budget.can_spend():
                found = await self._read_details(prop, budget, report)
                if found:
                    try:
                        prop = await self.analysis.analyze(prop, found)
                    except BudgetExceeded as exc:
                        report.notes.append(str(exc) + " Schede ferme.")
                        break
                    report.reanalyzed += 1
                    if prop.status != "analizzato" or (prop.score or 0) < min_score:
                        continue  # con le recensioni non è più tra le migliori
                elif not await self.details_available():
                    budget = None  # Google ha smesso di mandarle: niente altre richieste
            available = [m for m in members if in_round.get(m.id, 0) < limit]
            if not available:
                break
            member = min(
                available,
                key=lambda m: (in_round.get(m.id, 0), recent.get(m.id, (0, oldest))[0], recent.get(m.id, (0, oldest))[1], m.name),
            )
            try:
                await self.messages.write(prop, member.name)  # type: ignore[union-attr]
            except BudgetExceeded as exc:
                report.notes.append(str(exc) + " Schede ferme.")
                report.waiting += 1
                break
            except AIError as exc:
                report.ai_errors += 1
                log.warning("Messaggi non scritti per %s: %s", prop.id, exc)
                continue
            await self.repo.update_property(prop.id, assigned_to=member.id, status="proposto", proposed_at=now)
            await self.repo.add_property_event(
                prop.id, actor_id=None, actor_label="bot", source="bot", event_type="proposta",
                from_status=prop.status, to_status="proposto", details={"a": member.name},
            )
            updated = await self.repo.get_property(prop.id)
            sent = await self.notifier.send_card(member, updated or prop)
            if not sent:
                # non consegnata: la struttura torna in coda e chi non riceve resta fuori per questo giro
                await self.repo.update_property(prop.id, assigned_to=None, status=prop.status, proposed_at=None)
                members = [m for m in members if m.id != member.id]
                report.notes.append(f"Scheda non consegnata a {member.name} su Telegram: riprovo al prossimo giro.")
                continue
            await self.repo.update_property(prop.id, telegram_chat_id=sent[0], telegram_message_id=sent[1])
            if (prop.score or 0) < min_score:
                report.below_min += 1
            count, _ = recent.get(member.id, (0, oldest))
            recent[member.id] = (count + 1, now)
            in_round[member.id] = in_round.get(member.id, 0) + 1
            sent_now += 1
            report.proposed += 1
