"""What the eval CLIs share: the frozen eval set, result files, provenance.

Layout (relative to services/ai):
- eval/data/     gitignored: the exported set, slide images, the label sheet.
                 Slides can be copyrighted lecture material.
- eval/results/  committed: run, judge and report files (model outputs and
                 metadata, no images), and the labels once labelling is done.
"""

import argparse
import hashlib
import json
import re
import subprocess
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pymupdf

from app.bundle import BBox, SlideContext, image_filetype, padded, render_jpeg
from app.explain_schema import ExplanationOut

EVAL_DIR = Path(__file__).resolve().parent
DATA_DIR = EVAL_DIR / "data"
RESULTS_DIR = EVAL_DIR / "results"
RESULTS_PATH = "services/ai/eval/results"  # from the repository root

LABEL_CORRECT = ("yes", "partial", "no")
LABEL_YES_NO = ("yes", "no")
FAILURE_CATEGORIES = ("misread_diagram", "off_region", "generic", "wrong_math", "other")


def cli(doc: str | None) -> argparse.ArgumentParser:
    return argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def file_safe(model: str) -> str:
    """A model id as part of a file name (open-weights ids look like "org/model")."""
    return re.sub(r"[^\w.-]", "_", model)


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def git_info() -> dict[str, Any]:
    """The commit the eval ran from, and whether the working tree had changes."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=EVAL_DIR, capture_output=True, text=True, check=True
        ).stdout.strip()

    try:
        # The eval's own output files don't count as changes, or every run after
        # the first would look dirty. (eval/data is gitignored.)
        status = git("status", "--porcelain", "--", ":(top)", f":(top,exclude){RESULTS_PATH}")
        return {"git_sha": git("rev-parse", "HEAD"), "git_dirty": bool(status)}
    except (OSError, subprocess.CalledProcessError):
        return {"git_sha": "unknown", "git_dirty": None}


@dataclass(frozen=True)
class EvalItem:
    """One frozen hotspot. `image` is a file next to the set file, named by its sha256."""

    key: str
    source: str  # "organic" (students marked it) or "curated" (drawn by hand)
    image: str
    bbox: BBox
    slide: SlideContext

    def to_json(self) -> dict[str, Any]:
        return {"key": self.key, "source": self.source, "image": self.image} | {
            "bbox": asdict(self.bbox),
            "slide": asdict(self.slide),
        }

    @staticmethod
    def from_json(d: dict[str, Any]) -> "EvalItem":
        return EvalItem(d["key"], d["source"], d["image"], BBox(**d["bbox"]), SlideContext(**d["slide"]))


@dataclass(frozen=True)
class EvalSet:
    path: Path
    sha256: str
    items: list[EvalItem]

    def image(self, item: EvalItem) -> bytes:
        data = (self.path.parent / item.image).read_bytes()
        if not item.image.startswith(sha256_bytes(data)):
            raise ValueError(f"{item.image} changed since export")
        return data


def load_set(path: Path) -> EvalSet:
    items = [EvalItem.from_json(json.loads(line)) for line in path.read_text("utf-8").splitlines() if line]
    keys = [i.key for i in items]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{path} has duplicate item keys")
    return EvalSet(path, sha256_file(path), items)


class ResultLog:
    """An append-only JSONL file: a header line, then one line per finished item.

    Re-opening an existing file resumes it, so a crash doesn't pay twice for
    finished items. The identity fields of the header must match, so a resumed
    file never mixes settings.
    """

    def __init__(self, path: Path, header: dict[str, Any], identity: tuple[str, ...]) -> None:
        self.path = path
        self.records: list[dict[str, Any]] = []
        if path.exists():
            old, records = read_log(path)
            for field in identity:
                if old.get(field) != header.get(field):
                    raise SystemExit(
                        f"{path} was made with {field}={old.get(field)!r}, not {header.get(field)!r}. "
                        "Use another output file, or delete it to start again."
                    )
            self.header = old
            self.records = records
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.header = header
            path.write_text(json.dumps(header) + "\n", encoding="utf-8")

    def append(self, record: dict[str, Any]) -> None:
        self.records.append(record)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")


def read_log(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    lines = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]
    if not lines:
        raise ValueError(f"{path} is empty")
    return lines[0], lines[1:]


# ---- What a grader (human or judge) sees: the same for every condition ----


def outlined_slide_jpeg(image: bytes, bbox: BBox) -> bytes:
    """The whole slide with the marked region outlined in red."""
    with (
        pymupdf.open(stream=image, filetype=image_filetype(image)) as src,
        pymupdf.open("pdf", src.convert_to_pdf()) as doc,
    ):
        page = doc[0]
        r = page.rect
        box = pymupdf.Rect(
            r.x0 + bbox.x * r.width,
            r.y0 + bbox.y * r.height,
            r.x0 + (bbox.x + bbox.w) * r.width,
            r.y0 + (bbox.y + bbox.h) * r.height,
        )
        page.draw_rect(box, color=(0.9, 0.1, 0.1), width=max(2.0, r.width / 300))
        return _page_jpeg(page)


def _page_jpeg(page: Any, max_side: int = 1024) -> bytes:
    zoom = min(2.0, max_side / max(page.rect.width, page.rect.height))
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
    return bytes(pix.tobytes("jpeg", jpg_quality=85))


def region_jpeg(image: bytes, bbox: BBox) -> bytes:
    """The close-up the model saw first: the region plus its padding."""
    return render_jpeg(image, padded(bbox))


def format_output(parsed: dict[str, Any]) -> str:
    """An explanation and its quiz as plain text, for the judge and the label sheet."""
    out = ExplanationOut.model_validate(parsed)
    lines = [
        f"Region: {out.region_summary}",
        f"Likely confusion: {out.likely_confusion}",
        f"Explanation: {out.explanation}",
    ]
    for n, q in enumerate(out.quiz, 1):
        lines.append(f"Q{n}. {q.question}")
        for i, option in enumerate(q.options):
            mark = "  <- marked correct" if i == q.answer_index else ""
            lines.append(f"  {'ABCD'[i]}) {option}{mark}")
        lines.append(f"  Why: {q.rationale}")
    return "\n".join(lines)
