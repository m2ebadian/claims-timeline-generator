# Score several pipeline runs of the same cases against the ground truth, side by side.
#
#   uv run python -m eval.compare_runs cmp_normal cmp_rag
#
# Each run id is a `batch --run-id` folder: runs/output/<batch_key>/<run_id>/<case>/timeline.json,
# scored against data/v1/<batch_key>/<case>/ground_truth.json. Writes runs/eval/compare_<ids>.md.
#
#   uv run python -m eval.compare_runs today_b my_change --keys <dir> --batches "level_3_*"
#
# --keys scores against another copy of the answer keys with the same layout, such as the repaired
# Level 3 keys (eval.import_ao_packets --repair-l3-dates --out <dir>); the report's file name then
# ends in _keys-<dir name>-<short hash of its path>. --batches limits the batch folders scored
# (a glob, default all).
#
# "reachable recall" leaves out ground-truth events cited only by image files: a run without OCR
# can't find those, so it separates retrieval/extraction misses from OCR gaps.
# Besides the per-level table it breaks scores down by line of business and lists the prompt
# version and model each run used.

import argparse
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

from eval.metrics import metrics
from eval.score import score
from timeline_pipeline.schema import stable_artifact_id

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data" / "v1"
RUNS = REPO / "runs" / "output"
OUT = REPO / "runs" / "eval"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}
COLUMNS = [("recall", "recall"), ("reachable_recall", "reachable recall"), ("precision", "precision"),
           ("f1", "F1"), ("date_acc", "date exact"), ("type_acc", "type"), ("evidence_acc", "evidence"),
           ("hallucination", "extra events"), ("contradiction_recall", "contradictions caught"),
           ("gap_recall", "gaps caught")]


def image_only_events(case_dir: Path, truth: dict) -> set[str]:
    files = case_dir.iterdir() if case_dir.is_dir() else []
    is_image = {stable_artifact_id(truth["case_id"], f.name): f.suffix.lower() in IMAGE_SUFFIXES
                for f in files}
    only = set()
    for event in truth["events"]:
        ids = [e["artifact_id"] for e in event.get("evidence", [])] or [event["source"]]
        if all(is_image.get(i, False) for i in ids):
            only.add(event["event_id"])
    return only


def score_case(case_dir: Path, timeline_path: Path, key_path: Path | None = None) -> dict:
    """case_dir holds the case files (for the image check); key_path defaults to its ground_truth.json."""
    key_path = key_path if key_path is not None else case_dir / "ground_truth.json"
    truth = json.loads(key_path.read_text(encoding="utf-8"))
    events = json.loads(timeline_path.read_text(encoding="utf-8"))["events"]
    result = score(truth["events"], events)
    row = metrics(result)
    unreachable = image_only_events(case_dir, truth)
    found = {k["event_id"] for k, _ in result["exact"] + result["other_type"] + result["close"]}
    reachable = [e for e in truth["events"] if e["event_id"] not in unreachable]
    row["reachable_recall"] = len(found - unreachable) / len(reachable) if reachable else None
    row["key_events"], row["model_events"] = len(truth["events"]), len(events)
    row["level"] = truth.get("level")
    row["line_of_business"] = truth.get("line_of_business") or "unknown"
    saved = json.loads(timeline_path.read_text(encoding="utf-8"))
    row["prompt_version"] = saved.get("prompt_version") or "unknown"
    row["model"] = saved.get("model") or "unknown"
    return row


def average(rows: list[dict], field: str) -> float | None:
    values = [r[field] for r in rows if r.get(field) is not None]
    return sum(values) / len(values) if values else None


def pct(value) -> str:
    return "-" if value is None else f"{value:.0%}"


def collect(run_ids: list[str], keys: Path = DATA, batches: str = "*",
            runs: Path = RUNS, data: Path = DATA) -> tuple[dict, list[str]]:
    rows = defaultdict(list)  # (run_id, level) -> rows
    missing = []
    for key_dir in sorted(p for p in keys.glob(f"{batches}/*") if (p / "ground_truth.json").is_file()):
        batch_key = key_dir.parent.name
        case_dir = data / batch_key / key_dir.name  # the case files, for the image check
        for run_id in run_ids:
            timeline = runs / batch_key / run_id / key_dir.name / "timeline.json"
            if not timeline.is_file():
                missing.append(f"{run_id}: {batch_key}/{key_dir.name}")
                continue
            row = score_case(case_dir, timeline, key_dir / "ground_truth.json")
            row["case"] = f"{batch_key}/{key_dir.name}"
            rows[(run_id, row["level"])].append(row)
            rows[(run_id, "all")].append(row)
            rows[(run_id, "lob", row["line_of_business"])].append(row)
    return rows, missing


def run_cost(run_ids: list[str]) -> dict[str, float]:
    cost = defaultdict(float)
    for run_id in run_ids:
        for report in RUNS.glob(f"*/{run_id}/batch_report.json"):
            cost[run_id] += json.loads(report.read_text(encoding="utf-8")).get("cost_usd") or 0.0
    return cost


def markdown(run_ids: list[str], rows: dict, missing: list[str], keys_note: str = "") -> str:
    levels = sorted({key[1] for key in rows if len(key) == 2 and key[1] != "all"}, key=str) + ["all"]
    lines_of_business = sorted({key[2] for key in rows if len(key) == 3})
    cost = run_cost(run_ids)
    lines = [f"# Run comparison: {' vs '.join(run_ids)}", ""]
    if keys_note:
        lines += [keys_note, ""]
    lines += [
             "| level | run | cases | " + " | ".join(label for _, label in COLUMNS) + " |",
             "|---|---|---|" + "---|" * len(COLUMNS)]
    for level in levels:
        for run_id in run_ids:
            group = rows.get((run_id, level), [])
            if group:
                cells = " | ".join(pct(average(group, field)) for field, _ in COLUMNS)
                lines.append(f"| {level} | {run_id} | {len(group)} | {cells} |")
    lines += ["", "## By line of business", "",
              "| line of business | run | cases | " + " | ".join(label for _, label in COLUMNS) + " |",
              "|---|---|---|" + "---|" * len(COLUMNS)]
    for lob in lines_of_business:
        for run_id in run_ids:
            group = rows.get((run_id, "lob", lob), [])
            if group:
                cells = " | ".join(pct(average(group, field)) for field, _ in COLUMNS)
                lines.append(f"| {lob} | {run_id} | {len(group)} | {cells} |")
    lines += ["", "## Prompt version and model", "", "| run | prompt version | model | cases |", "|---|---|---|---|"]
    for run_id in run_ids:
        used = defaultdict(int)
        for row in rows.get((run_id, "all"), []):
            used[(row["prompt_version"], row["model"])] += 1
        for (prompt, model), count in sorted(used.items()):
            lines.append(f"| {run_id} | {prompt} | {model} | {count} |")
    lines += ["", "Cost of the model calls in each run (cached documents are free): "
              + ", ".join(f"{r} ${cost[r]:.2f}" for r in run_ids), "",
              "Scores are averages over cases (a '-' means no case had anything to score). reachable recall "
              "ignores ground-truth events cited only by image files, which a run without OCR can't read. "
              "Matching uses eval/score.py: one-to-one, maximising the total score (type, date within a few "
              "days, summary). contradictions / gaps caught: answer-key events with that flag that we matched "
              "and flagged too (only Levels 5-6 seed them)."]
    if missing:
        lines += ["", f"Missing timelines ({len(missing)}):"] + [f"- {m}" for m in missing]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m eval.compare_runs")
    parser.add_argument("run_ids", nargs="+", help="batch --run-id names to compare")
    parser.add_argument("--keys", type=Path, default=DATA,
                        help="folder of answer keys laid out like data/v1 (default: data/v1)")
    parser.add_argument("--batches", default="*", help="glob of batch folders to score, e.g. 'level_3_*'")
    args = parser.parse_args(argv)
    if not args.keys.is_dir():
        parser.error(f"--keys: no such folder: {args.keys}")
    rows, missing = collect(args.run_ids, keys=args.keys, batches=args.batches)
    other_keys = args.keys.resolve() != DATA.resolve()
    note = f"Scored against the answer keys in `{args.keys}`, not data/v1." if other_keys else ""
    if args.batches != "*":
        note = (note + " " if note else "") + f"Batches: `{args.batches}`."
    text = markdown(args.run_ids, rows, missing, note)
    OUT.mkdir(parents=True, exist_ok=True)
    name = "compare_" + "_vs_".join(re.sub(r"[^A-Za-z0-9_-]", "_", r) for r in args.run_ids)
    if other_keys:
        keys_name = re.sub(r"[^A-Za-z0-9_-]", "_", args.keys.resolve().name)
        keys_hash = hashlib.sha1(str(args.keys.resolve()).encode()).hexdigest()[:8]
        name += f"_keys-{keys_name}-{keys_hash}"
    if args.batches != "*":
        name += "_" + re.sub(r"[^A-Za-z0-9_-]", "_", args.batches)
    name += ".md"
    (OUT / name).write_text(text, encoding="utf-8")
    print(text)
    print(f"saved to {OUT / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
