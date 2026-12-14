"""Controllo ogni 5 minuti (lo chiama Supabase con pg_cron): giri, segnale di vita, avvisi."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

# la cartella del progetto (con i pacchetti `api` e `app`) deve essere importabile
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api._asgi import header, lifespan, read_body, respond  # noqa: E402

from app.serverless import run_tick  # noqa: E402

log = logging.getLogger("checkio.tick")


async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
    if scope["type"] == "lifespan":
        await lifespan(receive, send)
        return
    if scope["type"] != "http":
        return
    if scope.get("method") != "POST":
        await respond(send, 405, {"ok": False})
        return
    await read_body(receive)
    try:
        status, result = await run_tick(header(scope, "x-tick-secret"))
    except Exception as exc:  # noqa: BLE001
        log.exception("Controllo non riuscito")
        status, result = 500, {"errore": exc.__class__.__name__}
    await respond(send, status, result)
