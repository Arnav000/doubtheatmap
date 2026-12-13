"""Freeze the eval set: hotspots from real lectures, plus optional curated ones.

    python -m eval.export --lectures <id> [<id> ...] [--curated curated.csv] --out eval/data/hotspots.jsonl

- Organic items: hotspot detection on each lecture's marks (all joined students
  as the denominator; a lecture that is live now is refused, since its
  denominator would move).
- Curated items (--curated): a CSV with columns lecture_id, slide_number, x, y, w, h
  (normalised 0..1), for boxes drawn by hand. They carry no student counts.
- Every slide image is downloaded once into the set's folder, named by its
  sha256, so every condition sees the same bytes and runs don't depend on
  Cloudinary. No participant data is exported: only counts.
"""

import csv
import json
import os
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from app.bundle import BBox, SlideContext, fetch_image, image_filetype
from app.db import make_engine
from app.lecture_hotspots import load_hotspots
from eval.common import EvalItem, cli, sha256_bytes

SLIDES_SQL = text(
    """SELECT l.name, l.topic, l."pageCount", l."teacherId", l."currentSlide",
              s."slideNumber", s."imageUrl", s.text
       FROM "Lecture" l JOIN "Slide" s ON s."lectureId" = l.id
       WHERE l.id = :id ORDER BY s."slideNumber\""""
)


class Lecture:
    def __init__(self, conn: Connection, lecture_id: str) -> None:
        rows = conn.execute(SLIDES_SQL, {"id": lecture_id}).all()
        if not rows:
            raise SystemExit(f"Lecture {lecture_id} not found, or it has no slides.")
        self.id = lecture_id
        self.name, self.topic, self.page_count, self.teacher_id, self.current_slide = rows[0][:5]
        self.slides: dict[int, tuple[str, str | None]] = {r[5]: (r[6], r[7]) for r in rows}

    def context(self, n: int, unique: int | None, active: int | None) -> SlideContext:
        if n not in self.slides:
            raise SystemExit(f"Lecture {self.id} has no slide {n}.")
        prev, nxt = self.slides.get(n - 1), self.slides.get(n + 1)
        return SlideContext(
            lecture_name=self.name,
            lecture_topic=self.topic,
            slide_number=n,
            slide_count=self.page_count,
            slide_text=self.slides[n][1],
            previous_text=prev[1] if prev else None,
            next_text=nxt[1] if nxt else None,
            unique_students=unique,
            active_students=active,
        )


def save_image(url: str, out_dir: Path, cache: dict[str, str]) -> str:
    if url not in cache:
        data = fetch_image(url)
        name = f"{sha256_bytes(data)}.{image_filetype(data)}"
        (out_dir / name).write_bytes(data)
        cache[url] = name
    return cache[url]


def organic_items(
    conn: Connection, lecture: Lecture, grid: int, out_dir: Path, cache: dict[str, str]
) -> list[EvalItem]:
    if lecture.current_slide is not None:
        raise SystemExit(f"Lecture {lecture.id} is live. End it before exporting, so the counts are final.")
    found = load_hotspots(conn, lecture.id, lecture.teacher_id, grid)
    items = []
    for n, hotspots in found.by_slide.items():
        for h in hotspots:
            items.append(
                EvalItem(
                    key=f"{lecture.id}/{n}/{h.key}",
                    source="organic",
                    image=save_image(lecture.slides[n][0], out_dir, cache),
                    bbox=BBox(*h.bbox),
                    slide=lecture.context(n, h.unique_students, found.active_students),
                )
            )
    return items


def curated_items(
    conn: Connection, path: Path, lectures: dict[str, Lecture], out_dir: Path, cache: dict[str, str]
) -> list[EvalItem]:
    items = []
    with path.open(newline="", encoding="utf-8") as f:
        for row_number, row in enumerate(csv.DictReader(f), start=2):
            lecture_id = row["lecture_id"].strip()
            if lecture_id not in lectures:
                lectures[lecture_id] = Lecture(conn, lecture_id)
            lecture = lectures[lecture_id]
            n = int(row["slide_number"])
            box = BBox(*(float(row[k]) for k in ("x", "y", "w", "h")))
            if not (
                box.x >= 0
                and box.y >= 0
                and box.w > 0
                and box.h > 0
                and box.x + box.w <= 1
                and box.y + box.h <= 1
            ):
                raise SystemExit(f"{path}:{row_number}: the box must lie inside the slide (0..1)")
            items.append(
                EvalItem(
                    key=f"curated/{lecture_id}/{n}/{box.x:.4f},{box.y:.4f},{box.w:.4f},{box.h:.4f}",
                    source="curated",
                    image=save_image(lecture.slides[n][0], out_dir, cache),
                    bbox=box,
                    slide=lecture.context(n, None, None),
                )
            )
    return items


def main(argv: list[str] | None = None) -> None:
    parser = cli(__doc__)
    parser.add_argument("--lectures", nargs="*", default=[], help="lecture ids to take organic hotspots from")
    parser.add_argument("--curated", type=Path, help="CSV of hand-drawn boxes")
    parser.add_argument("--grid", type=int, default=12, choices=(8, 12, 16))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    args = parser.parse_args(argv)
    if not args.database_url:
        raise SystemExit("Set DATABASE_URL or pass --database-url.")
    if args.out.exists():
        raise SystemExit(
            f"{args.out} exists. The eval set is frozen once made: delete it first to re-export."
        )
    args.out.parent.mkdir(parents=True, exist_ok=True)

    engine = make_engine(args.database_url)
    cache: dict[str, str] = {}
    lectures: dict[str, Lecture] = {}
    items: list[EvalItem] = []
    with engine.connect() as conn:
        for lecture_id in args.lectures:
            lectures[lecture_id] = Lecture(conn, lecture_id)
            items += organic_items(conn, lectures[lecture_id], args.grid, args.out.parent, cache)
        if args.curated:
            items += curated_items(conn, args.curated, lectures, args.out.parent, cache)
    keys = [i.key for i in items]
    if len(set(keys)) != len(keys):
        raise SystemExit("Two items have the same key (a curated box listed twice?).")
    if not items:
        raise SystemExit("No hotspots found.")

    lines: list[dict[str, Any]] = [i.to_json() for i in items]
    args.out.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    organic = sum(i.source == "organic" for i in items)
    print(f"Wrote {len(items)} items ({organic} organic, {len(items) - organic} curated) to {args.out}")


if __name__ == "__main__":
    main()
