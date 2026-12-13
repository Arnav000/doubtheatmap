import logging
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from app.api import router
from app.bundle import fetch_image
from app.cloudinary import download_pdf
from app.config import load_settings
from app.db import make_engine
from app.generation import GenerationConfig
from app.generation import run_forever as run_generation
from app.logs import clean_request_id, request_id
from app.logs import setup as setup_logging
from app.pricing import check_priced
from app.prompts import DEFAULT_PROMPT_VERSION, load_prompt
from app.providers import make_provider
from app.worker import run_forever

setup_logging()
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    engine = make_engine(settings.database_url)
    app.state.settings = settings
    app.state.engine = engine
    stop = threading.Event()
    worker: threading.Thread | None = None
    if settings.cloudinary is not None:  # set exactly when the worker is enabled
        creds = settings.cloudinary
        worker = threading.Thread(
            target=run_forever,
            args=(engine, settings, lambda public_id: download_pdf(public_id, creds), stop),
            name="text-extraction-worker",
            daemon=True,
        )
        worker.start()
    app.state.generation = None
    generator: threading.Thread | None = None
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
    if cfg is not None:
        app.state.generation = cfg
        generator = threading.Thread(
            target=run_generation,
            args=(engine, cfg, stop, settings.worker_poll_seconds),
            name="generation-worker",
            daemon=True,
        )
        generator.start()
    yield
    stop.set()
    for thread in (worker, generator):
        if thread is not None:
            thread.join(timeout=10)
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
