"""Limite giornaliero delle richieste a Google.

Il progetto Google Cloud ha una quota giornaliera di ricerche (circa 100 al giorno): superata, Google
risponde 429 «Quota exceeded … per day» fino al giorno dopo. La quota riparte a mezzanotte del Pacifico
(verso le 9 di mattina in Italia), quindi il conteggio del giorno parte da lì.

Il bot si ferma prima di superarla (limite nelle Impostazioni, `google_daily_requests`) e, se Google
risponde comunque «quota superata», non riprova per il resto della giornata.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.db.repository import Repository
from app.domain.models import Settings

GOOGLE_TZ = ZoneInfo("America/Los_Angeles")

STOP_NOTE = (
    "Ricerche su {source} ferme per oggi: raggiunto il limite giornaliero ({used} su {limit}). "
    "Riprendono domani mattina verso le 9; intanto schede, email e /analizza con i dati già trovati funzionano."
)
QUOTA_NOTE = (
    "Google ha risposto «quota giornaliera superata»: ricerche ferme fino a domani mattina verso le 9. "
    "Se succede spesso, abbassa «Massimo richieste Google al giorno» nelle Impostazioni."
)


def google_day_start(now: datetime) -> datetime:
    """Inizio del giorno di Google (mezzanotte del Pacifico), in UTC."""
    local = now.astimezone(GOOGLE_TZ)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def is_quota_error(message: str) -> bool:
    text = message.lower()
    return "429" in text and ("quota" in text or "resource_exhausted" in text)


@dataclass
class DailyGoogle:
    limit: int  # 0 = nessun limite giornaliero
    used: int
    blocked: bool  # Google ha già risposto «quota superata» oggi

    def remaining(self) -> int | None:
        return None if self.limit <= 0 else max(0, self.limit - self.used)

    def exhausted(self) -> bool:
        return self.blocked or (self.limit > 0 and self.used >= self.limit)

    def note(self, source: str = "Google") -> str:
        return QUOTA_NOTE if self.blocked else STOP_NOTE.format(source=source, used=self.used, limit=self.limit)


async def daily_status(repo: Repository, settings: Settings, now: datetime) -> DailyGoogle:
    since = google_day_start(now)
    return DailyGoogle(
        limit=settings.google_daily_requests,
        used=await repo.month_google_requests(since),
        blocked=await repo.google_quota_hit(since),
    )
