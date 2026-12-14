"""Rilegge impostazioni e stato e segnala cosa è cambiato.

Le impostazioni si modificano dal gestionale (o dall'editor di Supabase):
il bot non va ripubblicato, le rilegge ogni pochi minuti.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.db.repository import Repository
from app.domain.models import Settings, State
from app.domain.settings_view import diff_settings, diff_state

SNAPSHOT_KEY = "impostazioni_viste"


class SettingsWatcher:
    def __init__(self, repo: Repository) -> None:
        self.repo = repo
        self.settings: Settings | None = None
        self.state: State | None = None

    async def load(self) -> None:
        self.settings = await self.repo.get_settings()
        self.state = await self.repo.get_state()

    def acknowledge_state(self, state: State) -> None:
        """Una modifica fatta dal bot è già stata comunicata: non ripeterla."""
        self.state = state

    async def persist(self) -> None:
        """Col bot sempre acceso la memoria basta; senza server si salva (vedi PersistentSettingsWatcher)."""
        return None

    async def check(self) -> list[str]:
        """Restituisce i messaggi da inviare (vuoto se non è cambiato nulla)."""
        if self.settings is None or self.state is None:
            await self.load()
            return []
        messages: list[str] = []

        settings = await self.repo.get_settings()
        if settings.version != self.settings.version:
            changes = diff_settings(self.settings, settings)
            if changes:
                who = f" da {settings.updated_by}" if settings.updated_by else ""
                messages.append("⚙️ Impostazioni aggiornate" + who + ":\n" + "\n".join(changes))
            self.settings = settings

        state = await self.repo.get_state()
        if state.version != self.state.version:
            changes = diff_state(self.state, state)
            if changes:
                who = f" da {state.updated_by}" if state.updated_by else ""
                messages.append("🔔 Stato aggiornato" + who + ":\n" + "\n".join(changes))
            self.state = state

        return messages


def _to_json(obj: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in dataclasses.asdict(obj).items():
        if isinstance(value, Decimal):
            value = str(value)
        elif isinstance(value, datetime):
            value = value.isoformat()
        out[key] = value
    return out


def _from_json(cls: type, data: dict[str, Any]) -> Any:
    values: dict[str, Any] = {}
    for f in dataclasses.fields(cls):
        if f.name not in data:
            continue
        value = data[f.name]
        kind = str(f.type)
        if value is not None and "Decimal" in kind:
            value = Decimal(str(value))
        elif value is not None and "datetime" in kind:
            value = datetime.fromisoformat(value)
        values[f.name] = value
    return cls(**values)


class PersistentSettingsWatcher(SettingsWatcher):
    """Senza server il bot non resta acceso: le ultime impostazioni viste stanno nel database (bot_runtime)."""

    async def load(self) -> None:
        saved = await self.repo.get_runtime(SNAPSHOT_KEY)
        if saved:
            try:
                self.settings = _from_json(Settings, saved["settings"])
                self.state = _from_json(State, saved["state"])
                return
            except (KeyError, TypeError, ValueError):
                pass
        await super().load()
        await self.persist()

    async def check(self) -> list[str]:
        if self.settings is None or self.state is None:
            await self.load()
        before = (self.settings.version if self.settings else None, self.state.version if self.state else None)
        messages = await super().check()
        after = (self.settings.version if self.settings else None, self.state.version if self.state else None)
        if after != before:
            await self.persist()
        return messages

    async def persist(self) -> None:
        if self.settings is not None and self.state is not None:
            await self.repo.set_runtime(SNAPSHOT_KEY, {"settings": _to_json(self.settings), "state": _to_json(self.state)})
