from typing import Any

from sqlalchemy import Engine, create_engine


def make_engine(database_url: str, **connect_args: Any) -> Engine:
    # Neon (and `prisma dev`) hand out postgresql:// URLs; use the psycopg 3 driver.
    if database_url.startswith("postgres://"):
        database_url = "postgresql://" + database_url.removeprefix("postgres://")
    if database_url.startswith("postgresql://"):
        database_url = "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    return create_engine(database_url, pool_pre_ping=True, connect_args=connect_args)
