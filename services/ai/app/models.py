"""SQLAlchemy mirror of prisma/schema.prisma.

Prisma owns the schema and every migration. This file only mirrors it so the
Python side gets typed table definitions. tests/test_schema_drift.py compares
it with a database migrated by Prisma and fails on any difference.
"""

import enum
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, DateTime, Double, Enum, ForeignKey, Integer, Numeric, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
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


def _pg_enum(cls: type[enum.StrEnum], name: str) -> Enum:
    return Enum(cls, name=name, create_type=False, values_callable=lambda e: [m.value for m in e])


class ContextMode(enum.StrEnum):
    crop_only = "crop_only"
    crop_full = "crop_full"
    crop_full_neighbours = "crop_full_neighbours"


class JobStatus(enum.StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"


class ContentStatus(enum.StrEnum):
    draft = "draft"
    approved = "approved"
    rejected = "rejected"
    failed = "failed"


class Confidence(enum.StrEnum):
    high = "high"
    medium = "medium"
    low = "low"


class QuizSource(enum.StrEnum):
    ai = "ai"
    teacher_transfer = "teacher_transfer"


class Arm(enum.StrEnum):
    treatment = "treatment"
    control = "control"
    open = "open"


class ReviewActionType(enum.StrEnum):
    approve = "approve"
    edit_approve = "edit_approve"
    reject = "reject"
    regenerate = "regenerate"


class RejectReason(enum.StrEnum):
    wrong = "wrong"
    off_region = "off_region"
    too_vague = "too_vague"
    too_advanced = "too_advanced"
    other = "other"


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
    holdout: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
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


def _uuid_fk(target: str) -> Mapped[str]:
    return mapped_column(Uuid(as_uuid=False), ForeignKey(target, ondelete="CASCADE"))


class GenerationJob(Base):
    __tablename__ = "GenerationJob"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    hotspotId: Mapped[str] = _uuid_fk("Hotspot.id")
    contextMode: Mapped[ContextMode] = mapped_column(_pg_enum(ContextMode, "ContextMode"))
    model: Mapped[str] = mapped_column(Text)
    promptVersion: Mapped[str] = mapped_column(Text)
    cacheKey: Mapped[str] = mapped_column(Text)
    status: Mapped[JobStatus] = mapped_column(
        _pg_enum(JobStatus, "JobStatus"), server_default=text("'queued'")
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    lockedAt: Mapped[datetime | None] = _ts(nullable=True, default=False)
    createdAt: Mapped[datetime] = _ts()
    startedAt: Mapped[datetime | None] = _ts(nullable=True, default=False)
    finishedAt: Mapped[datetime | None] = _ts(nullable=True, default=False)


class Explanation(Base):
    __tablename__ = "Explanation"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    hotspotId: Mapped[str] = _uuid_fk("Hotspot.id")
    jobId: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("GenerationJob.id", ondelete="CASCADE"), unique=True
    )
    contextMode: Mapped[ContextMode] = mapped_column(_pg_enum(ContextMode, "ContextMode"))
    model: Mapped[str] = mapped_column(Text)
    promptVersion: Mapped[str] = mapped_column(Text)
    status: Mapped[ContentStatus] = mapped_column(
        _pg_enum(ContentStatus, "ContentStatus"), server_default=text("'draft'")
    )
    regionSummary: Mapped[str | None] = mapped_column(Text, nullable=True)
    likelyConfusion: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The column is "text"; the attribute isn't, so it doesn't shadow sqlalchemy.text here.
    body: Mapped[str | None] = mapped_column("text", Text, nullable=True)
    confidence: Mapped[Confidence | None] = mapped_column(_pg_enum(Confidence, "Confidence"), nullable=True)
    needsTeacherAttention: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    rawOutput: Mapped[str] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    tokensIn: Mapped[int] = mapped_column(Integer)
    tokensOut: Mapped[int] = mapped_column(Integer)
    costUsd: Mapped[Decimal] = mapped_column(Numeric(10, 6))
    latencyMs: Mapped[int] = mapped_column(Integer)
    createdAt: Mapped[datetime] = _ts()


class QuizItem(Base):
    __tablename__ = "QuizItem"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    explanationId: Mapped[str] = _uuid_fk("Explanation.id")
    position: Mapped[int] = mapped_column(Integer)
    question: Mapped[str] = mapped_column(Text)
    options: Mapped[Any] = mapped_column(JSONB)
    answerIndex: Mapped[int] = mapped_column(Integer)
    rationale: Mapped[str] = mapped_column(Text)
    status: Mapped[ContentStatus] = mapped_column(
        _pg_enum(ContentStatus, "ContentStatus"), server_default=text("'draft'")
    )
    source: Mapped[QuizSource] = mapped_column(
        _pg_enum(QuizSource, "QuizSource"), server_default=text("'ai'")
    )
    createdAt: Mapped[datetime] = _ts()


class ReviewAction(Base):
    __tablename__ = "ReviewAction"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    teacherId: Mapped[str] = _uuid_fk("Teacher.id")
    explanationId: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("Explanation.id", ondelete="CASCADE"), nullable=True
    )
    quizItemId: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("QuizItem.id", ondelete="CASCADE"), nullable=True
    )
    action: Mapped[ReviewActionType] = mapped_column(_pg_enum(ReviewActionType, "ReviewActionType"))
    rejectReason: Mapped[RejectReason | None] = mapped_column(
        _pg_enum(RejectReason, "RejectReason"), nullable=True
    )
    beforeText: Mapped[str | None] = mapped_column(Text, nullable=True)
    afterText: Mapped[str | None] = mapped_column(Text, nullable=True)
    editDistance: Mapped[float | None] = mapped_column(Double, nullable=True)
    createdAt: Mapped[datetime] = _ts()


class ExplanationView(Base):
    __tablename__ = "ExplanationView"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    participantId: Mapped[str] = _uuid_fk("Participant.id")
    explanationId: Mapped[str] = _uuid_fk("Explanation.id")
    arm: Mapped[Arm] = mapped_column(_pg_enum(Arm, "Arm"))
    createdAt: Mapped[datetime] = _ts()


class QuizAttempt(Base):
    __tablename__ = "QuizAttempt"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    participantId: Mapped[str] = _uuid_fk("Participant.id")
    quizItemId: Mapped[str] = _uuid_fk("QuizItem.id")
    chosenIndex: Mapped[int] = mapped_column(Integer)
    correct: Mapped[bool] = mapped_column(Boolean)
    arm: Mapped[Arm] = mapped_column(_pg_enum(Arm, "Arm"))
    createdAt: Mapped[datetime] = _ts()


class HelpfulVote(Base):
    __tablename__ = "HelpfulVote"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    participantId: Mapped[str] = _uuid_fk("Participant.id")
    explanationId: Mapped[str] = _uuid_fk("Explanation.id")
    helpful: Mapped[bool] = mapped_column(Boolean)
    createdAt: Mapped[datetime] = _ts()
    updatedAt: Mapped[datetime] = _ts()


class StillConfused(Base):
    __tablename__ = "StillConfused"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True, server_default=UUID_DEFAULT)
    participantId: Mapped[str] = _uuid_fk("Participant.id")
    explanationId: Mapped[str] = _uuid_fk("Explanation.id")
    arm: Mapped[Arm] = mapped_column(_pg_enum(Arm, "Arm"))
    createdAt: Mapped[datetime] = _ts()


class RateLimitBucket(Base):
    __tablename__ = "RateLimitBucket"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    windowStart: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)
