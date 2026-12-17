"""Schede divise in parti uguali tra chi è di turno, e schede non consegnate rimesse in coda."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.domain.dedupe import Candidate, fingerprints
from tests.test_leads import ALL_DAY, NOW, SENDER, FakeAnthropic, FakeNotifier, FakePlaces, google_place, make_repo, make_round


async def _team(repo: Any) -> dict[str, Any]:
    members = {}
    for i, name in enumerate(["Diego", "Riccardo Casarosa"], start=2):
        m = await repo.create_member(name, "commerciale", ALL_DAY)
        members[name] = await repo.link_member_directly(m.id, 1000 + i, 1000 + i, f"u{i}")
    return members


def _places(n: int) -> FakePlaces:
    return FakePlaces([google_place(f"g{i}", f"Casa {i}", phone=f"+39 333 000 00{i:02d}") for i in range(n)])


async def test_schede_divise_tra_tutti_anche_con_vecchie_schede_aperte():
    repo, owner = await make_repo(cards_per_run=6)
    await _team(repo)
    # il titolare ha tante schede vecchie mai chiuse: prima non riceveva più niente
    for i in range(20):
        old = Candidate(name=f"Vecchia {i}", phone=f"+39 333 999 00{i:02d}")
        pid = await repo.insert_property(old, fingerprints(old), cell="x", provincia="047", zone="Pistoia", query="q")
        await repo.update_property(pid, status="proposto", assigned_to=owner.id, proposed_at=NOW - timedelta(days=20))
    service, notifier = make_round(repo, _places(6), FakeAnthropic())
    report = await service.run("prova")
    assert report.proposed == 6
    per_person = {name: sum(1 for n, _ in notifier.cards if n == name) for name in (SENDER, "Diego", "Riccardo Casarosa")}
    assert per_person == {SENDER: 2, "Diego": 2, "Riccardo Casarosa": 2}


async def test_a_parita_tocca_a_chi_l_ha_avuta_meno_di_recente():
    repo, _ = await make_repo(cards_per_run=1)
    await _team(repo)
    service, notifier = make_round(repo, _places(3), FakeAnthropic())
    service.clock = lambda: NOW
    await service.run("primo")
    service.clock = lambda: NOW + timedelta(hours=2)
    await service.run("secondo")
    service.clock = lambda: NOW + timedelta(hours=4)
    await service.run("terzo")
    assert sorted(n for n, _ in notifier.cards) == sorted([SENDER, "Diego", "Riccardo Casarosa"])


class BrokenFor(FakeNotifier):
    def __init__(self, broken: str) -> None:
        super().__init__()
        self.broken = broken

    async def send_card(self, member, prop):
        if member.name == self.broken:
            return None  # per esempio ha bloccato il bot
        return await super().send_card(member, prop)


async def test_scheda_non_consegnata_torna_in_coda_e_va_agli_altri():
    repo, _ = await make_repo(cards_per_run=3)
    await _team(repo)
    notifier = BrokenFor("Diego")
    service, _ = make_round(repo, _places(3), FakeAnthropic(), notifier=notifier)
    report = await service.run("prova")
    names = [n for n, _ in notifier.cards]
    assert "Diego" not in names and report.proposed == 2 and len(names) == 2
    assert any("non consegnata a Diego" in n for n in report.notes)
    statuses = sorted(r["status"] for r in repo.properties.values())
    assert statuses.count("proposto") == 2 and statuses.count("analizzato") == 1
    assert all(r["telegram_message_id"] for r in repo.properties.values() if r["status"] == "proposto")


async def test_schede_assegnate_ma_mai_arrivate_si_rimettono_in_coda():
    repo, owner = await make_repo()
    lost = Candidate(name="Persa", phone="+39 333 111 2233")
    pid = await repo.insert_property(lost, fingerprints(lost), cell="x", provincia="047", zone="Pistoia", query="q")
    await repo.update_property(pid, status="proposto", assigned_to=owner.id, proposed_at=NOW - timedelta(hours=1))
    mail = Candidate(name="Via email", email="info@esempio.it")
    mid = await repo.insert_property(mail, fingerprints(mail), cell="x", provincia="047", zone="Pistoia", query="q")
    await repo.update_property(mid, status="proposto", channel="email", proposed_at=NOW - timedelta(hours=1))
    assert await repo.release_unsent_cards(NOW - timedelta(minutes=15)) == 1
    assert (await repo.get_property(pid)).status == "analizzato" and (await repo.get_property(pid)).assigned_to is None
    assert (await repo.get_property(mid)).status == "proposto"  # le email non c'entrano


async def test_il_giro_si_completa_con_le_migliori_sotto_soglia_solo_se_mancano():
    from app.services.rounds import RoundReport

    repo, _ = await make_repo()
    await _team(repo)
    scores = [70, 55, 48, 45, 41, 39, 30]
    for i, score in enumerate(scores):
        c = Candidate(name=f"Casa {score}", phone=f"+39 333 000 22{i:02d}", cin=f"IT047023C2ABCDEF{i:02d}",
                      latitude=44.12, longitude=10.63)
        pid = await repo.insert_property(c, fingerprints(c), cell="x", provincia="047", zone="Pistoia", query="q")
        await repo.update_property(pid, status="analizzato", score=score, score_reasons=[f"+ prova {score}"])
    service, notifier = make_round(repo, None, FakeAnthropic())
    report = RoundReport(trigger="prova", started_at=NOW)
    await service.propose(report, 50, 5, "messaggi", NOW)
    sent = [prop.score for _, prop in notifier.cards]
    assert sent == [70, 55, 48, 45, 41]  # prima sopra la soglia, poi le migliori fino a 10 punti sotto
    assert report.proposed == 5 and report.below_min == 3
    report = RoundReport(trigger="altro", started_at=NOW)
    await service.propose(report, 50, 5, "messaggi", NOW)
    assert report.proposed == 0  # 39 e 30 restano fuori: troppo sotto la soglia


def test_con_openstreetmap_niente_penalita_per_voti_mancanti():
    from app.ai.prompts import analysis_system
    from app.domain.models import Property
    from app.services.analysis import analysis_payload

    osm = Property(id="a", name="B&B", status="nuovo", google_place_id="osm:node/1", created_at=NOW)
    google = Property(id="b", name="B&B", status="nuovo", google_place_id="ChIJabc", created_at=NOW)
    assert analysis_payload(osm, [])["fonte_dati"] == "OpenStreetMap"
    assert analysis_payload(google, [])["fonte_dati"] == "Google"
    assert 'SOLO se fonte_dati è "Google"' in analysis_system()


async def test_cinque_schede_a_testa_anche_nel_seguito_del_giro():
    from app.services.rounds import RoundReport

    repo, _ = await make_repo()
    await _team(repo)
    for i in range(20):
        c = Candidate(name=f"Casa {i}", phone=f"+39 333 000 33{i:02d}", cin=f"IT047023C2ABCDEG{i:02d}",
                      latitude=44.12, longitude=10.63)
        pid = await repo.insert_property(c, fingerprints(c), cell="x", provincia="047", zone="Pistoia", query="q")
        await repo.update_property(pid, status="analizzato", score=60, score_reasons=["+ prova"])
    service, notifier = make_round(repo, None, FakeAnthropic())
    # prima parte del giro: tempo finito dopo 4 schede
    report = RoundReport(trigger="giro", started_at=NOW)
    await service.propose(report, 50, 5, "messaggi", NOW, round_start=NOW, total_limit=4)
    assert report.proposed == 4
    # seguito: completa fino a 5 a testa (15 in tutto), non di più
    later = NOW + timedelta(minutes=5)
    report = RoundReport(trigger="giro · seguito", started_at=later)
    await service.propose(report, 50, 5, "messaggi", later, round_start=NOW)
    assert report.proposed == 11
    per_person = {}
    for name, _ in notifier.cards:
        per_person[name] = per_person.get(name, 0) + 1
    assert per_person == {SENDER: 5, "Diego": 5, "Riccardo Casarosa": 5}
    # un altro seguito dello stesso giro non manda altro
    report = RoundReport(trigger="giro · seguito", started_at=later)
    await service.propose(report, 50, 5, "messaggi", later + timedelta(minutes=5), round_start=NOW)
    assert report.proposed == 0
