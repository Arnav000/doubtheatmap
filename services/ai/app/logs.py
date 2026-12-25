"""Structured logs: one JSON object per line, standard library only.

Every line carries the request id Next.js sent (X-Request-Id) while that
request is being handled. Generation runs later on a worker thread, so the
API logs the job ids it queued under the request id, and the worker logs
job_id, hotspot_id and explanation_id on every line: either id finds the rest.
"""

import contextvars
import json
import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)

_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
# Attributes every LogRecord has; anything else came from `extra=`.
_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime", "taskName"}


def clean_request_id(value: str | None) -> str:
    """The caller's id if it is short and plain, else a new one (headers are untrusted)."""
    return value if value is not None and _REQUEST_ID.fullmatch(value) else str(uuid.uuid4())


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        rid = request_id.get()
        if rid is not None:
            out["request_id"] = rid
        out.update({k: v for k, v in vars(record).items() if k not in _STANDARD and not k.startswith("_")})
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def setup(level: int = logging.INFO) -> None:
    """JSON on stderr for the app and uvicorn. Uvicorn's access line is replaced
    by the request line in app.main, which has the request id."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
    # The HTTP clients (ours and the model SDKs') log every request's full URL at
    # INFO: a line per slide uploaded, and the PDF's unguessable address.
    for name in ("uvicorn.access", "httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
