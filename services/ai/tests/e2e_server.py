"""The AI service for the end-to-end test: the real app, database, queue and
slide rendering, with only the model faked and Blob pointed at the fake in
apps/web/e2e/fake-blob.mjs. No API key, no call to a model provider.

    python -m tests.e2e_server   # reads DATABASE_URL, INTERNAL_SECRET, PORT,
                                 # BLOB_READ_WRITE_TOKEN, VERCEL_BLOB_API_URL
"""

import os

import uvicorn

import app.main as main
from tests.fakes import MODEL, FakeProvider

os.environ.setdefault("AI_PROVIDER", "gemini")
os.environ.setdefault("AI_MODEL", MODEL)

main.make_provider = lambda name, model, **kw: FakeProvider(model=model)  # type: ignore[attr-defined]

if __name__ == "__main__":
    # log_config=None keeps app.logs' JSON setup instead of uvicorn's own.
    uvicorn.run(main.app, host="127.0.0.1", port=int(os.environ.get("PORT", "8100")), log_config=None)
