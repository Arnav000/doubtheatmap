"""Internal routes. Only Next.js calls these, server to server.

Next.js checks the teacher's session and lecture ownership first, then calls
here with X-Internal-Secret and the teacher's id (X-Teacher-Id). The id is
used for logging and to re-check ownership in SQL.
"""

import hmac
import logging
import uuid
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import Engine, text

from app import prepare
from app.config import Settings
from app.dashboard import dashboard, export_csv
from app.generation import (
    DEFAULT_CONTEXT_MODE,
    BudgetReached,
    ContextModeName,
    GenerationConfig,
    JobBusy,
    claimable,
    drain,
    list_explanations,
    owns_lecture,
    regenerate,
    request_explanations,
    review_summary,
)
from app.hotspots import Hotspot, threshold
from app.lecture_hotspots import GRID_SIZES, HotspotGone, LectureNotFound, lecture_hotspots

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


class ExplainIn(BaseModel):
    slideNumber: int = Field(ge=1)
    grid: int
    # One hotspot's key, or omitted for every hotspot on the slide.
    key: str | None = Field(default=None, max_length=40)
    contextMode: ContextModeName = DEFAULT_CONTEXT_MODE


class RequestedOut(BaseModel):
    jobId: str
    hotspotId: str
    status: str
    cached: bool


def get_generation(request: Request) -> GenerationConfig:
    cfg: GenerationConfig | None = request.app.state.generation
    if cfg is None:
        raise HTTPException(status_code=503, detail="AI generation isn't configured on the server.")
    return cfg


GenerationDep = Annotated[GenerationConfig, Depends(get_generation)]


@router.post("/lectures/{lecture_id}/explanations", status_code=201)
def create_explanations(
    lecture_id: uuid.UUID, body: ExplainIn, engine: EngineDep, cfg: GenerationDep, teacher_id: TeacherId
) -> list[RequestedOut]:
    try:
        requested = request_explanations(
            engine,
            cfg,
            str(lecture_id),
            str(teacher_id),
            body.slideNumber,
            _grid(body.grid),
            body.key,
            body.contextMode,
        )
    except (LectureNotFound, LookupError):
        raise HTTPException(status_code=404, detail="Lecture or slide not found.") from None
    except (HotspotGone, BudgetReached) as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except httpx.HTTPError:
        log.exception("slide image download failed", extra={"lecture_id": str(lecture_id)})
        raise HTTPException(status_code=502, detail="Couldn't load the slide image. Try again.") from None
    log.info(
        "explanations requested",
        extra={
            "teacher_id": str(teacher_id),
            "lecture_id": str(lecture_id),
            "job_ids": [r.job_id for r in requested],
            "hotspot_ids": [r.hotspot_id for r in requested],
            "cached": sum(r.cached for r in requested),
        },
    )
    return [
        RequestedOut(jobId=r.job_id, hotspotId=r.hotspot_id, status=r.status, cached=r.cached)
        for r in requested
    ]


@router.get("/lectures/{lecture_id}/explanations")
def get_explanations(
    lecture_id: uuid.UUID, engine: EngineDep, cfg: GenerationDep, teacher_id: TeacherId
) -> dict[str, Any]:
    with engine.connect() as conn:
        if not owns_lecture(conn, str(lecture_id), str(teacher_id)):
            raise HTTPException(status_code=404, detail="Lecture not found.")
        summary = review_summary(conn, str(lecture_id))
        return {
            "model": cfg.provider.model,
            "spentUsd": summary["costUsd"],
            "capUsd": str(cfg.cost_cap_usd),
            # Next.js starts a drain only when one would find work (D-053).
            "claimable": claimable(conn, cfg.stale_lock_seconds),
            "summary": summary,
            "items": list_explanations(conn, str(lecture_id)),
        }


@router.post("/jobs/{job_id}/regenerate", status_code=201)
def regenerate_job(
    job_id: uuid.UUID, engine: EngineDep, cfg: GenerationDep, teacher_id: TeacherId
) -> RequestedOut:
    try:
        r = regenerate(engine, cfg, str(teacher_id), str(job_id))
    except LookupError:
        raise HTTPException(status_code=404, detail="Job not found.") from None
    except (JobBusy, BudgetReached) as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    log.info(
        "regeneration requested",
        extra={
            "teacher_id": str(teacher_id),
            "source_job_id": str(job_id),
            "job_id": r.job_id,
            "hotspot_id": r.hotspot_id,
            "cached": r.cached,
        },
    )
    return RequestedOut(jobId=r.job_id, hotspotId=r.hotspot_id, status=r.status, cached=r.cached)


def _study_flag_or_404(engine: Engine, lecture_id: uuid.UUID, teacher_id: uuid.UUID) -> bool:
    """Whether the lecture runs as a study; 404 unless this teacher owns it."""
    with engine.connect() as conn:
        holdout = conn.execute(
            text('SELECT holdout FROM "Lecture" WHERE id = :id AND "teacherId" = :t'),
            {"id": str(lecture_id), "t": str(teacher_id)},
        ).scalar()
    if holdout is None:
        raise HTTPException(status_code=404, detail="Lecture not found.")
    return bool(holdout)


@router.get("/lectures/{lecture_id}/dashboard")
def get_dashboard(lecture_id: uuid.UUID, engine: EngineDep, teacher_id: TeacherId) -> dict[str, Any]:
    holdout = _study_flag_or_404(engine, lecture_id, teacher_id)
    with engine.connect() as conn:
        return dashboard(conn, str(lecture_id), str(teacher_id), holdout)


@router.get("/lectures/{lecture_id}/export.csv")
def get_export(lecture_id: uuid.UUID, engine: EngineDep, teacher_id: TeacherId) -> Response:
    _study_flag_or_404(engine, lecture_id, teacher_id)
    with engine.connect() as conn:
        body = export_csv(conn, str(lecture_id))
    log.info("pilot export", extra={"teacher_id": str(teacher_id), "lecture_id": str(lecture_id)})
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="lecture_{lecture_id}.csv"',
            "Cache-Control": "private, no-store",
        },
    )


class PrepareIn(BaseModel):
    maxPages: int = Field(ge=1, le=1000)


class PreparedOut(BaseModel):
    pageCount: int


@router.post("/lectures/{lecture_id}/prepare")
def prepare_slides(
    lecture_id: uuid.UUID, body: PrepareIn, request: Request, engine: EngineDep, teacher_id: TeacherId
) -> PreparedOut:
    """Renders and reads the lecture's PDF into slides (D-053). 422 with a
    message for the teacher when the file can't be used."""
    settings: Settings = request.app.state.settings
    if settings.blob is None:
        raise HTTPException(status_code=503, detail="Slide storage isn't configured.")
    try:
        n = prepare.prepare_lecture(
            engine, settings.blob, request.app.state.download, str(lecture_id), str(teacher_id), body.maxPages
        )
    except prepare.LectureNotFound:
        raise HTTPException(status_code=404, detail="Lecture not found.") from None
    except prepare.PrepareRejected as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return PreparedOut(pageCount=n)


class DrainedOut(BaseModel):
    processed: int


@router.post("/generation/drain")
def drain_generation(engine: EngineDep, cfg: GenerationDep) -> DrainedOut:
    """Runs queued explanation jobs. Only a teacher's request queues one, so
    calling this never starts generation on its own."""
    return DrainedOut(processed=drain(engine, cfg))
