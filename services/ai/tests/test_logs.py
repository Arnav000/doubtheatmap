"""Structured logs and the request id Next.js passes in."""

import json
import logging
from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from app.logs import JsonFormatter, clean_request_id, request_id, setup
from app.main import app


class Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(JsonFormatter())
        self.lines: list[dict[str, object]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(json.loads(self.format(record)))


@pytest.fixture
def lines() -> Iterator[Lines]:
    handler = Lines()
    logger = logging.getLogger("app")
    logger.addHandler(handler)
    yield handler
    logger.removeHandler(handler)


def test_json_line_has_extras_and_request_id(lines: Lines) -> None:
    token = request_id.set("req-1")
    try:
        logging.getLogger("app.test").info("generated", extra={"job_id": "j1", "explanation_id": "e1"})
    finally:
        request_id.reset(token)
    [line] = lines.lines
    assert line["msg"] == "generated" and line["level"] == "info"
    assert (line["request_id"], line["job_id"], line["explanation_id"]) == ("req-1", "j1", "e1")


def test_exceptions_are_one_line(lines: Lines) -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        logging.getLogger("app.test").exception("failed")
    [line] = lines.lines
    assert "ValueError: boom" in str(line["exc"]) and "request_id" not in line


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("3f1c2e9a-1b2c-4d5e-8f90-123456789abc", True),
        ("", False),
        ("a b", False),
        ("x" * 65, False),
        (None, False),
    ],
)
def test_clean_request_id(given: str | None, kept: bool) -> None:
    out = clean_request_id(given)
    assert (out == given) is kept and 0 < len(out) <= 64


def test_http_clients_do_not_log_urls(capsys: pytest.CaptureFixture[str]) -> None:
    root = logging.getLogger()
    before = root.handlers, root.level
    setup()
    try:
        transport = httpx.MockTransport(lambda request: httpx.Response(200))
        with httpx.Client(transport=transport) as client:
            client.get("https://blob.test/uploads/secret.pdf")
        logging.getLogger("app.test").info("still logged")
    finally:
        root.handlers, root.level = before
    err = capsys.readouterr().err
    assert "still logged" in err and "secret.pdf" not in err


def test_middleware_echoes_and_logs_the_request_id(lines: Lines) -> None:
    client = TestClient(app)  # no lifespan: only the middleware runs
    res = client.get("/nope", headers={"X-Request-Id": "abc-123"})
    assert res.status_code == 404 and res.headers["X-Request-Id"] == "abc-123"
    [line] = [x for x in lines.lines if x["msg"] == "request"]
    assert (line["request_id"], line["path"], line["status"]) == ("abc-123", "/nope", 404)

    made = client.get("/nope", headers={"X-Request-Id": "<script>"}).headers["X-Request-Id"]
    assert made != "<script>" and len(made) == 36
