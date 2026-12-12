import os
from dataclasses import dataclass


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing required env var {name}")
    return value


@dataclass(frozen=True)
class CloudinaryCredentials:
    cloud_name: str
    api_key: str
    api_secret: str


@dataclass(frozen=True)
class Settings:
    database_url: str
    # Shared with Next.js, which sends it as X-Internal-Secret on every call.
    internal_secret: str
    # Only the text-extraction worker needs Cloudinary, so it's required only
    # when the worker runs.
    cloudinary: CloudinaryCredentials | None
    worker_enabled: bool
    worker_poll_seconds: float
    text_max_attempts: int
    # A `running` job whose lock is older than this is assumed to belong to a
    # worker that died (e.g. a Render restart) and is claimed again.
    text_stale_lock_seconds: int


def load_settings() -> Settings:
    worker_enabled = os.environ.get("WORKER_ENABLED", "true").lower() == "true"
    secret = _required("INTERNAL_SECRET")
    if len(secret) < 32:
        raise RuntimeError("INTERNAL_SECRET must be at least 32 characters")
    return Settings(
        database_url=_required("DATABASE_URL"),
        internal_secret=secret,
        cloudinary=CloudinaryCredentials(
            cloud_name=_required("CLOUDINARY_CLOUD_NAME"),
            api_key=_required("CLOUDINARY_API_KEY"),
            api_secret=_required("CLOUDINARY_API_SECRET"),
        )
        if worker_enabled
        else None,
        worker_enabled=worker_enabled,
        worker_poll_seconds=float(os.environ.get("WORKER_POLL_SECONDS", "2")),
        text_max_attempts=int(os.environ.get("TEXT_MAX_ATTEMPTS", "3")),
        text_stale_lock_seconds=int(os.environ.get("TEXT_STALE_LOCK_SECONDS", "600")),
    )
