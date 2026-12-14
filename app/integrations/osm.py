"""Ricerca delle strutture su OpenStreetMap: gratis, senza chiave e senza carta.

Al posto di Google Places quando non c'è GOOGLE_MAPS_API_KEY.
- Giri: Overpass API, tutte le strutture ricettive (B&B, affittacamere, case vacanze, chalet) dentro una
  cella del radar, con i dati pubblici della mappa: nome, indirizzo, telefono, email, sito.
- /analizza: Nominatim, ricerca per nome e comune in Italia.
OpenStreetMap non ha recensioni né voti: l'analisi si basa su sito, annunci e canali.
Uso leggero come chiedono le regole dei servizi pubblici (pochi giri al giorno, un nome che identifica
il programma, più server Overpass se uno è occupato). Dati © OpenStreetMap contributors, licenza ODbL.
"""

from __future__ import annotations

import gzip
import json
import logging
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

from app.domain.dedupe import Candidate, is_mobile, normalize_phone
from app.integrations.google_places import FoundPlace, PlacesError, SearchResult, platform_of
from app.integrations.website import _CIN

log = logging.getLogger(__name__)

OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
# Elenco mensile preparato da GitHub (scripts/osm_strutture.py): niente server pubblici durante i giri
DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "osm_strutture.json.gz"
USER_AGENT = "lead-finder-bot/1.0 (strutture ricettive; uso leggero)"
MAX_RESULTS = 60  # strutture per cella: le altre al giro dopo
TIMEOUT = 40.0

# Solo il target: hotel, ostelli e campeggi non si cercano nemmeno.
TOURISM_TARGET = ("guest_house", "apartment", "chalet")
SEARCH_QUERY = "strutture ricettive (OpenStreetMap)"  # una sola ricerca per cella: la mappa non distingue le parole

TYPE_LABELS = {
    "bed_and_breakfast": "b&b",
    "farmstay": "agriturismo",
    "agritourism": "agriturismo",
    "apartment": "casa vacanze",
    "chalet": "casa vacanze",
    "guest_house": "affittacamere",
}
EXCLUDED_TOURISM = {"hotel": "hotel", "motel": "hotel", "hostel": "ostello", "camp_site": "campeggio",
                    "caravan_site": "campeggio"}


def _values(tags: dict[str, str], *keys: str) -> list[str]:
    out: list[str] = []
    for key in keys:
        for part in re.split(r"[;,]", tags.get(key) or ""):
            if part.strip():
                out.append(part.strip())
    return out


def _phone(tags: dict[str, str]) -> str | None:
    """Il cellulare se c'è (si scrive su WhatsApp), altrimenti il primo numero."""
    numbers = _values(tags, "mobile", "contact:mobile", "contact:whatsapp", "phone", "contact:phone")
    for number in numbers:
        if is_mobile(normalize_phone(number)):
            return number
    return numbers[0] if numbers else None


def _address(tags: dict[str, str]) -> str | None:
    street = " ".join(x for x in (tags.get("addr:street"), tags.get("addr:housenumber")) if x)
    city = " ".join(x for x in (tags.get("addr:postcode"), tags.get("addr:city")) if x)
    text = ", ".join(x for x in (street, city) if x)
    return text or None


def _cin(tags: dict[str, str]) -> str | None:
    """Codice Identificativo Nazionale, se qualcuno l'ha scritto sulla mappa (stesso controllo del sito)."""
    for key, value in tags.items():
        if "cin" in key.lower() or key.lower().startswith("ref"):
            found = _CIN.findall(value or "")
            if found:
                return re.sub(r"\s", "", found[0]).upper()
    return None


def parse_element(element: dict[str, Any], *, display_name: str | None = None) -> FoundPlace:
    """Un oggetto della mappa (nodo, via o relazione) come struttura, con i soli dati che servono."""
    tags: dict[str, str] = dict(element.get("tags") or {})
    kind = str(element.get("type") or "node")  # node, way o relation
    osm_id = element.get("id")
    tourism = tags.get("tourism")
    center = element.get("center") or {}
    lat = element.get("lat", center.get("lat"))
    lon = element.get("lon", center.get("lon"))
    website = next(iter(_values(tags, "website", "contact:website", "url")), None)
    listing_urls: dict[str, str] = {}
    if osm_id:
        listing_urls["openstreetmap"] = f"https://www.openstreetmap.org/{kind}/{osm_id}"
    platform = platform_of(website)
    if platform:  # il "sito" è in realtà un annuncio su un portale
        listing_urls[platform] = website  # type: ignore[assignment]
        website = None
    subtype = tags.get("guest_house") or ""
    exclusion = EXCLUDED_TOURISM.get(tourism or "")
    if any(k.startswith(("disused:", "abandoned:", "was:")) for k in tags) and not tags.get("tourism"):
        exclusion = "chiusa"
    name = (tags.get("name") or "").strip()
    candidate = Candidate(
        name=name,
        address=_address(tags) or display_name,
        latitude=float(lat) if lat is not None else None,
        longitude=float(lon) if lon is not None else None,
        google_place_id=f"osm:{kind}/{osm_id}" if osm_id else None,  # identificativo della fonte (impronta)
        phone=_phone(tags),
        email=next(iter(_values(tags, "email", "contact:email")), None),
        website=website,
        cin=_cin(tags),
        property_type=TYPE_LABELS.get(subtype) or TYPE_LABELS.get(tourism or ""),
        listing_urls=listing_urls,
    )
    types = [t for t in (tourism, subtype) if t]
    return FoundPlace(candidate, [], tourism, types, None, exclusion, 0)


def overpass_query(bounds: tuple[float, float, float, float], limit: int = MAX_RESULTS) -> str:
    south, west, north, east = bounds
    box = f"{south:.6f},{west:.6f},{north:.6f},{east:.6f}"
    wanted = "|".join(TOURISM_TARGET)
    return f'[out:json][timeout:25];nwr["tourism"~"^({wanted})$"]["name"]({box});out center tags {limit};'


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower().replace("&", " e ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


class LocalStrutture:
    """Le strutture d'Italia scaricate una volta al mese: [id, lat, lon, dati] per riga."""

    def __init__(self, rows: list[list[Any]], generated: str | None = None) -> None:
        self.rows = rows
        self.generated = generated

    @staticmethod
    def element(row: list[Any]) -> dict[str, Any]:
        kind, _, osm_id = str(row[0]).partition("/")
        return {"type": kind, "id": int(osm_id) if osm_id.isdigit() else osm_id, "lat": row[1], "lon": row[2],
                "tags": dict(row[3])}

    def in_bounds(self, bounds: tuple[float, float, float, float]) -> list[dict[str, Any]]:
        south, west, north, east = bounds
        return [self.element(r) for r in self.rows if south <= r[1] <= north and west <= r[2] <= east]

    def by_name(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """Le strutture col nome (e il comune) più simili alla ricerca."""
        wanted = set(_plain(query).split())
        if not wanted:
            return []
        scored = []
        for row in self.rows:
            tags = row[3]
            words = set(_plain(f"{tags.get('name', '')} {tags.get('addr:city', '')} {tags.get('addr:street', '')}").split())
            name_words = set(_plain(tags.get("name", "")).split())
            if not name_words & wanted:
                continue
            score = len(words & wanted) / len(wanted)
            if score >= 0.5:
                scored.append((score, row))
        scored.sort(key=lambda x: -x[0])
        return [self.element(r) for _, r in scored[:limit]]


@lru_cache(maxsize=1)
def load_local(path: str = str(DATA_FILE)) -> LocalStrutture | None:
    """L'elenco mensile, letto una volta per avvio. None se manca (si usano i server pubblici)."""
    file = Path(path)
    if not file.exists():
        return None
    try:
        with gzip.open(file, "rt", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        log.exception("Elenco OpenStreetMap non leggibile")
        return None
    return LocalStrutture(list(data.get("strutture") or []), data.get("generato"))


class OsmClient:
    """Stessa interfaccia di PlacesClient (search, find), senza costi e senza scheda singola."""

    name = "OpenStreetMap"
    paid = False  # nessuna spesa: i limiti del gestionale servono solo a non pesare sui server pubblici
    has_details = False  # niente recensioni da leggere
    queries = [SEARCH_QUERY]

    def __init__(
        self, http: httpx.AsyncClient | None = None, urls: tuple[str, ...] = OVERPASS_URLS,
        local: LocalStrutture | None | bool = True,
    ) -> None:
        self._http = http or httpx.AsyncClient(timeout=TIMEOUT)
        self._urls = urls
        self.local = load_local() if local is True else (local or None)

    async def search(self, query: str, bounds: tuple[float, float, float, float], max_pages: int = 1) -> SearchResult:
        """Tutte le strutture del target dentro il rettangolo (sud, ovest, nord, est).

        Dall'elenco mensile se c'è (istantaneo, nessun server); altrimenti una richiesta a Overpass."""
        if self.local is not None:
            elements = self.local.in_bounds(bounds)
        else:
            elements = (await self._overpass(overpass_query(bounds))).get("elements") or []
        places = [parse_element(e) for e in elements]
        return SearchResult([p for p in places if p.candidate.name], 1)

    async def _overpass(self, query: str) -> dict[str, Any]:
        problems: list[str] = []
        for url in self._urls:  # se un server è occupato si prova il successivo
            host = httpx.URL(url).host
            try:
                response = await self._http.post(
                    url, data={"data": query}, headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                    timeout=TIMEOUT, follow_redirects=False,  # un rinvio trasformerebbe la ricerca in una pagina web
                )
            except httpx.HTTPError as exc:
                problems.append(f"{host}: {exc.__class__.__name__} {str(exc)[:80]}".strip())
                continue
            if response.status_code != 200:
                where = response.headers.get("location")
                problems.append(f"{host}: risposta {response.status_code}" + (f" verso {where[:80]}" if where else ""))
                continue
            try:
                data = response.json()
            except ValueError:
                kind = response.headers.get("content-type", "?").split(";")[0]
                sample = " ".join(response.text[:100].split())
                problems.append(f"{host}: risposta non leggibile ({kind}: {sample})")
                continue
            remark = str(data.get("remark") or "")
            if "error" in remark.lower():  # tempo scaduto o memoria finita sul server: risultati incompleti
                problems.append(f"{host}: {remark[:120]}")
                continue
            return data
        log.warning("Overpass non disponibile: %s", "; ".join(problems))
        raise PlacesError("OpenStreetMap non risponde (" + "; ".join(problems)[:450] + ")")

    async def find(self, query: str) -> SearchResult:
        """Cerca una struttura per nome e località in Italia: prima nell'elenco mensile, poi su Nominatim."""
        if self.local is not None:
            found = [parse_element(e) for e in self.local.by_name(query)]
            if found:
                return SearchResult(found, 1)
        try:
            response = await self._http.get(
                NOMINATIM_URL,
                params={"q": query, "format": "jsonv2", "extratags": 1, "addressdetails": 0, "countrycodes": "it",
                        "limit": 5, "accept-language": "it"},
                headers={"User-Agent": USER_AGENT},
                timeout=TIMEOUT,
            )
        except httpx.HTTPError as exc:
            raise PlacesError(f"OpenStreetMap non risponde ({exc.__class__.__name__})") from exc
        if response.status_code != 200:
            raise PlacesError(f"OpenStreetMap ha risposto {response.status_code}")
        places = []
        for item in response.json() or []:
            tags = {**(item.get("extratags") or {}), "name": item.get("name") or ""}
            if item.get("category") == "tourism":  # in Nominatim «type» è il valore del tag (guest_house…)
                tags.setdefault("tourism", str(item.get("type") or ""))
            element = {"type": item.get("osm_type"), "id": item.get("osm_id"), "lat": item.get("lat"),
                       "lon": item.get("lon"), "tags": tags}
            places.append(parse_element(element, display_name=item.get("display_name")))
        return SearchResult([p for p in places if p.candidate.name], 1)

    async def details(self, place_id: str) -> FoundPlace:
        raise PlacesError("Su OpenStreetMap non ci sono schede con recensioni da leggere.")
