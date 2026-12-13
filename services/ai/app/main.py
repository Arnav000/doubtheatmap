import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from app.api import router
from app.blob import download
from app.bundle import fetch_image
from app.config import load_settings
from app.db import make_engine
from app.generation import GenerationConfig
from app.logs import clean_request_id, request_id
from app.logs import setup as setup_logging
from app.pricing import check_priced
from app.prompts import DEFAULT_PROMPT_VERSION, load_prompt
from app.providers import make_provider

setup_logging()
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    # Many short-lived instances share Neon's pooled URL (a transaction pooler),
    # so no server-side prepared statements (D-053).
    engine = make_engine(settings.database_url, prepare_threshold=None)
    app.state.settings = settings
    app.state.engine = engine
    app.state.download = download
    app.state.generation = None
    cfg: GenerationConfig | None = None
    if settings.ai_provider and settings.ai_model:
        try:
            # Checked at boot, not on the first job: a model we can't cost, a
            # missing prompt file, or a provider client without its API key.
            check_priced(settings.ai_model)
            load_prompt(DEFAULT_PROMPT_VERSION)
            cfg = GenerationConfig(
                provider=make_provider(settings.ai_provider, settings.ai_model),
                prompt_version=DEFAULT_PROMPT_VERSION,
                cost_cap_usd=settings.ai_cost_cap_usd,
                max_attempts=settings.generation_max_attempts,
                stale_lock_seconds=settings.generation_stale_lock_seconds,
                fetch_image=fetch_image,
            )
        except Exception:
            # Generation stays off (the API answers 503), but hotspots keep working.
            log.exception("AI generation is misconfigured and turned off")
    app.state.generation = cfg
    yield
    engine.dispose()


# No CORS: the browser never calls this service. Only Next.js does, server to
# server, with X-Internal-Secret (see app/api.py).
app = FastAPI(title="DoubtHeatmap AI service", lifespan=lifespan)
app.include_router(router)


@app.middleware("http")
async def with_request_id(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """Takes X-Request-Id from Next.js (or makes one), logs under it and echoes it back."""
    rid = clean_request_id(request.headers.get("x-request-id"))
    token = request_id.set(rid)
    start = time.perf_counter()
    try:
        response = await call_next(request)
        log.info(
            "request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "ms": round((time.perf_counter() - start) * 1000),
            },
        )
    finally:
        request_id.reset(token)
    response.headers["X-Request-Id"] = rid
    return response


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
