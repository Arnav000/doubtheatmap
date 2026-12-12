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
    cloudinary: CloudinaryCredentials
    worker_enabled: bool
    worker_poll_seconds: float
    text_max_attempts: int
    # A `running` job whose lock is older than this is assumed to belong to a
    # worker that died (e.g. a Render restart) and is claimed again.
    text_stale_lock_seconds: int


def load_settings() -> Settings:
    return Settings(
        database_url=_required("DATABASE_URL"),
        cloudinary=CloudinaryCredentials(
            cloud_name=_required("CLOUDINARY_CLOUD_NAME"),
            api_key=_required("CLOUDINARY_API_KEY"),
            api_secret=_required("CLOUDINARY_API_SECRET"),
        ),
        worker_enabled=os.environ.get("WORKER_ENABLED", "true").lower() == "true",
        worker_poll_seconds=float(os.environ.get("WORKER_POLL_SECONDS", "2")),
        text_max_attempts=int(os.environ.get("TEXT_MAX_ATTEMPTS", "3")),
        text_stale_lock_seconds=int(os.environ.get("TEXT_STALE_LOCK_SECONDS", "600")),
    )
