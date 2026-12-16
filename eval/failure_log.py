# SG-10: failure log by category and level for one pipeline run, with examples.
#
#   uv run python -m eval.failure_log <run_id> [--examples N]
#
# Reads runs/output/<batch_key>/<run_id>/<case>/timeline.json for every case with an answer key
# in data/v1, matches it with eval/score.py, and counts the SG-10 categories:
#   missed event (split: only in an image file / other), wrong date, wrong type,
#   extra event (split: dated / undated), broken evidence link, ungrounded excerpt,
#   possible bad duplicate merge, missed contradiction, missed gap.
# Writes runs/eval/failures_<run_id>.md (and .json). Makes no model calls.

import argparse
import json
from collections import defaultdict
from pathlib import Path

from eval.compare_runs import DATA, OUT, RUNS, image_only_events
from eval.metrics import key_sources, model_sources
from eval.score import days_apart, score

CATEGORIES = [
    ("missed_image", "missed event: only in an image file"),
    ("missed_other", "missed event: other"),
    ("wrong_date", "wrong date (matched, date off by 1-3 days)"),
    ("wrong_type", "wrong type (matched, same day)"),
    ("extra_dated", "extra event, dated (not in the answer key)"),
    ("extra_undated", "extra event, undated"),
    ("broken_evidence", "broken evidence link (matched, cites none of the key's documents)"),
    ("ungrounded", "ungrounded excerpt (quote not found in its document)"),
    ("bad_merge", "possible bad duplicate merge (two same-type, same-day key events, one merged away)"),
    ("missed_contradiction", "missed contradiction flag"),
    ("missed_gap", "missed gap flag"),
]
SAME_DAY_SLACK = 1  # days between a merged event and the key events it may have swallowed


def describe(event: dict) -> str:
    return f"{event.get('event_date') or 'undated'} {event.get('event_type')}: {event.get('summary', '')[:90]}"


def within(gap: int | None, days: int) -> bool:
    return gap is not None and gap <= days  # a gap of 0 days is a match (0 is falsy, don't use `or`)


def bad_merges(key: list[dict], model: list[dict], result: dict) -> list[tuple[dict, list[dict]]]:
    # our merges only join events of the same type on the same day, so a wrong merge shows up
    # as: a merged model event of type T on day D whose documents cover two SEPARATE answer-key
    # events of type T within a day of D, one of which went missing (it was merged away).
    # Only a hint: two key events can share documents for other reasons
    missed = {id(k) for k in result["missed"]}
    found = []
    for event in model:
        if "merged_duplicate" not in (event.get("flags") or []):
            continue
        sources = model_sources(event)
        covered = [k for k in key if key_sources(k) & sources and k["event_type"] == event.get("event_type")
                   and within(days_apart(k.get("event_date"), event.get("event_date")), SAME_DAY_SLACK)]
        for i, a in enumerate(covered):
            for b in covered[i + 1:]:
                if id(a) in missed or id(b) in missed:
                    found.append((event, [a, b]))
                    break
            else:
                continue
            break
    return found


def case_failures(case_dir: Path, timeline_path: Path) -> tuple[int, dict[str, list[str]]]:
    truth = json.loads((case_dir / "ground_truth.json").read_text(encoding="utf-8"))
    key = truth["events"]
    model = json.loads(timeline_path.read_text(encoding="utf-8"))["events"]
    result = score(key, model)
    image_only = image_only_events(case_dir, truth)
    failures = defaultdict(list)

    for k in result["missed"]:
        failures["missed_image" if k["event_id"] in image_only else "missed_other"].append(describe(k))
    for k, m in result["close"]:
        failures["wrong_date"].append(f"key {describe(k)} | ours {describe(m)}")
    for k, m in result["other_type"]:
        failures["wrong_type"].append(f"key {describe(k)} | ours {describe(m)}")
    for m in result["extra"]:
        failures["extra_dated" if m.get("event_date") else "extra_undated"].append(describe(m))
    for k, m in result["exact"] + result["other_type"] + result["close"]:
        if not key_sources(k) & model_sources(m):
            failures["broken_evidence"].append(f"key {describe(k)} | ours cites {sorted(model_sources(m))}")
    for m in model:
        if "ungrounded" in (m.get("flags") or []):
            failures["ungrounded"].append(describe(m))
    for m, (a, b) in bad_merges(key, model, result):
        failures["bad_merge"].append(f"ours {describe(m)} | covers key {describe(a)} and {describe(b)}")
    matched = {id(k): m for k, m in result["exact"] + result["other_type"] + result["close"]}
    for k in key:
        for flag, category in (("contradiction", "missed_contradiction"), ("gap", "missed_gap")):
            if flag in (k.get("flags") or []):
                m = matched.get(id(k))
                if m is None or flag not in (m.get("flags") or []):
                    failures[category].append(describe(k))
    return truth.get("level"), failures


def collect(run_id: str) -> tuple[dict, list[str]]:
    by_level = defaultdict(lambda: defaultdict(list))  # level -> category -> [(case, text)]
    cases = defaultdict(int)
    missing = []
    for case_dir in sorted(p for p in DATA.glob("*/*") if (p / "ground_truth.json").is_file()):
        timeline = RUNS / case_dir.parent.name / run_id / case_dir.name / "timeline.json"
        if not timeline.is_file():
            missing.append(f"{case_dir.parent.name}/{case_dir.name}")
            continue
        level, failures = case_failures(case_dir, timeline)
        cases[level] += 1
        cases["all"] += 1
        for category, items in failures.items():
            for text in items:
                by_level[level][category].append((f"{case_dir.parent.name}/{case_dir.name}", text))
                by_level["all"][category].append((f"{case_dir.parent.name}/{case_dir.name}", text))
    return {"by_level": by_level, "cases": cases}, missing


def markdown(run_id: str, data: dict, missing: list[str], examples: int) -> str:
    levels = sorted((lvl for lvl in data["cases"] if lvl != "all"), key=str) + ["all"]
    by_level = data["by_level"]
    lines = [f"# Failure log: {run_id}", "",
             "Counts of each failure category per level (SG-10). Matching uses eval/score.py. "
             "\"possible bad duplicate merge\" is a heuristic: a merged event whose documents cover two separate answer-key "
             "events of its type within a day, one of which was missed.", "",
             "| category | " + " | ".join(f"level {lvl} ({data['cases'][lvl]} cases)" if lvl != "all"
                                         else f"all ({data['cases'][lvl]} cases)" for lvl in levels) + " |",
             "|---|" + "---|" * len(levels)]
    for category, label in CATEGORIES:
        lines.append(f"| {label} | " + " | ".join(str(len(by_level[lvl][category])) for lvl in levels) + " |")
    lines += ["", "## Examples", ""]
    for category, label in CATEGORIES:
        items = by_level["all"][category]
        if not items:
            continue
        lines += [f"### {label} ({len(items)})", ""]
        lines += [f"- `{case}`: {text}" for case, text in items[:examples]]
        lines.append("")
    if missing:
        lines += [f"Cases without a timeline in this run ({len(missing)}): " + ", ".join(missing), ""]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m eval.failure_log")
    parser.add_argument("run_id", help="a batch --run-id, e.g. ocr_on")
    parser.add_argument("--examples", type=int, default=5, help="examples shown per category (default 5)")
    args = parser.parse_args(argv)
    data, missing = collect(args.run_id)
    if not data["cases"]:
        print(f"no timelines found for run {args.run_id!r} under {RUNS}")
        return 1
    text = markdown(args.run_id, data, missing, args.examples)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"failures_{args.run_id}.md").write_text(text, encoding="utf-8")
    counts = {str(lvl): {cat: len(data["by_level"][lvl][cat]) for cat, _ in CATEGORIES} for lvl in data["cases"]}
    (OUT / f"failures_{args.run_id}.json").write_text(json.dumps({"run_id": args.run_id, "counts": counts},
                                                                indent=2), encoding="utf-8")
    print(text)
    print(f"saved to {OUT / f'failures_{args.run_id}.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
