import os
from dataclasses import dataclass
from decimal import Decimal

from app.blob import DEFAULT_API_URL, BlobStore


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing required env var {name}")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str
    # Shared with Next.js, which sends it as X-Internal-Secret on every call.
    internal_secret: str
    # Where slide images go. None only in tests that don't prepare slides.
    blob: BlobStore | None
    # Generation (Phase 3). Off unless both are set; the model is an exact,
    # pinned id and must have a price in app/pricing.py.
    ai_provider: str | None = None
    ai_model: str | None = None
    ai_cost_cap_usd: Decimal = Decimal("2.00")
    generation_max_attempts: int = 3
    # A running job's drain is cut off at Vercel's 300 s function limit, so
    # a lock older than that belongs to no live request.
    generation_stale_lock_seconds: int = 310


def load_settings() -> Settings:
    secret = _required("INTERNAL_SECRET")
    if len(secret) < 32:
        raise RuntimeError("INTERNAL_SECRET must be at least 32 characters")
    return Settings(
        database_url=_required("DATABASE_URL"),
        internal_secret=secret,
        blob=BlobStore(
            token=_required("BLOB_READ_WRITE_TOKEN"),
            api_url=os.environ.get("VERCEL_BLOB_API_URL") or DEFAULT_API_URL,
        ),
        ai_provider=os.environ.get("AI_PROVIDER") or None,
        ai_model=os.environ.get("AI_MODEL") or None,
        ai_cost_cap_usd=Decimal(os.environ.get("AI_COST_CAP_USD", "2.00")),
        generation_max_attempts=int(os.environ.get("GENERATION_MAX_ATTEMPTS", "3")),
    )
