"""The eval CLIs end to end with fake models: export, run, label, judge, report."""

import base64
import csv
import json
import os
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from app.bundle import BBox, SlideContext
from app.providers import ProviderError
from eval import export, label, report
from eval.common import RESULTS_DIR, EvalItem, EvalSet, file_safe, git_info, load_set, read_log, sha256_bytes
from eval.judge import JUDGE_JSON_SCHEMA, judge, judge_bundle
from eval.run import run, run_file
from tests.fakes import FakeProvider, good_output, slide_png
from tests.test_generation import hot_lecture

GEMINI = "gemini-3.5-flash-lite"
CLAUDE = "claude-haiku-5-5"
NEVER_IN_SHEET = (
    GEMINI,
    CLAUDE,
    "gemini",
    "claude",
    "fake",
    "crop_only",
    "crop_full",
    "neighbours",
    "repair",
)


def make_set(tmp_path: Path, n: int = 4) -> EvalSet:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    image = slide_png()
    name = f"{sha256_bytes(image)}.png"
    (data_dir / name).write_bytes(image)
    items = [
        EvalItem(
            key=f"lec/1/item{i}",
            source="organic",
            image=name,
            bbox=BBox(0.1 * i, 0.1, 0.2, 0.2),
            slide=SlideContext("Probability", "Bayes", 1, 3, "P(A|B)", None, "Next", 4, 10),
        )
        for i in range(n)
    ]
    path = data_dir / "hotspots.jsonl"
    path.write_text("".join(json.dumps(i.to_json()) + "\n" for i in items), encoding="utf-8")
    return load_set(path)


def no_sleep(_: float) -> None:
    pass


def quiet(_: str) -> None:
    pass


def runs_for(tmp_path: Path, eval_set: EvalSet) -> list[Path]:
    out = tmp_path / "results"
    # Condition A: crop_only, every item fine.
    a = run(eval_set, "crop_only", FakeProvider(), out, sleep=no_sleep, log=quiet)
    # Condition B: crop_full; item 0 breaks the rules even after repair (a generation failure).
    b = run(eval_set, "crop_full", FakeProvider(script=["{}", "{}"]), out, sleep=no_sleep, log=quiet)
    # Condition C: another model, same mode as B.
    c = run(eval_set, "crop_full", FakeProvider(model=CLAUDE, name="claude"), out, sleep=no_sleep, log=quiet)
    return [a, b, c]


def test_run_records_every_item_and_resumes(tmp_path: Path) -> None:
    eval_set = make_set(tmp_path)
    out = tmp_path / "results"
    provider = FakeProvider(script=[ProviderError("rate limit", retryable=True)])
    path = run(eval_set, "crop_full", provider, out, limit=2, sleep=no_sleep, log=quiet)
    header, records = read_log(path)
    assert header["mode"] == "crop_full" and header["model"] == GEMINI and header["fallbacks"] is False
    assert header["set_sha256"] == eval_set.sha256 and header["prompt_version"] == "explain_v1"
    assert [r["key"] for r in records] == ["lec/1/item0", "lec/1/item1"]
    assert len(provider.calls) == 3  # one rate-limited call retried, then one per item

    again = FakeProvider()
    run(eval_set, "crop_full", again, out, sleep=no_sleep, log=quiet)
    assert len(again.calls) == 2  # only the two unfinished items
    assert len(read_log(path)[1]) == 4

    # The same file can't be resumed with other settings.
    other_prompt_header = dict(header, prompt_sha256="x")
    path.write_text(json.dumps(other_prompt_header) + "\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="prompt_sha256"):
        run(eval_set, "crop_full", FakeProvider(), out, sleep=no_sleep, log=quiet)


def test_run_stops_at_the_cost_cap_and_leaves_unbilled_errors_for_later(tmp_path: Path) -> None:
    eval_set = make_set(tmp_path)
    out = tmp_path / "results"
    path = run(
        eval_set, "crop_only", FakeProvider(), out, max_cost=Decimal("0.0001"), sleep=no_sleep, log=quiet
    )
    assert len(read_log(path)[1]) == 1  # one item, then over the cap

    refusing = FakeProvider(script=[ProviderError("bad request", retryable=False)])
    path = run(eval_set, "crop_full", refusing, out, sleep=no_sleep, log=quiet)
    assert [r["key"] for r in read_log(path)[1]] == ["lec/1/item1", "lec/1/item2", "lec/1/item3"]


def test_label_sheet_is_blinded_and_protects_existing_labels(tmp_path: Path) -> None:
    eval_set = make_set(tmp_path)
    runs = runs_for(tmp_path, eval_set)
    paths = label.build(eval_set, runs, tmp_path / "labels", seed=7)

    sheet = paths["label_sheet.html"].read_text("utf-8")
    sheet_csv = paths["labels.csv"].read_text("utf-8")
    for leak in NEVER_IN_SHEET:
        assert leak not in sheet.lower() and leak not in sheet_csv.lower(), leak

    key = json.loads(paths["labels_key.json"].read_text("utf-8"))
    assert len(key["items"]) == 11  # 12 outputs, one failed generation left out
    assert key["auto"] == [{"run": runs[1].name, "key": "lec/1/item0", "reason": "generation_failed"}]
    rows = list(csv.DictReader(paths["labels.csv"].open(encoding="utf-8")))
    assert {r["item_id"] for r in rows} == set(key["items"])
    assert all(f'data-id="{r["item_id"]}"' in sheet for r in rows)
    # The same seed gives the same sheet.
    again = label.build(eval_set, runs, tmp_path / "again", seed=7)
    assert json.loads(again["labels_key.json"].read_text("utf-8"))["items"] == key["items"]

    with pytest.raises(SystemExit, match="hours of work"):
        label.build(eval_set, runs, tmp_path / "labels", seed=8)


def test_judge_sees_the_labellers_context_and_resumes(tmp_path: Path) -> None:
    eval_set = make_set(tmp_path)
    runs = runs_for(tmp_path, eval_set)
    bundle = judge_bundle(eval_set, eval_set.items[0], good_output())
    assert bundle.schema == JUDGE_JSON_SCHEMA and len(bundle.images) == 2
    for leak in NEVER_IN_SHEET:
        assert leak not in bundle.user_text.lower()

    verdict = json.dumps(
        {
            "correct": "yes",
            "grounded": "yes",
            "quiz_valid": "yes",
            "failure_category": "none",
            "reason": "Fine.",
        }
    )
    bad = json.dumps({"correct": "yes", "grounded": "yes", "quiz_valid": "no", "failure_category": "generic"})
    provider = FakeProvider(model="claude-opus-5-5", name="claude", script=[bad, *[verdict] * 4])
    notes: list[str] = []
    path = judge(eval_set, runs[:1], provider, tmp_path / "results", sleep=no_sleep, log=notes.append)
    _, records = read_log(path)
    assert len(records) == 4 and all(r["verdict"] for r in records)
    assert provider.calls[1][2] is not None  # the invalid first verdict got a repair attempt

    more = FakeProvider(model="claude-opus-5-5", name="claude", script=[verdict] * 20)
    judge(eval_set, runs, more, tmp_path / "results", sleep=no_sleep, log=notes.append)
    assert len(more.calls) == 7  # 11 ok outputs, 4 already judged
    assert any("own model family" in n for n in notes)


def write_labels(paths: dict[str, Path], runs: list[Path], verdict_for: Any) -> None:
    key = json.loads(paths["labels_key.json"].read_text("utf-8"))["items"]
    with paths["labels.csv"].open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(label.COLUMNS)
        for item_id, ref in key.items():
            w.writerow([item_id, *verdict_for(ref["run"], ref["key"]), ""])


def test_report_from_human_labels(tmp_path: Path) -> None:
    eval_set = make_set(tmp_path)
    runs = runs_for(tmp_path, eval_set)
    paths = label.build(eval_set, runs, tmp_path / "labels", seed=1)
    a, b, c = (p.name for p in runs)

    def human(run_name: str, key: str) -> tuple[str, str, str, str]:
        if run_name == a:
            return ("yes", "yes", "yes", "")
        if run_name == b:
            return ("partial", "yes", "no", "wrong_math")
        return ("yes", "yes", "yes", "") if key != "lec/1/item3" else ("no", "no", "yes", "off_region")

    write_labels(paths, runs, human)
    verdict = json.dumps(
        {"correct": "yes", "grounded": "yes", "quiz_valid": "yes", "failure_category": "none", "reason": "ok"}
    )
    judge_path = judge(
        eval_set,
        runs,
        FakeProvider(model="claude-opus-5-5", name="claude", script=[verdict] * 20),
        tmp_path / "results",
        sleep=no_sleep,
        log=quiet,
    )

    result = report.build_report(runs, paths["labels.csv"], paths["labels_key.json"], [judge_path])
    rows = {r["condition"]: r for r in result["conditions"]}
    row_a = rows[f"crop_only · {GEMINI}"]
    row_b = rows[f"crop_full · {GEMINI}"]
    row_c = rows[f"crop_full · {CLAUDE}"]
    assert row_a["correct"]["k"] == 4 and row_a["n"] == 4
    assert row_b["correct"]["k"] == 0 and row_b["correct_or_partial"] == 3 and row_b["generation_failed"] == 1
    assert row_b["failure_categories"] == {"generation_failed": 1, "wrong_math": 3}
    assert row_c["correct"]["k"] == 3 and row_c["failure_categories"] == {"off_region": 1}

    tests = {(t["a"], t["b"]): t for t in result["comparisons"]}
    modes = tests[(row_a["condition"], row_b["condition"])]
    assert (modes["n"], modes["only_a"], modes["only_b"]) == (4, 4, 0)
    assert modes["p"] == pytest.approx(2 / 16) and modes["p_holm"] == pytest.approx(2 / 16)
    models = tests[(row_c["condition"], row_b["condition"])]
    assert models["family"] == "models (crop_full)" and (models["only_a"], models["only_b"]) == (3, 0)
    assert len(result["comparisons"]) == 2

    agree = result["agreement"][0]
    assert agree["n"] == 11  # judged items with a human label
    assert agree["correct"]["agreement"] == pytest.approx(7 / 11)
    assert agree["failure_category"]["n"] == 0  # the judge never said "not correct"

    md = report.render_markdown(result)
    assert "4/4 (100%) [51–100%]" in md and "one item is about 25.0 points" in md
    assert "human labels (blinded)" in md


def test_report_refuses_runs_from_different_sets(tmp_path: Path) -> None:
    first = runs_for(tmp_path / "x", make_set(_mkdir(tmp_path / "x")))
    second = runs_for(tmp_path / "y", make_set(_mkdir(tmp_path / "y"), n=3))
    with pytest.raises(SystemExit, match="different eval sets"):
        report.build_report([first[0], second[0]], judge_paths=[])


def _mkdir(p: Path) -> Path:
    p.mkdir()
    return p


def test_export_freezes_organic_and_curated_hotspots(clean_db: Engine, tmp_path: Path) -> None:
    teacher, lecture = hot_lecture(clean_db)
    url = "data:image/png;base64," + base64.b64encode(slide_png()).decode("ascii")
    with clean_db.begin() as conn:
        conn.execute(
            text('UPDATE "Slide" SET "imageUrl" = :u WHERE "lectureId" = :l'), {"u": url, "l": lecture}
        )
        participants = [str(p) for p in conn.execute(text('SELECT id FROM "Participant"')).scalars()]
    curated = tmp_path / "curated.csv"
    curated.write_text(f"lecture_id,slide_number,x,y,w,h\n{lecture},3,0.1,0.2,0.3,0.2\n", encoding="utf-8")
    out = tmp_path / "data" / "hotspots.jsonl"
    database_url = os.environ["TEST_DATABASE_URL"]

    export.main(
        ["--lectures", lecture, "--curated", str(curated), "--out", str(out), "--database-url", database_url]
    )
    eval_set = load_set(out)
    organic, hand = eval_set.items
    assert organic.source == "organic" and organic.slide.slide_number == 2
    assert (organic.slide.unique_students, organic.slide.active_students) == (4, 10)
    assert organic.slide.previous_text == "Before" and organic.slide.next_text == "After"
    assert hand.source == "curated" and hand.bbox == BBox(0.1, 0.2, 0.3, 0.2)
    assert hand.slide.unique_students is None
    assert eval_set.image(organic) == slide_png()
    raw = out.read_text("utf-8")
    assert not any(p in raw for p in participants) and teacher not in raw

    with pytest.raises(SystemExit, match="frozen"):
        export.main(["--lectures", lecture, "--out", str(out), "--database-url", database_url])
    with clean_db.begin() as conn:
        conn.execute(text('UPDATE "Lecture" SET "currentSlide" = 1 WHERE id = :l'), {"l": lecture})
    with pytest.raises(SystemExit, match="live"):
        export.main(
            ["--lectures", lecture, "--out", str(tmp_path / "b.jsonl"), "--database-url", database_url]
        )


def test_file_names_survive_namespaced_model_ids(tmp_path: Path) -> None:
    eval_set = make_set(tmp_path)
    path = run_file(eval_set, "crop_only", "meta-llama/Llama-5-70B:free", tmp_path)
    assert path.parent == tmp_path and path.name.endswith("_crop_only_meta-llama_Llama-5-70B_free.jsonl")
    assert file_safe(GEMINI) == GEMINI


def test_eval_output_files_dont_mark_the_tree_dirty() -> None:
    before = git_info()["git_dirty"]
    stray = RESULTS_DIR / "stray-test-file.jsonl"
    RESULTS_DIR.mkdir(exist_ok=True)
    try:
        stray.write_text("{}\n", encoding="utf-8")
        assert git_info()["git_dirty"] == before
    finally:
        stray.unlink()


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to parse the sheet's script")
def test_label_sheet_script_parses(tmp_path: Path) -> None:
    eval_set = make_set(tmp_path)
    paths = label.build(eval_set, runs_for(tmp_path, eval_set), tmp_path / "labels", seed=2)
    sheet = paths["label_sheet.html"].read_text("utf-8")
    script = tmp_path / "sheet.js"
    script.write_text(sheet.split("<script>")[1].split("</script>")[0], encoding="utf-8")
    result = subprocess.run(["node", "--check", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
