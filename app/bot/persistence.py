"""Memoria delle persone tra una chiamata e l'altra (modalità senza server).

Su Vercel il bot si avvia a ogni messaggio e poi si spegne: le modifiche in corso di ogni persona
(«scrivi il nuovo testo», «incolla le recensioni») si salvano nel database, tabella bot_user_state.
Solo i dati delle persone: niente dati di chat, del bot o dei pulsanti.
"""

from __future__ import annotations

from typing import Any

from telegram.ext import BasePersistence, PersistenceInput

from app.db.repository import Repository


class RepositoryPersistence(BasePersistence[dict[str, Any], dict[str, Any], dict[str, Any]]):
    def __init__(self, repo: Repository) -> None:
        super().__init__(
            store_data=PersistenceInput(bot_data=False, chat_data=False, user_data=True, callback_data=False),
            update_interval=60,
        )
        self.repo = repo

    # dati delle persone
    async def get_user_data(self) -> dict[int, dict[str, Any]]:
        return await self.repo.all_user_states()

    async def update_user_data(self, user_id: int, data: dict[str, Any]) -> None:
        await self.repo.save_user_state(user_id, dict(data))

    async def refresh_user_data(self, user_id: int, user_data: dict[str, Any]) -> None:
        return None  # caricati tutti all'avvio della chiamata

    async def drop_user_data(self, user_id: int) -> None:
        await self.repo.save_user_state(user_id, {})

    # il resto non si conserva
    async def get_chat_data(self) -> dict[int, dict[str, Any]]:
        return {}

    async def update_chat_data(self, chat_id: int, data: dict[str, Any]) -> None:
        return None

    async def refresh_chat_data(self, chat_id: int, chat_data: dict[str, Any]) -> None:
        return None

    async def drop_chat_data(self, chat_id: int) -> None:
        return None

    async def get_bot_data(self) -> dict[str, Any]:
        return {}

    async def update_bot_data(self, data: dict[str, Any]) -> None:
        return None

    async def refresh_bot_data(self, bot_data: dict[str, Any]) -> None:
        return None

    async def get_callback_data(self) -> None:
        return None

    async def update_callback_data(self, data: Any) -> None:
        return None

    async def get_conversations(self, name: str) -> dict:
        return {}

    async def update_conversation(self, name: str, key: tuple[int | str, ...], new_state: object | None) -> None:
        return None

    async def flush(self) -> None:
        return None
