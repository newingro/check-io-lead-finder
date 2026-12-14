"""Webhook di Telegram: ogni messaggio o pulsante premuto arriva qui (Vercel, a chiamata)."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

# la cartella del progetto (con i pacchetti `api` e `app`) deve essere importabile
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api._asgi import header, lifespan, read_body, respond  # noqa: E402

from app.serverless import handle_update  # noqa: E402

log = logging.getLogger("checkio.webhook")


async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
    if scope["type"] == "lifespan":
        await lifespan(receive, send)
        return
    if scope["type"] != "http":
        return
    if scope.get("method") != "POST":
        await respond(send, 405, {"ok": False})
        return
    try:
        payload = json.loads(await read_body(receive) or b"{}")
    except ValueError:
        await respond(send, 400, {"ok": False})
        return
    answered = False

    async def accepted() -> None:  # segreto giusto: «ricevuto» subito, poi il lavoro
        nonlocal answered
        answered = True
        await respond(send, 200)

    try:
        status = await handle_update(payload, header(scope, "x-telegram-bot-api-secret-token"), accepted=accepted)
    except Exception:  # noqa: BLE001 - a Telegram si risponde sempre, l'errore resta nei log
        log.exception("Aggiornamento di Telegram non gestito")
        status = 200
    if not answered:
        await respond(send, status)
