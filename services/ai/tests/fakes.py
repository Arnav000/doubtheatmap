"""Test doubles for the generation pipeline. No test calls a real model API."""

import itertools
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pymupdf

from app.blob import BlobStore
from app.bundle import Bundle
from app.generation import GenerationConfig
from app.providers import ProviderError, RawResult, Repair

MODEL = "gemini-3.5-flash-lite"


class FakeBlobStore(BlobStore):
    """Keeps uploads in memory. `fail_after` uploads, the next one raises."""

    def __init__(self, fail_after: int | None = None) -> None:
        super().__init__(token="vercel_blob_rw_fakestore_x")
        object.__setattr__(self, "files", {})
        object.__setattr__(self, "fail_after", fail_after)
        object.__setattr__(self, "attempts", itertools.count())

    files: dict[str, tuple[bytes, str]]
    fail_after: int | None
    attempts: Iterator[int]  # counts across threads: uploads run several at once

    def put(self, pathname: str, data: bytes, content_type: str) -> str:
        attempt = next(self.attempts)
        if self.fail_after is not None and attempt >= self.fail_after:
            raise RuntimeError("blob store unavailable")
        url = f"https://fakestore.public.blob.vercel-storage.com/{pathname}"
        self.files[url] = (data, content_type)
        return url

    def delete(self, urls: list[str]) -> None:
        for stored in list(self.files):
            if any(stored == url or stored.endswith(f".com/{url}") for url in urls):
                del self.files[stored]


class FakeDownloads(dict[str, bytes]):
    """url -> bytes; called like app.blob.download."""

    def __call__(self, url: str) -> bytes:
        return self[url]


def slide_png(width: int = 1600, height: int = 900) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pix.clear_with(230)
    return bytes(pix.tobytes("png"))


def good_output(**overrides: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "region_summary": "The formula for conditional probability.",
        "likely_confusion": "Students mix up P(A|B) and P(B|A).",
        "explanation": "P(A|B) asks: among the cases where B happened, how often did A happen?",
        "quiz": [
            {
                "question": "Which is P(rain | clouds)?",
                "options": [
                    "Chance of rain on cloudy days",
                    "Chance of clouds on rainy days",
                    "Both",
                    "Neither",
                ],
                "answer_index": 0,
                "rationale": "The condition comes after the bar.",
            },
            {
                "question": "What does the denominator P(B) do?",
                "options": ["Restricts to cases where B happened", "Adds B", "Nothing", "Doubles A"],
                "answer_index": 0,
                "rationale": "Dividing by P(B) keeps only B's cases.",
            },
        ],
        "confidence": "high",
        "needs_teacher_attention": False,
    }
    out.update(overrides)
    return out


Step = str | ProviderError | Callable[[], RawResult]


@dataclass
class FakeProvider:
    """Returns scripted replies in order: a string is the model's text, a
    ProviderError is raised."""

    script: list[Step] = field(default_factory=list)
    model: str = MODEL
    name: str = "fake"
    tokens_in: int = 1000
    tokens_out: int = 200
    calls: list[tuple[Bundle, str, Repair | None]] = field(default_factory=list)

    def generate(self, bundle: Bundle, prompt_version: str, repair: Repair | None = None) -> RawResult:
        self.calls.append((bundle, prompt_version, repair))
        step = self.script.pop(0) if self.script else json.dumps(good_output())
        if isinstance(step, ProviderError):
            raise step
        if callable(step):
            return step()
        return RawResult(step, self.tokens_in, self.tokens_out, 1234, self.model)


def config(
    provider: FakeProvider | None = None, cap: str = "2.00", max_attempts: int = 3
) -> GenerationConfig:
    image = slide_png()
    return GenerationConfig(
        provider=provider or FakeProvider(),
        prompt_version="explain_v1",
        cost_cap_usd=Decimal(cap),
        max_attempts=max_attempts,
        stale_lock_seconds=900,
        fetch_image=lambda url: image,
    )
