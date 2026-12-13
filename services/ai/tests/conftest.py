import os
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, text

from app.db import make_engine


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
