"""SQLAlchemy mirror of prisma/schema.prisma.

Prisma owns the schema and every migration. This file only mirrors it so the
Python side gets typed table definitions. tests/test_schema_drift.py compares
it with a database migrated by Prisma and fails on any difference.
"""

import enum
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Double, Enum, ForeignKey, Integer, String, Text, Uuid, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

UUID_DEFAULT = text("gen_random_uuid()")
NOW_DEFAULT = text("CURRENT_TIMESTAMP")


class Base(DeclarativeBase):
    pass


class TextStatus(enum.StrEnum):
    pending = "pending"
    running = "running"
    done = "done"
    failed = "failed"


text_status_enum = Enum(
    TextStatus,
    name="TextStatus",
    create_type=False,
    values_callable=lambda e: [m.value for m in e],
)


class HotspotSource(enum.StrEnum):
    organic = "organic"
    curated = "curated"


hotspot_source_enum = Enum(
    HotspotSource,
    name="HotspotSource",
    create_type=False,
    values_callable=lambda e: [m.value for m in e],
)


def _ts(nullable: bool = False, default: bool = True) -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True),
        nullable=nullable,
        server_default=NOW_DEFAULT if default else None,
    )


class Teacher(Base):
    __tablename__ = "Teacher"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    name: Mapped[str] = mapped_column(Text)
    email: Mapped[str] = mapped_column(Text, unique=True)
    passwordHash: Mapped[str] = mapped_column(Text)
    createdAt: Mapped[datetime] = _ts()


class Lecture(Base):
    __tablename__ = "Lecture"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    teacherId: Mapped[str] = mapped_column(Uuid(as_uuid=False), ForeignKey("Teacher.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    topic: Mapped[str] = mapped_column(Text)
    joinCode: Mapped[str] = mapped_column(Text, unique=True)
    pdfPublicId: Mapped[str] = mapped_column(Text, unique=True)
    pageCount: Mapped[int] = mapped_column(Integer)
    currentSlide: Mapped[int | None] = mapped_column(Integer, nullable=True)
    textStatus: Mapped[TextStatus] = mapped_column(text_status_enum, server_default=text("'pending'"))
    textAttempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    textLockedAt: Mapped[datetime | None] = _ts(nullable=True, default=False)
    textError: Mapped[str | None] = mapped_column(Text, nullable=True)
    createdAt: Mapped[datetime] = _ts()


class Slide(Base):
    __tablename__ = "Slide"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    lectureId: Mapped[str] = mapped_column(Uuid(as_uuid=False), ForeignKey("Lecture.id", ondelete="CASCADE"))
    slideNumber: Mapped[int] = mapped_column(Integer)
    imageUrl: Mapped[str] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    createdAt: Mapped[datetime] = _ts()


class Participant(Base):
    __tablename__ = "Participant"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    lectureId: Mapped[str] = mapped_column(Uuid(as_uuid=False), ForeignKey("Lecture.id", ondelete="CASCADE"))
    createdAt: Mapped[datetime] = _ts()
    lastSeenAt: Mapped[datetime] = _ts()


class ConfusionMark(Base):
    __tablename__ = "ConfusionMark"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    slideId: Mapped[str] = mapped_column(Uuid(as_uuid=False), ForeignKey("Slide.id", ondelete="CASCADE"))
    participantId: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("Participant.id", ondelete="CASCADE")
    )
    x: Mapped[float | None] = mapped_column(Double, nullable=True)
    y: Mapped[float | None] = mapped_column(Double, nullable=True)
    wholeSlide: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    createdAt: Mapped[datetime] = _ts()


class Hotspot(Base):
    """A frozen snapshot of a detected hotspot (see app/hotspots.py)."""

    __tablename__ = "Hotspot"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    slideId: Mapped[str] = mapped_column(Uuid(as_uuid=False), ForeignKey("Slide.id", ondelete="CASCADE"))
    x: Mapped[float] = mapped_column(Double)
    y: Mapped[float] = mapped_column(Double)
    w: Mapped[float] = mapped_column(Double)
    h: Mapped[float] = mapped_column(Double)
    markCount: Mapped[int] = mapped_column(Integer)
    uniqueStudents: Mapped[int] = mapped_column(Integer)
    activeStudents: Mapped[int] = mapped_column(Integer)
    gridSize: Mapped[int] = mapped_column(Integer)
    source: Mapped[HotspotSource] = mapped_column(hotspot_source_enum, server_default=text("'organic'"))
    createdAt: Mapped[datetime] = _ts()


class RateLimitBucket(Base):
    __tablename__ = "RateLimitBucket"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    windowStart: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)
