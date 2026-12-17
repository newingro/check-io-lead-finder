"""Bot senza server (Vercel a chiamata + controllo ogni 5 minuti da Supabase)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from app.bot import leads
from app.bot.persistence import RepositoryPersistence
from app.db.memory import InMemoryRepository
from app.serverless import CONTINUE, SLOTS_DONE, decide, due_slot, maybe_round, tick
from app.services.rounds import CONTINUE_NOTE, RoundReport
from app.services.settings_watch import PersistentSettingsWatcher
from tests.fakes import FakeBot
from tests.test_leads import ALL_DAY, SENDER, FakeAnthropic, FakePlaces, google_place, make_repo, make_round

ROME = ZoneInfo("Europe/Rome")
WEEK = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]


# ── Giri programmati: quale fare adesso ──────────────────────
def test_giro_programmato_nella_finestra_e_una_sola_volta():
    local = datetime(2026, 12, 14, 9, 10, tzinfo=ROME)  # lunedì
    assert due_slot(local, ["09:00", "15:00"], WEEK, None) == "09:00"
    assert due_slot(local, ["09:00"], WEEK, {"date": "2026-12-14", "slots": ["09:00"]}) is None
    assert due_slot(local, ["09:00"], WEEK, {"date": "2026-12-13", "slots": ["09:00"]}) == "09:00"  # ieri
    assert due_slot(local.replace(hour=8, minute=55), ["09:00"], WEEK, None) is None  # troppo presto
    assert due_slot(local.replace(hour=9, minute=50), ["09:00"], WEEK, None) is None  # finestra di 45 minuti passata
    assert due_slot(local, ["09:00"], ["mar"], None) is None  # oggi non si lavora
    assert due_slot(local, ["9-00", "09:00"], WEEK, None) == "09:00"  # orari scritti male ignorati


def test_cosa_fa_il_controllo():
    day = datetime(2026, 12, 14, 11, 0, tzinfo=ROME)
    night = day.replace(hour=23)
    assert decide(local=day, paused=True, request={"trigger": "x"}, continuation=None, slot=None) == "richiesta"
    assert decide(local=day, paused=True, request=None, continuation={"cards_left": 2}, slot="09:00") is None
    assert decide(local=day, paused=False, request=None, continuation={"cards_left": 2}, slot="09:00") == "programmato"
    assert decide(local=day, paused=False, request=None, continuation={"cards_left": 2}, slot=None) == "seguito"
    assert decide(local=night, paused=False, request=None, continuation={"cards_left": 2}, slot=None) is None
    assert decide(local=day, paused=False, request=None, continuation=None, slot=None) is None


# ── Memoria tra una chiamata e l'altra ───────────────────────
async def test_memoria_delle_persone_salvata_nel_database():
    repo = InMemoryRepository()
    persistence = RepositoryPersistence(repo)
    assert persistence.store_data.user_data and not persistence.store_data.chat_data
    await persistence.update_user_data(42, {"modifica": "testo A"})
    assert await RepositoryPersistence(repo).get_user_data() == {42: {"modifica": "testo A"}}
    await persistence.update_user_data(42, {})  # niente in corso: la riga sparisce
    assert repo.user_states == {}
    await persistence.update_user_data(7, {"x": 1})
    await persistence.drop_user_data(7)
    assert await persistence.get_user_data() == {}


async def test_turno_di_lavoro_un_giro_alla_volta():
    repo = InMemoryRepository()
    assert await repo.acquire_lease("giro_in_corso", 60)
    assert not await repo.acquire_lease("giro_in_corso", 60)
    await repo.release_lease("giro_in_corso")
    assert await repo.acquire_lease("giro_in_corso", 60)


async def test_impostazioni_viste_ricordate_tra_le_chiamate():
    repo = InMemoryRepository()
    first = PersistentSettingsWatcher(repo)
    assert await first.check() == []  # prima volta: si ricorda come sono, nessun avviso
    repo.change_settings(min_score=75)
    second = PersistentSettingsWatcher(repo)  # chiamata dopo: bot ripartito da zero
    messages = await second.check()
    assert len(messages) == 1 and "75" in messages[0]
    assert await PersistentSettingsWatcher(repo).check() == []  # avviso già dato, non si ripete


# ── Giri con tempo massimo ───────────────────────────────────
async def test_giro_fermato_dal_tempo_massimo_continua_senza_ricerca():
    repo, _ = await make_repo()
    places = FakePlaces([google_place("g1", "Baita"), google_place("g2", "Chalet", phone="+39 333 765 4321")])
    service, notifier = make_round(repo, places, FakeAnthropic())
    past = datetime(2000, 1, 1, tzinfo=UTC)
    report = await service.run("prova", deadline=past)
    assert report.unfinished and report.searches == 0 and report.analyzed == 0 and report.proposed == 0
    assert CONTINUE_NOTE in notifier.summaries[0]

    report = await service.run("prova", deadline=past + timedelta(days=365 * 100))
    assert not report.unfinished and report.searches == 1 and report.proposed == 2
    calls = len(places.calls)
    report = await service.run("prova · seguito", search=False, cards_limit=0)
    assert len(places.calls) == calls and report.searches == 0 and report.proposed == 0


# ── /cerca senza server: si prenota, parte al controllo ──────
def _context(repo: InMemoryRepository, rounds: Any) -> Any:
    app = SimpleNamespace(bot=FakeBot(), bot_data={"repo": repo, "rounds": rounds, "serverless": True})
    return SimpleNamespace(application=app, bot=app.bot)


async def test_cerca_senza_server_prenota_il_giro():
    repo, owner = await make_repo()
    service, _ = make_round(repo, FakePlaces([]))
    context = _context(repo, service)
    assert await leads.start_round(context, "avviato da Matteo", requester=owner)
    assert await repo.get_runtime(leads.ROUND_REQUEST) == {"trigger": "avviato da Matteo", "member_id": owner.id}
    assert not await leads.start_round(context, "di nuovo", requester=owner)  # già prenotato
    await repo.delete_runtime(leads.ROUND_REQUEST)
    await repo.acquire_lease(leads.ROUND_LEASE, 60)
    assert not await leads.start_round(context, "durante un giro", requester=owner)  # giro in corso


class FakeRounds:
    def __init__(self, unfinished: list[bool]) -> None:
        self.unfinished = unfinished
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def run(self, trigger: str, **options: Any) -> RoundReport:
        self.calls.append((trigger, options))
        report = RoundReport(trigger=trigger, started_at=datetime.now(UTC), proposed=2)
        report.unfinished = self.unfinished.pop(0) if self.unfinished else False
        return report


def _runtime(repo: InMemoryRepository, rounds: Any) -> Any:
    from app.services.settings_watch import SettingsWatcher

    app = SimpleNamespace(bot=FakeBot(), bot_data={"repo": repo, "rounds": rounds, "watcher": SettingsWatcher(repo)})
    return SimpleNamespace(
        repo=repo, rounds=rounds, app=app, config=SimpleNamespace(timezone=ROME),
        context=SimpleNamespace(bot=app.bot, application=app),
    )


async def test_controllo_fa_il_giro_programmato_e_poi_il_seguito(monkeypatch):
    monkeypatch.delenv("BOT_PUBLIC_URL", raising=False)
    monkeypatch.delenv("VERCEL_PROJECT_PRODUCTION_URL", raising=False)
    repo, _ = await make_repo(run_times=["09:00"], run_days=WEEK)
    await repo.update_state(paused=False, mode=None, updated_by="prova")
    rounds = FakeRounds([True, False])
    rt = _runtime(repo, rounds)
    now = datetime(2026, 12, 14, 8, 5, tzinfo=UTC)  # 9:05 a Roma

    out = await tick(rt, now)
    assert out["giro"] == "programmato" and "indirizzo" in out["webhook"] and repo.heartbeats
    assert rounds.calls[0][0] == "programmato" and rounds.calls[0][1]["deadline"] > now
    assert await repo.get_runtime(SLOTS_DONE) == {"date": "2026-12-14", "slots": ["09:00"]}
    assert await repo.get_runtime(CONTINUE) == {"trigger": "programmato delle 09:00", "since": now.isoformat()}
    assert rounds.calls[0][1]["round_start"] == now

    assert await maybe_round(rt, now + timedelta(minutes=5)) == "seguito"
    trigger, options = rounds.calls[1]
    assert trigger == "programmato delle 09:00 · seguito" and options["search"] is False
    assert options["round_start"] == now  # le schede già mandate dall'inizio del giro contano
    assert await repo.get_runtime(CONTINUE) is None  # finito
    assert await maybe_round(rt, now + timedelta(minutes=10)) == "niente da fare"  # 09:00 già fatto oggi
    assert await repo.acquire_lease(leads.ROUND_LEASE, 1)  # il turno è stato liberato


async def test_controllo_esegue_il_giro_chiesto_dal_commerciale():
    repo, owner = await make_repo()
    seller = await repo.create_member("Riccardo", "commerciale", ALL_DAY)
    seller = await repo.link_member_directly(seller.id, 2002, 2002, "ricc")
    rounds = FakeRounds([False])
    rt = _runtime(repo, rounds)
    await repo.set_runtime(leads.ROUND_REQUEST, {"trigger": "avviato da Riccardo", "member_id": seller.id})
    assert await maybe_round(rt, datetime(2026, 12, 14, 22, 0, tzinfo=UTC)) == "richiesta"  # anche in pausa e di sera
    assert rounds.calls[0][0] == "avviato da Riccardo"
    assert await repo.get_runtime(leads.ROUND_REQUEST) is None
    assert any(chat == 2002 and "Giro finito" in text for chat, text in rt.app.bot.sent)  # esito al commerciale
    assert SENDER == owner.name


async def test_giro_gia_in_corso_non_ne_parte_un_altro():
    repo, _ = await make_repo()
    rounds = FakeRounds([])
    rt = _runtime(repo, rounds)
    await repo.set_runtime(leads.ROUND_REQUEST, {"trigger": "x", "member_id": None})
    await repo.acquire_lease(leads.ROUND_LEASE, 60)
    assert await maybe_round(rt, datetime(2026, 12, 14, 10, 0, tzinfo=UTC)) == "giro già in corso"
    assert rounds.calls == [] and await repo.get_runtime(leads.ROUND_REQUEST)


def test_i_file_letti_dal_bot_restano_nella_pubblicazione():
    """vercel.json non deve escludere file che il bot legge (offerta per Claude, elenco OpenStreetMap)."""
    import json
    from pathlib import Path

    from app.ai.prompts import OFFER_PATH
    from app.integrations.osm import DATA_FILE

    root = Path(__file__).resolve().parent.parent
    config = json.loads((root / "vercel.json").read_text())
    for function in config["functions"].values():
        excluded = function.get("excludeFiles", "").strip("{}/*").split(",")
        for needed in (OFFER_PATH, DATA_FILE):
            top = needed.relative_to(root).parts[0]
            assert top not in [e.strip("{}/* ") for e in excluded], f"{top} escluso ma serve al bot"
    assert OFFER_PATH.exists()
