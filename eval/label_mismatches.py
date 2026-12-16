# Issue #22: AO labels where we and the answer key disagree on the event type. Lists every key event
# matched on the right day but with another type, grouped by its AO label (the key's summary).
# Pairs where our event is an undated-template line such as "Documentation was received and filed."
# are listed apart: there the key event was really missed, which is not a label question.
#
#   uv run python -m eval.label_mismatches <run_id> [--keys DIR] [--batches level_3_*]
#
# --keys points at another copy of data/v1, e.g. Level 3 keys rebuilt with
# `python -m eval.import_ao_packets --repair-l3-dates --out DIR`. Makes no model calls.

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

from eval.compare_runs import DATA, RUNS
from eval.score import score

FILLER = re.compile(r"^(documentation|document) (was |were )?received and filed\.?$", re.IGNORECASE)


def collect(run_id: str, keys: Path = DATA, batches: str = "level_3_*", runs: Path = RUNS) -> dict:
    labels, filler = defaultdict(list), []
    totals = defaultdict(int)
    for key_path in sorted(keys.glob(f"{batches}/*/ground_truth.json")):
        batch, case = key_path.parent.parent.name, key_path.parent.name
        timeline = runs / batch / run_id / case / "timeline.json"
        if not timeline.is_file():
            continue
        key = json.loads(key_path.read_text(encoding="utf-8"))["events"]
        model = json.loads(timeline.read_text(encoding="utf-8"))["events"]
        s = score(key, model)
        totals["cases"] += 1
        totals["key"] += len(key)
        totals["matched"] += len(s["exact"]) + len(s["other_type"]) + len(s["close"])
        for k, m in s["other_type"]:
            if FILLER.match((m.get("summary") or "").strip()):
                filler.append((case, k, m))
            else:
                labels[k["summary"]].append((case, k, m))
    return {"labels": labels, "filler": filler, "totals": totals}


def markdown(run_id: str, result: dict) -> str:
    labels, filler, t = result["labels"], result["filler"], result["totals"]
    real = sum(len(v) for v in labels.values())
    lines = [f"Run `{run_id}`: {t['cases']} cases, {t['key']} key events, {t['matched']} matched; "
             f"{real + len(filler)} matched on the right day with another type.", "",
             f"## Real disagreements ({real} events, {len(labels)} labels)", "",
             "| AO label | Times | Key type | Our type(s) | Example (our summary) |", "|---|---|---|---|---|"]
    for label, items in sorted(labels.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        key_types = ", ".join(sorted({k["event_type"] for _, k, _ in items}))
        ours = ", ".join(sorted({m["event_type"] for _, _, m in items}))
        case, _, m = items[0]
        lines.append(f"| {label} | {len(items)} | {key_types} | {ours} | {case}: {m['summary'][:90].replace('|', '/')} |")
    lines += ["", f"## Paired with a filing note: the key event was really missed ({len(filler)})", ""]
    lines += [f"- {case}: {k['summary']} ({k['event_type']})" for case, k, _ in filler] or ["- none"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Type disagreements by AO label (issue #22).")
    parser.add_argument("run_id")
    parser.add_argument("--keys", type=Path, default=DATA, help="answer-key root (default data/v1)")
    parser.add_argument("--batches", default="level_3_*", help="batch folders to read (glob, default level_3_*)")
    args = parser.parse_args(argv)
    print(markdown(args.run_id, collect(args.run_id, args.keys, args.batches)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
