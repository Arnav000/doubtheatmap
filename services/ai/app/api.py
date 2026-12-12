"""Internal routes. Only Next.js calls these, server to server.

Next.js checks the teacher's session and lecture ownership first, then calls
here with X-Internal-Secret and the teacher's id (X-Teacher-Id). The id is
used for logging and to re-check ownership in SQL.
"""

import hmac
import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Engine

from app.config import Settings
from app.hotspots import Hotspot, threshold
from app.lecture_hotspots import GRID_SIZES, HotspotGone, LectureNotFound, lecture_hotspots, snapshot

log = logging.getLogger(__name__)


def require_internal(request: Request, x_internal_secret: Annotated[str | None, Header()] = None) -> None:
    settings: Settings = request.app.state.settings
    # Constant-time comparison, so the response time doesn't leak the secret.
    if x_internal_secret is None or not hmac.compare_digest(
        x_internal_secret.encode(), settings.internal_secret.encode()
    ):
        raise HTTPException(status_code=401, detail="Unauthorized")


def get_engine(request: Request) -> Engine:
    engine: Engine = request.app.state.engine
    return engine


router = APIRouter(prefix="/internal", dependencies=[Depends(require_internal)])

EngineDep = Annotated[Engine, Depends(get_engine)]
TeacherId = Annotated[uuid.UUID, Header(alias="X-Teacher-Id")]


class BBox(BaseModel):
    x: float
    y: float
    w: float
    h: float


class HotspotOut(BaseModel):
    key: str
    bbox: BBox
    markCount: int
    uniqueStudents: int
    wholeSlideStudents: int

    @classmethod
    def of(cls, h: Hotspot) -> "HotspotOut":
        x, y, w, hh = h.bbox
        return cls(
            key=h.key,
            bbox=BBox(x=x, y=y, w=w, h=hh),
            markCount=h.mark_count,
            uniqueStudents=h.unique_students,
            wholeSlideStudents=h.whole_slide_students,
        )


class SlideHotspots(BaseModel):
    slideNumber: int
    hotspots: list[HotspotOut]


class LectureHotspotsOut(BaseModel):
    grid: int
    activeStudents: int
    # The unique-student count a cell needs to be part of a hotspot.
    threshold: int
    slides: list[SlideHotspots]


def _grid(grid: int) -> int:
    if grid not in GRID_SIZES:
        raise HTTPException(status_code=422, detail=f"grid must be one of {list(GRID_SIZES)}")
    return grid


@router.get("/lectures/{lecture_id}/hotspots")
def get_hotspots(
    lecture_id: uuid.UUID, engine: EngineDep, teacher_id: TeacherId, grid: Annotated[int, Query()] = 12
) -> LectureHotspotsOut:
    try:
        result = lecture_hotspots(engine, str(lecture_id), str(teacher_id), _grid(grid))
    except LectureNotFound:
        raise HTTPException(status_code=404, detail="Lecture not found.") from None
    return LectureHotspotsOut(
        grid=result.grid_size,
        activeStudents=result.active_students,
        threshold=threshold(result.active_students),
        slides=[
            SlideHotspots(slideNumber=n, hotspots=[HotspotOut.of(h) for h in hs])
            for n, hs in result.by_slide.items()
        ],
    )


class SnapshotIn(BaseModel):
    slideNumber: int = Field(ge=1)
    grid: int
    # One hotspot's key, or omitted for every hotspot on the slide.
    key: str | None = Field(default=None, max_length=40)


class SnapshotOut(BaseModel):
    id: str
    hotspot: HotspotOut
    activeStudents: int


@router.post("/lectures/{lecture_id}/hotspots/snapshots", status_code=201)
def create_snapshots(
    lecture_id: uuid.UUID, body: SnapshotIn, engine: EngineDep, teacher_id: TeacherId
) -> list[SnapshotOut]:
    try:
        saved = snapshot(
            engine, str(lecture_id), str(teacher_id), body.slideNumber, _grid(body.grid), body.key
        )
    except LectureNotFound:
        raise HTTPException(status_code=404, detail="Lecture not found.") from None
    except HotspotGone as gone:
        raise HTTPException(status_code=409, detail=str(gone)) from None
    log.info(
        "hotspot snapshots saved",
        extra={"teacher_id": str(teacher_id), "lecture_id": str(lecture_id), "count": len(saved)},
    )
    return [
        SnapshotOut(id=s.id, hotspot=HotspotOut.of(s.hotspot), activeStudents=s.active_students)
        for s in saved
    ]
