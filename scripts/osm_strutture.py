"""Elenco delle strutture ricettive d'Italia da OpenStreetMap, per il bot (una volta al mese).

Lo esegue GitHub (.github/workflows/strutture-osm.yml) dopo aver scaricato le aree da Geofabrik
(oggi «centro», dove sono le zone attive) e filtrato con osmium le strutture del target:

    osmium tags-filter centro.osm.pbf nwr/tourism=guest_house,apartment,chalet -o strutture.osm.pbf
    osmium export strutture.osm.pbf -f geojsonseq --add-unique-id=type_id -o strutture.geojsonseq
    python scripts/osm_strutture.py strutture.geojsonseq app/data/osm_strutture.json.gz centro

Si tengono solo le strutture con un nome e solo i dati che servono (nessun dato di persone):
posizione, tipo, telefono, email, sito, indirizzo, CIN. Dati © OpenStreetMap contributors, ODbL.
"""

from __future__ import annotations

import gzip
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

KEEP = (
    "name", "tourism", "guest_house",
    "phone", "contact:phone", "mobile", "contact:mobile", "contact:whatsapp",
    "email", "contact:email", "website", "contact:website", "url",
    "addr:street", "addr:housenumber", "addr:postcode", "addr:city",
)
WANTED = {"guest_house", "apartment", "chalet"}


def _points(geometry: dict[str, Any]) -> list[list[float]]:
    kind, coords = geometry.get("type"), geometry.get("coordinates")
    if kind == "Point":
        return [coords]
    if kind == "LineString":
        return list(coords)
    if kind == "Polygon":
        return list(coords[0])
    if kind == "MultiPolygon":
        return [p for polygon in coords for p in polygon[0]]
    return []


def center(geometry: dict[str, Any]) -> tuple[float, float] | None:
    """Centro approssimato (media dei vertici): basta per sapere in quale cella del radar sta."""
    points = _points(geometry or {})
    if not points:
        return None
    lon = sum(p[0] for p in points) / len(points)
    lat = sum(p[1] for p in points) / len(points)
    return round(lat, 6), round(lon, 6)


def compact(feature: dict[str, Any]) -> list[Any] | None:
    tags = feature.get("properties") or {}
    if tags.get("tourism") not in WANTED or not str(tags.get("name") or "").strip():
        return None
    where = center(feature.get("geometry") or {})
    raw_id = str(feature.get("id") or "")  # n123, w456, r789
    kinds = {"n": "node", "w": "way", "r": "relation", "a": "way"}
    if not where or not raw_id or raw_id[0] not in kinds:
        return None
    kept = {k: str(tags[k])[:200] for k in KEEP if tags.get(k)}
    for key, value in tags.items():  # CIN scritto sulla mappa (ref:CIN e simili)
        if "cin" in key.lower() and key not in kept:
            kept[key] = str(value)[:40]
    return [f"{kinds[raw_id[0]]}/{raw_id[1:]}", where[0], where[1], kept]


def read_features(path: Path):
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip().lstrip("\x1e")  # geojsonseq: separatore RS a inizio riga
            if line:
                yield json.loads(line)


def build(source: Path, target: Path, areas: str = "italia") -> int:
    rows = [row for row in (compact(f) for f in read_features(source)) if row]
    rows.sort(key=lambda r: r[0])
    data = {
        "generato": datetime.now(UTC).date().isoformat(),
        "fonte": f"OpenStreetMap (Geofabrik, aree: {areas}) - © OpenStreetMap contributors, ODbL",
        "strutture": rows,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(target, "wt", encoding="utf-8", compresslevel=9) as out:
        json.dump(data, out, ensure_ascii=False, separators=(",", ":"))
    return len(rows)


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit("uso: python scripts/osm_strutture.py strutture.geojsonseq app/data/osm_strutture.json.gz [aree]")
    count = build(Path(sys.argv[1]), Path(sys.argv[2]), *(sys.argv[3:4] or ["italia"]))
    print(f"Strutture salvate: {count}")
