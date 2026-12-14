"""Piccoli aiuti ASGI comuni alle due funzioni di Vercel (senza librerie in più)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# la cartella del progetto (con il pacchetto `app`) deve essere importabile
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


async def read_body(receive: Any, limit: int = 1_000_000) -> bytes:
    body = b""
    more = True
    while more:
        message = await receive()
        body += message.get("body", b"")
        more = message.get("more_body", False)
        if len(body) > limit:
            raise ValueError("corpo troppo grande")
    return body


def header(scope: dict[str, Any], name: str) -> str | None:
    wanted = name.lower().encode()
    for key, value in scope.get("headers") or []:
        if key.lower() == wanted:
            return value.decode("latin-1")
    return None


async def respond(send: Any, status: int, payload: Any = None) -> None:
    body = json.dumps(payload if payload is not None else {"ok": status < 400}, ensure_ascii=False).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json; charset=utf-8")]})
    await send({"type": "http.response.body", "body": body})


async def lifespan(receive: Any, send: Any) -> None:
    while True:
        message = await receive()
        if message["type"] == "lifespan.startup":
            await send({"type": "lifespan.startup.complete"})
        elif message["type"] == "lifespan.shutdown":
            await send({"type": "lifespan.shutdown.complete"})
            return
