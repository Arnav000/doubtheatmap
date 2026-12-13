"""The internal hotspot and explanation-request routes, against a Prisma-migrated database."""

import uuid
from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api import router
from app.config import Settings
from tests.fakes import config

SECRET = "test-internal-secret-at-least-32-characters"


@dataclass
class Seeded:
    teacher_id: str
    lecture_id: str
    slide_ids: list[str]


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


def seed(engine: Engine, email: str = "t@example.com", code: str = "HOT234", slides: int = 2) -> Seeded:
    with engine.begin() as conn:
        teacher_id = conn.execute(
            text(
                """INSERT INTO "Teacher" (name, email, "passwordHash") VALUES ('T', :e, 'x') RETURNING id"""
            ),
            {"e": email},
        ).scalar_one()
        lecture_id = conn.execute(
            text(
                """INSERT INTO "Lecture" ("teacherId", name, topic, "joinCode", "pdfPublicId", "pageCount")
                   VALUES (:t, 'L', 'Topic', :code, :pid, :n) RETURNING id"""
            ),
            {"t": teacher_id, "code": code, "pid": f"pdf/{code}", "n": slides},
        ).scalar_one()
        slide_ids = [
            str(
                conn.execute(
                    text(
                        """INSERT INTO "Slide" ("lectureId", "slideNumber", "imageUrl")
                           VALUES (:l, :n, 'u') RETURNING id"""
                    ),
                    {"l": lecture_id, "n": n},
                ).scalar_one()
            )
            for n in range(1, slides + 1)
        ]
    return Seeded(str(teacher_id), str(lecture_id), slide_ids)


def add_students(engine: Engine, lecture_id: str, n: int, seen_minutes_ago: int = 0) -> list[str]:
    with engine.begin() as conn:
        return [
            str(
                conn.execute(
                    text(
                        """INSERT INTO "Participant" ("lectureId", "lastSeenAt")
                           VALUES (:l, now() - make_interval(mins => :ago)) RETURNING id"""
                    ),
                    {"l": lecture_id, "ago": seen_minutes_ago},
                ).scalar_one()
            )
            for _ in range(n)
        ]


def mark(engine: Engine, slide_id: str, participants: list[str], x: float | None, y: float | None) -> None:
    with engine.begin() as conn:
        for p in participants:
            conn.execute(
                text(
                    """INSERT INTO "ConfusionMark" ("slideId", "participantId", x, y, "wholeSlide")
                       VALUES (:s, :p, :x, :y, :w)"""
                ),
                {"s": slide_id, "p": p, "x": x, "y": y, "w": x is None},
            )


def headers(teacher_id: str, secret: str = SECRET) -> dict[str, str]:
    return {"X-Internal-Secret": secret, "X-Teacher-Id": teacher_id}


def test_rejects_missing_or_wrong_secret(client: TestClient, clean_db: Engine) -> None:
    s = seed(clean_db)
    url = f"/internal/lectures/{s.lecture_id}/hotspots"
    assert client.get(url, headers={"X-Teacher-Id": s.teacher_id}).status_code == 401
    assert client.get(url, headers=headers(s.teacher_id, "wrong" * 10)).status_code == 401
    assert client.get(url, headers=headers(s.teacher_id)).status_code == 200


def test_hotspots_per_slide(client: TestClient, clean_db: Engine) -> None:
    s = seed(clean_db)
    students = add_students(clean_db, s.lecture_id, 10)
    mark(clean_db, s.slide_ids[0], students[:4], 0.30, 0.55)  # 12×12 grid: cell (3, 6)
    mark(clean_db, s.slide_ids[0], students[4:5], 0.31, 0.56)  # same cell, 5th student
    mark(clean_db, s.slide_ids[1], students[:2], 0.9, 0.9)  # only 2: not a hotspot

    res = client.get(f"/internal/lectures/{s.lecture_id}/hotspots?grid=12", headers=headers(s.teacher_id))
    assert res.status_code == 200
    body = res.json()
    assert (body["grid"], body["activeStudents"], body["threshold"]) == (12, 10, 3)
    first, second = body["slides"]
    assert second == {"slideNumber": 2, "hotspots": []}
    [h] = first["hotspots"]
    assert h["key"] == "3.6.1.1"
    assert h["bbox"] == pytest.approx({"x": 3 / 12, "y": 6 / 12, "w": 1 / 12, "h": 1 / 12})
    assert (h["uniqueStudents"], h["markCount"], h["wholeSlideStudents"]) == (5, 5, 0)


def test_live_mode_counts_only_recent_students(client: TestClient, clean_db: Engine) -> None:
    s = seed(clean_db)
    here = add_students(clean_db, s.lecture_id, 20)
    add_students(clean_db, s.lecture_id, 20, seen_minutes_ago=30)  # joined, then left
    mark(clean_db, s.slide_ids[0], here[:4], 0.5, 0.5)
    url = f"/internal/lectures/{s.lecture_id}/hotspots?grid=8"

    # Not live: all 40 joined count, so a cell needs 6 students.
    body = client.get(url, headers=headers(s.teacher_id)).json()
    assert (body["activeStudents"], body["threshold"], body["slides"][0]["hotspots"]) == (40, 6, [])

    # Live: only the 20 present count, so 4 students are enough (15% of 20 = 3, min 3).
    with clean_db.begin() as conn:
        conn.execute(text("""UPDATE "Lecture" SET "currentSlide" = 1 WHERE id = :id"""), {"id": s.lecture_id})
    body = client.get(url, headers=headers(s.teacher_id)).json()
    assert (body["activeStudents"], body["threshold"]) == (20, 3)
    assert len(body["slides"][0]["hotspots"]) == 1


def test_other_teacher_and_bad_input(client: TestClient, clean_db: Engine) -> None:
    s = seed(clean_db)
    other = seed(clean_db, email="other@example.com", code="OTH234")
    url = f"/internal/lectures/{s.lecture_id}/hotspots"
    assert client.get(url, headers=headers(other.teacher_id)).status_code == 404
    assert (
        client.get(f"/internal/lectures/{uuid.uuid4()}/hotspots", headers=headers(s.teacher_id)).status_code
        == 404
    )
    assert client.get(url + "?grid=10", headers=headers(s.teacher_id)).status_code == 422
    assert client.get(url, headers={"X-Internal-Secret": SECRET, "X-Teacher-Id": "nope"}).status_code == 422


def snapshot_rows(engine: Engine) -> list[tuple[float, float, float, float, int, int, int, int, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """SELECT x, y, w, h, "markCount", "uniqueStudents", "activeStudents",
                          "gridSize", source::text
                   FROM "Hotspot" ORDER BY x"""
            )
        ).all()
    return [tuple(r) for r in rows]


def test_explain_freezes_the_server_computed_hotspot(client: TestClient, clean_db: Engine) -> None:
    s = seed(clean_db)
    students = add_students(clean_db, s.lecture_id, 10)
    mark(clean_db, s.slide_ids[0], students[:3], 0.1, 0.1)  # 8×8 cell (0, 0)
    mark(clean_db, s.slide_ids[0], students[3:7], 0.9, 0.9)  # 8×8 cell (7, 7)
    url = f"/internal/lectures/{s.lecture_id}/explanations"

    res = client.post(
        url, json={"slideNumber": 1, "grid": 8, "key": "7.7.1.1"}, headers=headers(s.teacher_id)
    )
    assert res.status_code == 201
    [saved] = res.json()
    assert (saved["status"], saved["cached"]) == ("queued", False)
    assert snapshot_rows(clean_db) == [(7 / 8, 7 / 8, 1 / 8, 1 / 8, 4, 4, 10, 8, "organic")]

    # Later marks don't change the snapshot.
    mark(clean_db, s.slide_ids[0], students[7:], 0.9, 0.9)
    assert snapshot_rows(clean_db)[0][5] == 4

    # "Explain all" covers every hotspot on the slide. The (7, 7) region is
    # unchanged apart from its student count, so its queued job is reused.
    res = client.post(url, json={"slideNumber": 1, "grid": 8}, headers=headers(s.teacher_id))
    assert res.status_code == 201
    by_cached = {r["cached"]: r for r in res.json()}
    assert by_cached[True]["jobId"] == saved["jobId"]
    assert by_cached[False]["status"] == "queued"
    assert len(snapshot_rows(clean_db)) == 2


def test_explaining_a_vanished_hotspot_is_a_conflict(client: TestClient, clean_db: Engine) -> None:
    s = seed(clean_db)
    students = add_students(clean_db, s.lecture_id, 10)
    mark(clean_db, s.slide_ids[0], students[:3], 0.1, 0.1)
    url = f"/internal/lectures/{s.lecture_id}/explanations"
    h = headers(s.teacher_id)

    # A key the server doesn't compute (e.g. a forged bigger box) is refused.
    res = client.post(url, json={"slideNumber": 1, "grid": 8, "key": "0.0.8.8"}, headers=h)
    assert res.status_code == 409
    assert res.json()["detail"] == "That hotspot changed as new marks came in. Pick it again."
    # Nothing hot on slide 2.
    res = client.post(url, json={"slideNumber": 2, "grid": 8}, headers=h)
    assert (res.status_code, res.json()["detail"]) == (409, "There are no hotspots on this slide.")
    # Another teacher can't snapshot this lecture.
    other = seed(clean_db, email="other@example.com", code="OTH234")
    assert (
        client.post(url, json={"slideNumber": 1, "grid": 8}, headers=headers(other.teacher_id)).status_code
        == 404
    )
    assert snapshot_rows(clean_db) == []


def test_bbox_check_constraint(clean_db: Engine) -> None:
    s = seed(clean_db)
    insert = text(
        """INSERT INTO "Hotspot"
           ("slideId", x, y, w, h, "markCount", "uniqueStudents", "activeStudents", "gridSize")
           VALUES (:s, :x, 0, :w, 0.5, 3, 3, 3, 8)"""
    )
    with clean_db.begin() as conn:  # a box ending exactly on the edge is fine
        conn.execute(insert, {"s": s.slide_ids[0], "x": 5 / 12, "w": 7 / 12})
    for bad in ({"x": 0.6, "w": 0.5}, {"x": -0.1, "w": 0.2}, {"x": 0.1, "w": 0.0}):
        with pytest.raises(Exception, match="Hotspot_bbox_check"), clean_db.begin() as conn:
            conn.execute(insert, {"s": s.slide_ids[0], **bad})
