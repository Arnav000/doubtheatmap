"""Hotspots for a whole lecture, read from the database, and snapshots of them."""

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import Connection, Engine, text

from app.hotspots import Hotspot, Mark, detect

# A student counts as present in live mode if their page polled within this
# window. Must match ACTIVE_WINDOW_SECONDS in apps/web/lib/heatmap-data.ts,
# which shows the same "active now" number to the teacher.
ACTIVE_WINDOW_SECONDS = 120
GRID_SIZES = (8, 12, 16)


class LectureNotFound(Exception):
    pass


class HotspotGone(Exception):
    """Nothing to snapshot: the hotspot the teacher clicked no longer exists
    (marks changed), or the slide has no hotspots at all."""


@dataclass(frozen=True)
class LectureHotspots:
    grid_size: int
    active_students: int
    by_slide: dict[int, list[Hotspot]]


def _active_students(conn: Connection, lecture_id: str, live: bool) -> int:
    """The denominator for the percentage threshold.

    All students who joined the lecture, or, while it's live, only those seen
    polling recently. Never "students who marked something": that would make
    every percentage look high (see docs/decisions.md, D-018).
    """
    recent = 'AND "lastSeenAt" >= now() - make_interval(secs => :window)' if live else ""
    return int(
        conn.execute(
            text(f'SELECT count(*) FROM "Participant" WHERE "lectureId" = :lecture_id {recent}'),
            {"lecture_id": lecture_id, "window": ACTIVE_WINDOW_SECONDS},
        ).scalar_one()
    )


def _load(conn: Connection, lecture_id: str, teacher_id: str, grid_size: int) -> LectureHotspots:
    lecture = conn.execute(
        text('SELECT "currentSlide" FROM "Lecture" WHERE id = :id AND "teacherId" = :teacher_id'),
        {"id": lecture_id, "teacher_id": teacher_id},
    ).first()
    if lecture is None:
        raise LectureNotFound
    active = _active_students(conn, lecture_id, live=lecture[0] is not None)

    marks: dict[int, list[Mark]] = defaultdict(list)
    slide_numbers = conn.execute(
        text('SELECT "slideNumber" FROM "Slide" WHERE "lectureId" = :id ORDER BY "slideNumber"'),
        {"id": lecture_id},
    ).scalars()
    for n in slide_numbers:
        marks[n] = []
    rows = conn.execute(
        text(
            """SELECT s."slideNumber", m."participantId", m.x, m.y, m."wholeSlide"
               FROM "ConfusionMark" m JOIN "Slide" s ON s.id = m."slideId"
               WHERE s."lectureId" = :id"""
        ),
        {"id": lecture_id},
    )
    for slide_number, participant_id, x, y, whole in rows:
        marks[slide_number].append(Mark(str(participant_id), x, y, whole))

    return LectureHotspots(
        grid_size=grid_size,
        active_students=active,
        by_slide={n: detect(ms, grid_size, active) for n, ms in sorted(marks.items())},
    )


def lecture_hotspots(engine: Engine, lecture_id: str, teacher_id: str, grid_size: int) -> LectureHotspots:
    with engine.connect() as conn:
        return _load(conn, lecture_id, teacher_id, grid_size)


@dataclass(frozen=True)
class Snapshot:
    id: str
    hotspot: Hotspot
    active_students: int


def snapshot(
    engine: Engine, lecture_id: str, teacher_id: str, slide_number: int, grid_size: int, key: str | None
) -> list[Snapshot]:
    """Freezes one hotspot (by key) or all hotspots on a slide (key=None).

    Detection runs again here, on the server, in the same transaction as the
    insert: the browser only names which hotspot it means, so it can't make
    up a bbox or counts.
    """
    with engine.begin() as conn:
        current = _load(conn, lecture_id, teacher_id, grid_size)
        on_slide = current.by_slide.get(slide_number, [])
        chosen = on_slide if key is None else [h for h in on_slide if h.key == key]
        if not chosen:
            raise HotspotGone(
                "There are no hotspots on this slide."
                if key is None
                else "That hotspot changed as new marks came in. Pick it again."
            )
        slide_id = conn.execute(
            text('SELECT id FROM "Slide" WHERE "lectureId" = :id AND "slideNumber" = :n'),
            {"id": lecture_id, "n": slide_number},
        ).scalar_one()
        saved = []
        for h in chosen:
            x, y, w, hh = h.bbox
            new_id = conn.execute(
                text(
                    """INSERT INTO "Hotspot"
                       ("slideId", x, y, w, h, "markCount", "uniqueStudents", "activeStudents", "gridSize")
                       VALUES (:slide_id, :x, :y, :w, :h, :marks, :students, :active, :grid)
                       RETURNING id"""
                ),
                {
                    "slide_id": slide_id,
                    "x": x,
                    "y": y,
                    "w": w,
                    "h": hh,
                    "marks": h.mark_count,
                    "students": h.unique_students,
                    "active": current.active_students,
                    "grid": grid_size,
                },
            ).scalar_one()
            saved.append(Snapshot(str(new_id), h, current.active_students))
        return saved
