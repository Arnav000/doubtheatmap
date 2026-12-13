"""The AI service for the end-to-end test: the real app, database, queue and
worker, with only the model and the slide image download faked. No API key,
no call to a model provider or Cloudinary.

    python -m tests.e2e_server   # reads DATABASE_URL, INTERNAL_SECRET, PORT
"""

import os

import uvicorn

import app.main as main
from tests.fakes import MODEL, FakeProvider, slide_png

os.environ.setdefault("AI_PROVIDER", "gemini")
os.environ.setdefault("AI_MODEL", MODEL)
os.environ.setdefault("WORKER_ENABLED", "false")  # text extraction needs Cloudinary
os.environ.setdefault("WORKER_POLL_SECONDS", "0.5")

main.make_provider = lambda name, model, **kw: FakeProvider(model=model)  # type: ignore[attr-defined]
main.fetch_image = lambda url: slide_png()  # type: ignore[attr-defined]

if __name__ == "__main__":
    # log_config=None keeps app.logs' JSON setup instead of uvicorn's own.
    uvicorn.run(main.app, host="127.0.0.1", port=int(os.environ.get("PORT", "8100")), log_config=None)
