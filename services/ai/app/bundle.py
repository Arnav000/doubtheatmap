"""The context bundle for one hotspot snapshot: what the model is shown.

Images are processed with PyMuPDF (already a dependency, for text extraction),
so no imaging library is added. Every image is re-encoded as JPEG, which both
providers accept, whatever the slide was stored as (JPEG from Cloudinary, or
PNG/SVG in local seeds).
"""

import base64
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pymupdf

from app.prompts import Prompt, as_data, defuse

CROP_PADDING = 0.10  # of the bbox's width/height, on each side
MAX_IMAGE_SIDE = 1024  # pixels; image tokens grow with resolution
JPEG_QUALITY = 85
CONTEXT_MODES = ("crop_only", "crop_full", "crop_full_neighbours")

ImageFetcher = Callable[[str], bytes]


def fetch_image(url: str) -> bytes:
    """Downloads a slide image. `data:` URLs (used by local seeds) are decoded."""
    if url.startswith("data:"):
        header, _, payload = url.partition(",")
        return (
            base64.b64decode(payload)
            if header.endswith(";base64")
            else urllib.parse.unquote_to_bytes(payload)
        )
    response = httpx.get(url, timeout=30, follow_redirects=True)
    response.raise_for_status()
    return response.content


@dataclass(frozen=True)
class BBox:
    x: float
    y: float
    w: float
    h: float


def padded(b: BBox, padding: float = CROP_PADDING) -> BBox:
    """The bbox grown by `padding` of its size on every side, clamped to the slide."""
    x0, y0 = max(0.0, b.x - b.w * padding), max(0.0, b.y - b.h * padding)
    x1, y1 = min(1.0, b.x + b.w * (1 + padding)), min(1.0, b.y + b.h * (1 + padding))
    return BBox(x0, y0, x1 - x0, y1 - y0)


def image_filetype(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "png"
    if data.startswith(b"\xff\xd8"):
        return "jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    if b"<svg" in data[:1024]:
        return "svg"
    raise ValueError("unsupported slide image format")


def render_jpeg(image: bytes, region: BBox | None = None, max_side: int = MAX_IMAGE_SIDE) -> bytes:
    """Crops `region` (normalised; None = whole image) and scales it so its
    longer side is at most `max_side` pixels. Never upscales a raster image."""
    with pymupdf.open(stream=image, filetype=image_filetype(image)) as doc:
        page = doc[0]
        rect = page.rect
        r = region or BBox(0, 0, 1, 1)
        clip = pymupdf.Rect(
            rect.x0 + r.x * rect.width,
            rect.y0 + r.y * rect.height,
            rect.x0 + (r.x + r.w) * rect.width,
            rect.y0 + (r.y + r.h) * rect.height,
        )
        # Page units aren't pixels (an image without a DPI is read as 96 dpi),
        # so find how many source pixels one page unit holds. SVG has no pixels:
        # treat one unit as one pixel.
        px_per_unit = 1.0
        if image_filetype(image) != "svg":
            px_per_unit = pymupdf.Pixmap(image).width / rect.width
        longest = max(clip.width, clip.height) * px_per_unit
        zoom = px_per_unit * min(1.0, max_side / longest)
        pix = page.get_pixmap(clip=clip, matrix=pymupdf.Matrix(zoom, zoom))
        return bytes(pix.tobytes("jpeg", jpg_quality=JPEG_QUALITY))


@dataclass(frozen=True)
class SlideContext:
    """Everything the bundle needs, loaded from the database by the caller."""

    lecture_name: str
    lecture_topic: str
    slide_number: int
    slide_count: int
    slide_text: str | None
    previous_text: str | None
    next_text: str | None
    # None for curated eval hotspots, which no students marked.
    unique_students: int | None
    active_students: int | None


@dataclass(frozen=True)
class Bundle:
    system: str
    # (label, JPEG bytes) in the order they're shown; the user text follows them.
    images: list[tuple[str, bytes]]
    user_text: str
    # The JSON schema for structured output; None means the explanation schema.
    schema: dict[str, Any] | None = None


def _text_or_note(text: str | None) -> str:
    if text is None:
        return "(the slide's text hasn't been read yet)"
    return text or "(no text on this slide)"


def build_bundle(prompt: Prompt, mode: str, image: bytes, bbox: BBox, ctx: SlideContext) -> Bundle:
    """The three context modes (Phase 5 compares them):

    - crop_only: the marked region only, plus the lecture's name and topic.
    - crop_full: also the whole slide and its text.
    - crop_full_neighbours: also the text of the previous and next slides.
    """
    if mode not in CONTEXT_MODES:
        raise ValueError(f"unknown context mode {mode!r}")
    region = padded(bbox)
    whole_slide = region == BBox(0.0, 0.0, 1.0, 1.0)
    images = [("marked region", render_jpeg(image, region))]
    if mode != "crop_only" and not whole_slide:
        images.append(("whole slide", render_jpeg(image)))

    if whole_slide:
        images_note = "The image is the whole slide: students marked all of it."
    elif mode == "crop_only":
        images_note = "The image is the region students marked."
    else:
        images_note = "The first image is the region students marked; the second is the whole slide."

    slide_text = "" if mode == "crop_only" else as_data("slide_text", _text_or_note(ctx.slide_text)) + "\n"
    neighbours = ""
    if mode == "crop_full_neighbours":
        prev = (
            as_data("previous_slide_text", _text_or_note(ctx.previous_text)) if ctx.slide_number > 1 else ""
        )
        nxt = (
            as_data("next_slide_text", _text_or_note(ctx.next_text))
            if ctx.slide_number < ctx.slide_count
            else ""
        )
        neighbours = "".join(part + "\n" for part in (prev, nxt) if part)

    user_text = prompt.render_user(
        {
            "lecture_name": defuse("lecture", ctx.lecture_name),
            "lecture_topic": defuse("lecture", ctx.lecture_topic),
            "slide_number": str(ctx.slide_number),
            "slide_count": str(ctx.slide_count),
            "marked_by": (
                f"{ctx.unique_students} of {ctx.active_students} students marked this region as confusing."
                if ctx.unique_students is not None and ctx.active_students is not None
                else "Students marked this region as confusing."
            ),
            "images_note": images_note,
            "slide_text_section": slide_text,
            "neighbours_section": neighbours,
        }
    )
    return Bundle(system=prompt.system, images=images, user_text=user_text)
