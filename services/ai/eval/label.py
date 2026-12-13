"""Make the blinded labelling sheet.

    python -m eval.label --set eval/data/hotspots.jsonl --runs eval/results/run_*.jsonl

Writes, into eval/data/ (gitignored, it shows the slides):
- label_sheet.html: every generated explanation from every run, shuffled, under
  a random item id. Open it in a browser, label each item, and press
  "Download labels.csv". Labels are kept in the browser as you go.
- labels.csv: the same columns, empty, if you'd rather fill them in by hand.
- labels_key.json: which run and hotspot each item id is. Don't open it until
  labelling is done.

Blinding: the sheet never names the mode, model or provider, and shows every
item of a hotspot with the same context (the outlined slide, the close-up and
the slide text), whatever the model was given. Runs that failed to produce an
explanation are labelled automatically (all "no") and left out of the sheet:
their error text would name the provider.
"""

import base64
import csv
import html
import json
import random
import secrets
from pathlib import Path
from typing import Any

from eval.common import (
    DATA_DIR,
    FAILURE_CATEGORIES,
    LABEL_CORRECT,
    LABEL_YES_NO,
    EvalSet,
    cli,
    format_output,
    load_set,
    now_iso,
    outlined_slide_jpeg,
    read_log,
    region_jpeg,
)

COLUMNS = ("item_id", "correct", "grounded", "quiz_valid", "failure_category", "notes")

# The same rubric as prompts/judge_v1.md.
RUBRIC = {
    "correct": "yes: everything it says about the region is accurate, and it explains what the region shows. "
    "partial: mostly right, with an error or gap that would matter to a student. "
    "no: a substantive error, or it explains something other than the region.",
    "grounded": "yes: it explains the content inside the outlined region (its symbols, terms, numbers "
    "or diagram), not just the slide's topic or another part of the slide.",
    "quiz_valid": "yes: both questions can be answered from the slide and the explanation, each has "
    "exactly one correct option, and the marked answer is that option.",
    "failure_category": "Only when correct isn't yes: the main reason. misread_diagram, off_region, "
    "generic (true but could be about any slide on the topic), wrong_math (formula, step or number), other.",
}


def load_runs(
    eval_set: EvalSet, run_paths: list[Path]
) -> list[tuple[str, dict[str, Any], list[dict[str, Any]]]]:
    runs = []
    for path in run_paths:
        header, records = read_log(path)
        if header.get("kind") != "run":
            raise SystemExit(f"{path} isn't a run file")
        if header["set_sha256"] != eval_set.sha256:
            raise SystemExit(f"{path} was run on a different eval set")
        runs.append((path.name, header, records))
    names = [name for name, _, _ in runs]
    if len(set(names)) != len(names):
        raise SystemExit("The same run is listed twice.")
    return runs


def _data_uri(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")


def build(
    eval_set: EvalSet,
    run_paths: list[Path],
    out_dir: Path = DATA_DIR,
    seed: int | None = None,
    force: bool = False,
) -> dict[str, Path]:
    paths = {name: out_dir / name for name in ("label_sheet.html", "labels.csv", "labels_key.json")}
    if not force and (paths["labels.csv"].exists() or paths["labels_key.json"].exists()):
        raise SystemExit(
            f"{out_dir} already has labels. They may be hours of work: move them away or pass --force."
        )
    runs = load_runs(eval_set, run_paths)
    seed = secrets.randbits(64) if seed is None else seed
    rng = random.Random(seed)  # the seed goes in the key file, so the sheet can be rebuilt

    items_by_key = {i.key: i for i in eval_set.items}
    to_label: list[tuple[str, dict[str, Any]]] = []
    auto: list[dict[str, Any]] = []
    for run_name, _, records in runs:
        for r in records:
            if r["key"] not in items_by_key:
                raise SystemExit(f"{run_name} has an item that isn't in the set: {r['key']}")
            if r["status"] == "ok":
                to_label.append((run_name, r))
            else:
                auto.append({"run": run_name, "key": r["key"], "reason": "generation_failed"})
    rng.shuffle(to_label)

    ids: set[str] = set()
    key_map: dict[str, dict[str, str]] = {}
    hotspot_ids: dict[str, str] = {}
    cards = []
    for run_name, r in to_label:
        item_id = f"{rng.getrandbits(24):06x}"
        while item_id in ids:
            item_id = f"{rng.getrandbits(24):06x}"
        ids.add(item_id)
        key_map[item_id] = {"run": run_name, "key": r["key"]}
        hotspot_ids.setdefault(r["key"], f"h{len(hotspot_ids) + 1}")
        cards.append((item_id, hotspot_ids[r["key"]], format_output(r["parsed"])))

    images = {}
    for key, hid in hotspot_ids.items():
        item = items_by_key[key]
        data = eval_set.image(item)
        s = item.slide
        images[hid] = {
            "slide": _data_uri(outlined_slide_jpeg(data, item.bbox)),
            "crop": _data_uri(region_jpeg(data, item.bbox)),
            "heading": f"{s.lecture_topic}. Slide {s.slide_number} of {s.slide_count}",
            "text": s.slide_text or "(no text on this slide)",
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    paths["label_sheet.html"].write_text(render_sheet(cards, images, eval_set.sha256[:8]), encoding="utf-8")
    with paths["labels.csv"].open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        for item_id, _, _ in cards:
            writer.writerow([item_id, "", "", "", "", ""])
    paths["labels_key.json"].write_text(
        json.dumps(
            {
                "set_sha256": eval_set.sha256,
                "made_at": now_iso(),
                "seed": seed,
                "items": key_map,
                "auto": auto,
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    return paths


def render_sheet(cards: list[tuple[str, str, str]], images: dict[str, dict[str, str]], sheet_id: str) -> str:
    def radios(item_id: str, field: str, values: tuple[str, ...]) -> str:
        return "".join(
            f'<label><input type="radio" name="{item_id}:{field}" value="{v}"> {v}</label>' for v in values
        )

    body = []
    for n, (item_id, hid, text) in enumerate(cards, 1):
        body.append(
            f"""<section class="card" data-id="{item_id}" data-h="{hid}">
<h2>{n}/{len(cards)} · item {item_id}</h2>
<div class="ctx"><div><img class="slide" alt="slide, region outlined"><img class="crop" alt="close-up"></div>
<details><summary>Slide text</summary><pre class="text"></pre></details></div>
<pre class="out">{html.escape(text)}</pre>
<div class="f">correct {radios(item_id, "correct", LABEL_CORRECT)}</div>
<div class="f">grounded {radios(item_id, "grounded", LABEL_YES_NO)}</div>
<div class="f">quiz_valid {radios(item_id, "quiz_valid", LABEL_YES_NO)}</div>
<div class="f">failure_category {radios(item_id, "failure_category", FAILURE_CATEGORIES)}</div>
<div class="f">notes <input type="text" name="{item_id}:notes" size="60"></div>
</section>"""
        )
    rubric = "".join(f"<dt>{k}</dt><dd>{html.escape(v)}</dd>" for k, v in RUBRIC.items())
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Eval labels</title>
<style>
body{{font:15px/1.45 system-ui,sans-serif;max-width:980px;margin:0 auto;padding:16px;color:#222}}
.card{{border:1px solid #ccc;border-radius:8px;padding:12px;margin:16px 0}}
.card.done{{border-color:#3a7}} h2{{font-size:14px;margin:0 0 8px;color:#555}}
.ctx img.slide{{max-width:62%;vertical-align:top}}
.ctx img.crop{{max-width:36%;max-height:260px;margin-left:1%}}
pre{{white-space:pre-wrap;background:#f6f6f4;padding:8px;border-radius:6px}}
.f{{margin:4px 0}} .f label{{margin-left:10px}}
#bar{{position:sticky;top:0;background:#fff;padding:8px 0;border-bottom:1px solid #ddd}}
dt{{font-weight:600}} dd{{margin:0 0 6px 16px}}
</style></head><body>
<div id="bar"><b>Labelled <span id="count">0</span>/{len(cards)}</b>
<button id="dl">Download labels.csv</button>
<label>Load labels.csv <input type="file" id="load" accept=".csv"></label>
<small>Saved in this browser as you go. Download at the end of every session.</small></div>
<details open><summary>Rubric</summary><dl>{rubric}</dl>
<p>Grade against the slide, not against what you'd have written.
Leave failure_category empty when correct is yes.</p></details>
{"".join(body)}
<script>
const IMAGES = {json.dumps(images)};
const STORE = "eval-labels-{sheet_id}";
const COLUMNS = {json.dumps(list(COLUMNS))};
const saved = JSON.parse(localStorage.getItem(STORE) || "{{}}");
for (const card of document.querySelectorAll(".card")) {{
  const img = IMAGES[card.dataset.h];
  card.querySelector(".slide").src = img.slide;
  card.querySelector(".crop").src = img.crop;
  card.querySelector(".text").textContent = img.heading + "\\n\\n" + img.text;
}}
for (const input of document.querySelectorAll(".card input")) {{
  const v = saved[input.name];
  if (input.type === "radio") input.checked = v === input.value; else if (v) input.value = v;
  input.addEventListener("input", () => {{
    saved[input.name] = input.value; localStorage.setItem(STORE, JSON.stringify(saved)); progress();
  }});
}}
function done(id) {{
  const c = saved[id + ":correct"];
  return c && saved[id + ":grounded"] && saved[id + ":quiz_valid"]
    && (c === "yes" || saved[id + ":failure_category"]);
}}
function progress() {{
  let n = 0;
  for (const card of document.querySelectorAll(".card")) {{
    const ok = done(card.dataset.id); card.classList.toggle("done", !!ok); if (ok) n++;
  }}
  document.getElementById("count").textContent = n;
}}
progress();
function parseCsv(text) {{
  const rows = []; let row = [], cell = "", quoted = false;
  for (let i = 0; i < text.length; i++) {{
    const ch = text[i];
    if (quoted) {{
      if (ch === '"' && text[i + 1] === '"') {{ cell += '"'; i++; }}
      else if (ch === '"') quoted = false; else cell += ch;
    }} else if (ch === '"') quoted = true;
    else if (ch === ",") {{ row.push(cell); cell = ""; }}
    else if (ch === "\\n" || ch === "\\r") {{
      if (ch === "\\r" && text[i + 1] === "\\n") i++;
      row.push(cell); rows.push(row); row = []; cell = "";
    }} else cell += ch;
  }}
  if (cell || row.length) {{ row.push(cell); rows.push(row); }}
  return rows;
}}
document.getElementById("load").onchange = async (event) => {{
  const [head, ...rows] = parseCsv(await event.target.files[0].text());
  for (const r of rows) {{
    const id = r[head.indexOf("item_id")];
    for (const c of COLUMNS.slice(1)) {{ const v = r[head.indexOf(c)]; if (v) saved[id + ":" + c] = v; }}
  }}
  localStorage.setItem(STORE, JSON.stringify(saved));
  location.reload();
}};
document.getElementById("dl").onclick = () => {{
  const q = s => /[",\\n]/.test(s) ? '"' + s.replaceAll('"', '""') + '"' : s;
  const rows = [COLUMNS.join(",")];
  for (const card of document.querySelectorAll(".card")) {{
    const id = card.dataset.id;
    rows.push([id, ...COLUMNS.slice(1).map(c => q(saved[id + ":" + c] || ""))].join(","));
  }}
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([rows.join("\\n") + "\\n"], {{type: "text/csv"}}));
  a.download = "labels.csv"; a.click();
}};
</script></body></html>
"""


def main(argv: list[str] | None = None) -> None:
    parser = cli(__doc__)
    parser.add_argument("--set", type=Path, required=True, dest="set_path")
    parser.add_argument("--runs", type=Path, nargs="+", required=True)
    parser.add_argument("--out-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--force", action="store_true", help="overwrite existing labels")
    args = parser.parse_args(argv)
    paths = build(load_set(args.set_path), args.runs, args.out_dir, force=args.force)
    print(
        f"Open {paths['label_sheet.html']} to label. Don't open {paths['labels_key.json']} until you're done."
    )


if __name__ == "__main__":
    main()
