import os
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api import router
from app.config import Settings
from app.db import make_engine
from tests.fakes import config

SECRET = "test-internal-secret-at-least-32-characters"


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    """A database already migrated by `prisma migrate deploy` (CI does this).
    Tests that need it are skipped when TEST_DATABASE_URL isn't set."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    # No server-side prepared statements: the local `prisma dev` database (PGlite)
    # shares one backend across connections, so psycopg's statement names collide.
    eng = make_engine(url, prepare_threshold=None)
    yield eng
    eng.dispose()


@pytest.fixture
def clean_db(engine: Engine) -> Engine:
    with engine.begin() as conn:
        conn.execute(text('TRUNCATE "Teacher", "RateLimitBucket" CASCADE'))
    return engine


@pytest.fixture
def client(clean_db: Engine) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.state.engine = clean_db
    app.state.settings = Settings(
        database_url="unused",
        internal_secret=SECRET,
        cloudinary=None,
        worker_enabled=False,
        worker_poll_seconds=0,
        text_max_attempts=1,
        text_stale_lock_seconds=600,
    )
    app.state.generation = config()
    return TestClient(app)
