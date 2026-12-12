import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import router
from app.cloudinary import download_pdf
from app.config import load_settings
from app.db import make_engine
from app.worker import run_forever

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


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
    yield
    stop.set()
    if worker is not None:
        worker.join(timeout=10)
    engine.dispose()


# No CORS: the browser never calls this service. Only Next.js does, server to
# server, with X-Internal-Secret (see app/api.py).
app = FastAPI(title="DoubtHeatmap AI service", lifespan=lifespan)
app.include_router(router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
