"""Ricerca su OpenStreetMap (gratis, senza chiave): Overpass per i giri, Nominatim per /analizza."""

from __future__ import annotations

import json
from decimal import Decimal
from urllib.parse import parse_qs

import httpx
import pytest

from app.integrations.google_places import PlacesError
from app.integrations.osm import OVERPASS_URLS, SEARCH_QUERY, OsmClient, overpass_query, parse_element
from tests.test_leads import FakeAnthropic, make_repo, make_round

BOUNDS = (44.1, 10.6, 44.145, 10.6625)


def element(osm_id: int, name: str, **tags: str) -> dict:
    return {"type": "node", "id": osm_id, "lat": 44.12, "lon": 10.63, "tags": {"tourism": "guest_house", "name": name, **tags}}


OVERPASS_DATA = {
    "elements": [
        element(1, "B&B Il Faggio", **{"guest_house": "bed_and_breakfast", "phone": "+39 0573 123456;+39 333 765 4321",
                                       "email": "info@ilfaggio.it", "website": "https://ilfaggio.it",
                                       "addr:street": "Via del Bosco", "addr:housenumber": "3", "addr:city": "Abetone",
                                       "ref:CIN": "IT047023C2ABCDEFGH"}),
        {"type": "way", "id": 2, "center": {"lat": 44.13, "lon": 10.64},
         "tags": {"tourism": "apartment", "name": "Casa Neve", "website": "https://www.airbnb.it/rooms/123"}},
        element(3, "", phone="+39 333 0000000"),  # senza nome: non si può riconoscere
    ]
}


def test_struttura_dalla_mappa_con_cellulare_cin_e_annuncio():
    places = [parse_element(e) for e in OVERPASS_DATA["elements"]]
    faggio, neve, _ = places
    c = faggio.candidate
    assert c.name == "B&B Il Faggio" and c.property_type == "b&b" and c.google_place_id == "osm:node/1"
    assert c.phone == "+39 333 765 4321"  # il cellulare prima del fisso
    assert c.email == "info@ilfaggio.it" and c.website == "https://ilfaggio.it" and c.cin == "IT047023C2ABCDEFGH"
    assert c.address == "Via del Bosco 3, Abetone" and c.latitude == 44.12
    assert c.listing_urls == {"openstreetmap": "https://www.openstreetmap.org/node/1"}
    assert faggio.reviews == [] and faggio.exclusion is None
    n = neve.candidate
    assert n.property_type == "casa vacanze" and n.website is None and n.latitude == 44.13
    assert n.listing_urls["airbnb"] == "https://www.airbnb.it/rooms/123"  # il "sito" era l'annuncio


def test_query_solo_strutture_del_target_con_nome():
    query = overpass_query(BOUNDS)
    assert '"tourism"~"^(guest_house|apartment|chalet)$"' in query and '["name"]' in query
    assert "(44.100000,10.600000,44.145000,10.662500)" in query and "out center tags 60" in query


async def test_server_occupato_si_prova_il_successivo():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        assert request.headers["User-Agent"].startswith("lead-finder-bot/")
        assert "tourism" in parse_qs(request.content.decode())["data"][0]
        if len(seen) == 1:
            return httpx.Response(429, text="Too Many Requests")
        return httpx.Response(200, json=OVERPASS_DATA)

    client = OsmClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), local=None)
    result = await client.search("qualsiasi", BOUNDS)
    assert seen == [httpx.URL(OVERPASS_URLS[0]).host, httpx.URL(OVERPASS_URLS[1]).host]
    assert result.pages == 1 and [p.candidate.name for p in result.places] == ["B&B Il Faggio", "Casa Neve"]


async def test_tutti_i_server_fermi_errore_chiaro_non_quota_google():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="Too Many Requests")

    client = OsmClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), local=None)
    with pytest.raises(PlacesError) as err:
        await client.search("x", BOUNDS)
    assert "OpenStreetMap non risponde" in str(err.value)
    from app.services.google_quota import is_quota_error

    assert not is_quota_error(str(err.value))  # non blocca le ricerche per tutto il giorno
    with pytest.raises(PlacesError):
        await client.details("osm:node/1")


async def test_ricerca_per_nome_con_nominatim():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "nominatim.openstreetmap.org"
        assert request.url.params["countrycodes"] == "it" and request.url.params["extratags"] == "1"
        return httpx.Response(200, json=[{
            "osm_type": "node", "osm_id": 9, "lat": "44.12", "lon": "10.63", "category": "tourism", "type": "guest_house",
            "name": "B&B Il Faggio", "display_name": "B&B Il Faggio, Via del Bosco, Abetone, Pistoia, Toscana, Italia",
            "extratags": {"mobile": "+39 333 765 4321", "website": "https://ilfaggio.it"},
        }])

    client = OsmClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), local=None)
    result = await client.find("B&B Il Faggio Abetone")
    c = result.places[0].candidate
    assert c.google_place_id == "osm:node/9" and c.phone == "+39 333 765 4321" and "Abetone" in (c.address or "")
    assert c.property_type == "affittacamere" and c.latitude == 44.12


async def test_giro_con_openstreetmap_una_ricerca_per_cella_senza_spesa():
    repo, _ = await make_repo(searches_per_run=2)
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json=OVERPASS_DATA)

    osm = OsmClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), local=None)
    service, notifier = make_round(repo, osm, FakeAnthropic(), price=None)
    report = await service.run("prova")
    assert report.source == "OpenStreetMap" and report.searches == 2 and report.new == 2
    assert report.search_cost == Decimal(0) and report.details_requests == 0
    assert {r["query"] for r in repo.search_runs.values()} == {SEARCH_QUERY}  # le parole del gestionale non servono
    summary = notifier.summaries[0]
    assert "Ricerche OpenStreetMap: 2 · strutture trovate 4" in summary
    assert "recensioni" not in summary.split("🧠")[0] and "Google" not in summary
    assert json.dumps(report.notes).count("Google") == 0


async def test_annuncio_incollato_trovato_su_openstreetmap_anche_senza_tetto_google():
    from tests.test_leads import LISTING_TEXT, _pasted_service

    repo, _ = await make_repo(google_monthly_requests=0)  # nessun tetto Google: OpenStreetMap è gratis

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{
            "osm_type": "way", "osm_id": 77, "lat": "44.1425", "lon": "10.6633", "category": "tourism",
            "type": "chalet", "name": "Baita", "display_name": "Baita, Abetone, Pistoia, Toscana, Italia",
            "extratags": {"phone": "+39 333 123 4567"},
        }])

    osm = OsmClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), local=None)
    link = "https://www.booking.com/hotel/it/baita-abetone.html"
    located = await _pasted_service(repo, osm).locate(LISTING_TEXT, link, None, [])
    assert located.outcome == "trovata"
    prop = await repo.get_property(located.property_id)
    assert prop.phone_normalized == "+393331234567" and prop.listing_urls["booking"] == link
    assert prop.listing_urls["openstreetmap"] == "https://www.openstreetmap.org/way/77"


def test_il_link_della_mappa_non_e_un_annuncio():
    from datetime import UTC, datetime

    from app.domain.models import Property, short_term_proof
    from app.services.emails import known_platforms

    urls = {"openstreetmap": "https://www.openstreetmap.org/node/1", "booking": "https://www.booking.com/hotel/it/x.html"}
    assert short_term_proof(None, {"openstreetmap": urls["openstreetmap"]}) == []
    prop = Property(id="p", name="X", status="nuovo", listing_urls=urls, created_at=datetime.now(UTC))
    assert known_platforms(prop) == ["Booking"]


def test_password_del_database_con_simboli():
    from psycopg.conninfo import conninfo_to_dict

    from app.config import normalize_database_url

    raw = "postgresql://postgres.abc:pa!ss@wo#rd/x@aws-0-eu-west-1.pooler.supabase.com:5432/postgres"
    fixed = normalize_database_url(raw)
    info = conninfo_to_dict(fixed)
    assert info["host"] == "aws-0-eu-west-1.pooler.supabase.com" and info["port"] == "5432"
    assert info["user"] == "postgres.abc" and info["password"] == "pa!ss@wo#rd/x" and info["dbname"] == "postgres"
    ok = "postgresql://postgres.abc:semplice123@host.example.com:6543/postgres"
    assert normalize_database_url(ok) == ok and normalize_database_url(fixed) == fixed  # già a posto: invariata


def test_elenco_mensile_dal_file_di_geofabrik(tmp_path):
    """Lo script del lavoro mensile e la ricerca del bot nell'elenco, senza server."""
    from scripts.osm_strutture import build

    from app.integrations.osm import LocalStrutture, load_local

    source = tmp_path / "strutture.geojsonseq"
    features = [
        {"type": "Feature", "id": "n101", "geometry": {"type": "Point", "coordinates": [10.63, 44.12]},
         "properties": {"tourism": "guest_house", "guest_house": "bed_and_breakfast", "name": "B&B Il Faggio",
                        "mobile": "+39 333 765 4321", "addr:city": "Abetone", "operator": "Mario Rossi"}},
        {"type": "Feature", "id": "w202", "geometry": {"type": "Polygon", "coordinates": [[[10.64, 44.13], [10.65, 44.13],
         [10.65, 44.14], [10.64, 44.13]]]}, "properties": {"tourism": "apartment", "name": "Casa Neve"}},
        {"type": "Feature", "id": "n303", "geometry": {"type": "Point", "coordinates": [10.63, 44.12]},
         "properties": {"tourism": "guest_house"}},  # senza nome
        {"type": "Feature", "id": "n404", "geometry": {"type": "Point", "coordinates": [12.5, 41.9]},
         "properties": {"tourism": "chalet", "name": "Chalet Roma"}},
    ]
    source.write_text("".join("\x1e" + json.dumps(f) + "\n" for f in features), encoding="utf-8")
    target = tmp_path / "osm.json.gz"
    assert build(source, target) == 3
    local = load_local(str(target))
    assert isinstance(local, LocalStrutture) and local.generated
    assert "Mario Rossi" not in json.dumps(local.rows)  # niente dati di persone
    inside = local.in_bounds(BOUNDS)
    assert sorted(e["tags"]["name"] for e in inside) == ["B&B Il Faggio", "Casa Neve"]
    assert local.by_name("Il Faggio Abetone")[0]["id"] == 101 and local.by_name("Villa Rosa Siena") == []


async def test_giro_e_analizza_dall_elenco_senza_chiamare_i_server():
    from app.integrations.osm import LocalStrutture

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - non deve essere chiamato
        raise AssertionError("con l'elenco mensile non si chiamano i server")

    rows = [["node/1", 44.12, 10.63, {"tourism": "guest_house", "name": "B&B Il Faggio", "mobile": "+39 333 765 4321"}],
            ["way/2", 44.13, 10.64, {"tourism": "chalet", "name": "Baita Neve", "addr:city": "Abetone"}]]
    osm = OsmClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), local=LocalStrutture(rows, "2026-12-03"))
    result = await osm.search("x", BOUNDS)
    assert [p.candidate.google_place_id for p in result.places] == ["osm:node/1", "osm:way/2"]
    found = await osm.find("Baita Neve Abetone")
    assert found.places[0].candidate.name == "Baita Neve"


async def test_stesso_cin_sul_sito_e_un_doppione_e_il_giro_non_si_ferma():
    """Sulla mappa la stessa struttura può comparire due volte: il CIN del sito la riconosce."""
    from app.domain.dedupe import Candidate, fingerprints

    repo, _ = await make_repo()
    page = '<p>CIN IT047023C2ABCDEFGH</p> <a href="https://www.airbnb.it/rooms/9">Airbnb</a>'

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "rotto.example.it":
            raise httpx.ConnectError("giù")
        return httpx.Response(200, text=page, headers={"content-type": "text/html"})

    first = Candidate(name="Casa Uno", cin="IT047023C2ABCDEFGH", latitude=44.12, longitude=10.63)
    first_id = await repo.insert_property(first, fingerprints(first), cell="x", provincia="047", zone="Pistoia", query="q")
    second = Candidate(name="Casa Uno bis", website="https://casauno.example.it/", latitude=44.12, longitude=10.63)
    second_id = await repo.insert_property(second, fingerprints(second), cell="x", provincia="047", zone="Pistoia", query="q")
    broken = Candidate(name="Sito Rotto", website="https://rotto.example.it/", latitude=44.12, longitude=10.63)
    broken_id = await repo.insert_property(broken, fingerprints(broken), cell="x", provincia="047", zone="Pistoia", query="q")

    service, _ = make_round(repo, None)
    service.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await service.check_site(second_id)
    dup = await repo.get_property(second_id)
    assert dup.status == "scartato" and dup.discard_reason == "doppione" and dup.cin is None
    assert (await repo.get_property(first_id)).status == "nuovo"
    await service.check_site(broken_id)  # sito irraggiungibile: nessun errore
    assert (await repo.get_property(broken_id)).status == "nuovo"


async def test_strutture_rimaste_in_coda_senza_sito_controllato_si_controllano_prima_dell_analisi():
    from app.domain.dedupe import Candidate, fingerprints

    repo, _ = await make_repo(searches_per_run=0)
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, text="<p>CIN IT047023C2ABCDEFGH</p>", headers={"content-type": "text/html"})

    left = Candidate(name="Casa Rimasta", website="https://rimasta.example.it/", phone="+39 333 765 4321",
                     latitude=44.12, longitude=10.63)
    pid = await repo.insert_property(left, fingerprints(left), cell="x", provincia="047", zone="Pistoia", query="q")
    service, _ = make_round(repo, None, FakeAnthropic())
    service.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await service.run("prova")
    prop = await repo.get_property(pid)
    assert seen and prop.website_check and prop.cin == "IT047023C2ABCDEFGH" and prop.status != "nuovo"
