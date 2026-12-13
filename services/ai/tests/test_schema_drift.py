"""Fails when app/models.py no longer matches the schema Prisma migrated.

Prisma owns the schema; this test is what makes the hand-written mirror safe.
"""

from typing import Any

from sqlalchemy import Engine, inspect
from sqlalchemy import types as sa

from app.models import Base

PRISMA_INTERNAL_TABLES = {"_prisma_migrations"}


def kind(column_type: Any) -> str:
    """Reduce a SQLAlchemy type (declared or reflected) to a comparable label."""
    if isinstance(column_type, sa.Enum):
        return f"enum:{column_type.name}"
    if isinstance(column_type, sa.Uuid):
        return "uuid"
    if isinstance(column_type, sa.DateTime):
        return f"timestamp(tz={bool(column_type.timezone)})"
    if isinstance(column_type, sa.Float):  # DOUBLE PRECISION
        return "float"
    if isinstance(column_type, sa.Numeric):  # NUMERIC/DECIMAL (Float, a subclass, is matched above)
        return f"numeric({column_type.precision},{column_type.scale})"
    if isinstance(column_type, sa.JSON):  # JSONB and JSON
        return "json"
    if isinstance(column_type, sa.Boolean):
        return "bool"
    if isinstance(column_type, sa.Integer):
        return "integer"
    if isinstance(column_type, sa.String):  # TEXT and VARCHAR both
        return "text"
    return type(column_type).__name__


def declared() -> dict[str, dict[str, tuple[str, bool]]]:
    return {
        table.name: {col.name: (kind(col.type), bool(col.nullable)) for col in table.columns}
        for table in Base.metadata.sorted_tables
    }


def reflected(engine: Engine) -> dict[str, dict[str, tuple[str, bool]]]:
    insp = inspect(engine)
    return {
        name: {col["name"]: (kind(col["type"]), bool(col["nullable"])) for col in insp.get_columns(name)}
        for name in insp.get_table_names()
        if name not in PRISMA_INTERNAL_TABLES
    }


def test_models_match_migrated_schema(engine: Engine) -> None:
    db, mirror = reflected(engine), declared()
    assert set(db) == set(mirror), "tables differ between Prisma and app/models.py"
    for table in db:
        assert db[table] == mirror[table], f"columns differ in {table}"
