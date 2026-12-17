"""Il bot senza server: Vercel a chiamata (gratis).

Al posto del programma sempre acceso (python -m app.main, prima su Railway):
- Telegram chiama `api/telegram.py` a ogni messaggio o pulsante (webhook): il bot risponde e si spegne;
- Supabase chiama `api/tick.py` ogni 5 minuti (pg_cron): segnale di vita, registrazione del webhook,
  avvisi sulle impostazioni, pulizia notturna, giri programmati, giri chiesti con /cerca e seguiti dei
  giri interrotti dal tempo massimo.

Ogni chiamata ha un tempo massimo (Vercel la ferma a 300 secondi): i giri lavorano al massimo
TICK_BUDGET e, se non finiscono, riprendono al controllo dopo senza rifare le ricerche e con le schede
rimaste. Quello che il bot teneva in memoria sta nel database (bot_runtime, bot_user_state).
I segreti del webhook e del controllo stanno nel Vault di Supabase: nessun valore nel codice o in chat.
"""

from __future__ import annotations

import hmac
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from telegram import BotCommandScopeDefault, Update
from telegram.ext import Application, ApplicationBuilder

from app.bot import handlers, leads
from app.bot.persistence import RepositoryPersistence
from app.config import Config
from app.db.postgres import PostgresRepository, create_pool
from app.db.repository import Repository
from app.domain.shifts import day_code
from app.main import PUBLIC_COMMANDS, build_lead_services, set_member_commands, setup_logging
from app.services.control import ControlService
from app.services.linking import LinkingService
from app.services.rounds import RoundReport, RoundService
from app.services.settings_watch import PersistentSettingsWatcher

log = logging.getLogger("checkio.serverless")

TICK_BUDGET = timedelta(seconds=230)  # Vercel ferma una chiamata dopo 300 s: il giro si chiude prima
LEASE_SECONDS = 290  # turno di lavoro: nessun altro giro finché questo può essere vivo
SLOT_WINDOW = timedelta(minutes=45)  # un giro programmato si recupera fino a 45 minuti dopo l'orario
WORK_HOURS = range(7, 21)  # i seguiti dei giri solo di giorno
WEBHOOK_SECRET = "checkio_bot_webhook"  # nome del segreto nel Vault di Supabase
TICK_SECRET = "checkio_bot_tick"
SLOTS_DONE = "giri_fatti_oggi"
CONTINUE = "giro_da_continuare"
PURGE_DONE = "pulizia_fatta"


@dataclass
class Runtime:
    config: Config
    repo: Repository
    app: Application

    @property
    def rounds(self) -> RoundService | None:
        return self.app.bot_data.get("rounds")

    @property
    def context(self) -> Any:
        """Quanto basta ai servizi che si aspettano il contesto di Telegram (bot e dipendenze)."""
        return SimpleNamespace(bot=self.app.bot, application=self.app)


@asynccontextmanager
async def open_runtime(config: Config | None = None) -> AsyncIterator[Runtime]:
    """Database, bot e servizi per una sola chiamata; tutto chiuso alla fine (anche la memoria salvata)."""
    config = config or Config.from_env()
    setup_logging(config.log_level)
    pool = create_pool(config.database_url)
    await pool.open(wait=True, timeout=20)
    repo = PostgresRepository(pool)
    app = (
        ApplicationBuilder().token(config.telegram_token).updater(None).job_queue(None)
        .persistence(RepositoryPersistence(repo)).build()
    )
    handlers.register(app)
    services: dict[str, Any] = {}
    initialized = False
    try:
        await app.initialize()
        initialized = True
        services = build_lead_services(app, config, repo)
        app.bot_data.update(
            repo=repo,
            timezone=config.timezone,
            watcher=PersistentSettingsWatcher(repo),
            control=ControlService(repo),
            linking=LinkingService(
                repo, owner_setup_code=config.owner_setup_code, code_ttl=timedelta(minutes=config.link_code_ttl_minutes)
            ),
            on_member_linked=set_member_commands,
            config=config,
            serverless=True,
            **services,
        )
        yield Runtime(config, repo, app)
    finally:
        if initialized:
            try:
                await app.update_persistence()
            except Exception:  # noqa: BLE001 - la risposta è già partita
                log.exception("Memoria delle persone non salvata")
        http = services.get("http")
        if http is not None:
            await http.aclose()
        anthropic_client = services.get("anthropic")
        if anthropic_client is not None:
            await anthropic_client.close()
        if initialized:
            await app.shutdown()
        await pool.close()


async def _secret(repo: Repository, vault_name: str, env_name: str) -> str | None:
    return await repo.vault_secret(vault_name) or os.environ.get(env_name) or None


def _same(given: str | None, expected: str | None) -> bool:
    return bool(given and expected and hmac.compare_digest(given, expected))


def public_url() -> str | None:
    explicit = os.environ.get("BOT_PUBLIC_URL")
    if explicit:
        return explicit.rstrip("/")
    domain = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL")
    return f"https://{domain}" if domain else None


# ── Webhook di Telegram ──────────────────────────────────────
async def handle_update(
    payload: dict[str, Any], secret_header: str | None, config: Config | None = None,
    accepted: Callable[[], Awaitable[None]] | None = None,
) -> int:
    """`accepted` risponde subito «ricevuto» a Telegram: se aspetta troppo (analisi lunghe) rimanda
    lo stesso messaggio e il bot lo farebbe due volte. Il lavoro continua dopo la risposta."""
    async with open_runtime(config) as rt:
        if not _same(secret_header, await _secret(rt.repo, WEBHOOK_SECRET, "TELEGRAM_WEBHOOK_SECRET")):
            return 401
        if accepted is not None:
            await accepted()
        await rt.app.process_update(Update.de_json(payload, rt.app.bot))
    return 200


async def ensure_webhook(rt: Runtime) -> str:
    """Telegram deve chiamare questo indirizzo con il segreto giusto; se non lo fa, lo si registra."""
    base = public_url()
    secret = await _secret(rt.repo, WEBHOOK_SECRET, "TELEGRAM_WEBHOOK_SECRET")
    if not base or not secret:
        return "manca l'indirizzo pubblico o il segreto del webhook"
    url = f"{base}/api/telegram"
    info = await rt.app.bot.get_webhook_info()
    if info.url == url:
        return "ok"
    await rt.app.bot.set_webhook(url=url, secret_token=secret, allowed_updates=Update.ALL_TYPES, max_connections=10)
    await rt.app.bot.set_my_commands(PUBLIC_COMMANDS, scope=BotCommandScopeDefault())
    for member in await rt.repo.list_members():
        if member.is_active and member.is_linked:
            await set_member_commands(rt.app, member)
    log.info("Webhook registrato su %s", url)
    return "registrato"


# ── Controllo ogni 5 minuti ──────────────────────────────────
def due_slot(local: datetime, run_times: list[str], run_days: list[str], done: Any) -> str | None:
    """Il giro programmato da fare adesso (il più recente non ancora fatto oggi, entro SLOT_WINDOW)."""
    if day_code(local) not in run_days:
        return None
    today = local.date().isoformat()
    done_today = set(done.get("slots") or []) if isinstance(done, dict) and done.get("date") == today else set()
    for time in sorted(run_times, reverse=True):
        try:
            hour, minute = (int(x) for x in time.split(":"))
        except ValueError:
            continue
        start = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if start <= local < start + SLOT_WINDOW and time not in done_today:
            return time
    return None


def decide(*, local: datetime, paused: bool, request: Any, continuation: Any, slot: str | None) -> str | None:
    """Cosa fa questo controllo: giro chiesto con /cerca, giro programmato, seguito di un giro, niente."""
    if request:
        return "richiesta"  # /cerca: in pausa lo può chiedere solo il titolare (controllato dal comando)
    if paused:
        return None
    if slot:
        return "programmato"
    if continuation and local.hour in WORK_HOURS:
        return "seguito"
    return None


async def _remember(repo: Repository, report: RoundReport | None, trigger: str, since: datetime) -> None:
    """Giro fermato dal tempo: il seguito riparte da qui, con le schede già mandate dall'inizio del giro."""
    if report is not None and report.unfinished:
        await repo.set_runtime(CONTINUE, {"trigger": trigger, "since": since.isoformat()})
    else:
        await repo.delete_runtime(CONTINUE)


async def maybe_round(rt: Runtime, now: datetime) -> str:
    repo, rounds = rt.repo, rt.rounds
    if rounds is None:
        return "giri spenti"
    local = now.astimezone(rt.config.timezone)
    settings = await repo.get_settings()
    state = await repo.get_state()
    request = await repo.get_runtime(leads.ROUND_REQUEST)
    continuation = await repo.get_runtime(CONTINUE)
    done = await repo.get_runtime(SLOTS_DONE)
    slot = due_slot(local, settings.run_times, settings.run_days, done)
    action = decide(local=local, paused=state.paused, request=request, continuation=continuation, slot=slot)
    if action is None:
        return "niente da fare"
    if not await repo.acquire_lease(leads.ROUND_LEASE, LEASE_SECONDS):
        return "giro già in corso"
    deadline = now + TICK_BUDGET
    try:
        if action == "programmato":
            today = local.date().isoformat()
            slots = set(done.get("slots") or []) if isinstance(done, dict) and done.get("date") == today else set()
            await repo.set_runtime(SLOTS_DONE, {"date": today, "slots": sorted(slots | {slot})})
            report = await rounds.run("programmato", deadline=deadline, round_start=now)
            await _remember(repo, report, f"programmato delle {slot}", now)
        elif action == "richiesta":
            await repo.delete_runtime(leads.ROUND_REQUEST)
            trigger = str(request.get("trigger") or "richiesto") if isinstance(request, dict) else "richiesto"
            member_id = request.get("member_id") if isinstance(request, dict) else None
            member = next((m for m in await repo.list_members() if m.id == member_id), None)
            if member is not None and not member.is_owner:
                report = await leads._run_for(rt.context, rounds, trigger, member, deadline=deadline, round_start=now)
            else:
                report = await rounds.run(trigger, deadline=deadline, round_start=now)
            await _remember(repo, report, trigger, now)
        else:
            trigger = str(continuation.get("trigger") or "giro")
            try:
                since = datetime.fromisoformat(str(continuation.get("since")))
            except ValueError:
                since = now  # seguito salvato dalla versione precedente
            report = await rounds.run(f"{trigger} · seguito", search=False, deadline=deadline, round_start=since)
            await _remember(repo, report, trigger, since)
    finally:
        await repo.release_lease(leads.ROUND_LEASE)
    return action


async def tick(rt: Runtime, now: datetime | None = None) -> dict[str, str]:
    now = now or datetime.now(UTC)
    local = now.astimezone(rt.config.timezone)
    out: dict[str, str] = {}
    await rt.repo.heartbeat()
    try:
        out["webhook"] = await ensure_webhook(rt)
    except Exception as exc:  # noqa: BLE001 - il resto del controllo va fatto comunque
        log.exception("Webhook non registrato")
        out["webhook"] = f"errore ({exc.__class__.__name__})"
    try:
        for message in await rt.app.bot_data["watcher"].check():
            await handlers.notify_members(rt.context, message)
    except Exception:  # noqa: BLE001
        log.exception("Controllo delle impostazioni non riuscito")
    if local.hour == 3 and await rt.repo.get_runtime(PURGE_DONE) != local.date().isoformat():
        await rt.repo.set_runtime(PURGE_DONE, local.date().isoformat())
        removed = await rt.repo.purge_expired()
        out["pulizia"] = str(removed)
    out["giro"] = await maybe_round(rt, now)
    return out


async def run_tick(secret_header: str | None, config: Config | None = None) -> tuple[int, dict[str, str]]:
    async with open_runtime(config) as rt:
        if not _same(secret_header, await _secret(rt.repo, TICK_SECRET, "BOT_TICK_SECRET")):
            return 401, {}
        return 200, await tick(rt)
