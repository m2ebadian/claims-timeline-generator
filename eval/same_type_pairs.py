# Check a contradiction rule before writing it (issue #14): list every pair of same-type, dated events
# from different documents that are 1-N days apart in a saved run, and compare each pair with the
# answer key. A pair whose two dates are both in the key as events of that type is two real events,
# so a rule that merges it would raise a false alarm.
#
#   uv run python -m eval.same_type_pairs <run_id> [--type inspection] [--window 7] [--only-two]
#
# --only-two keeps cases with exactly two such events (the tightest rule). Makes no model calls.
# Measured on today_b (2026-12-05): 30 inspection pairs, 1 real contradiction (Level 5 Dev Case 2);
# with --only-two, 14 cases, 13 of them false alarms.

import argparse
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from eval.compare_runs import DATA, RUNS


@dataclass
class Pair:
    batch: str
    case: str
    first: dict
    second: dict
    key_dates: list[str]  # the answer key's dates for this event type

    @property
    def both_in_key(self) -> bool:
        return self.first["event_date"] in self.key_dates and self.second["event_date"] in self.key_dates


def usable(event: dict, event_type: str) -> bool:
    return (event.get("event_type") == event_type and bool(event.get("event_date"))
            and event.get("date_precision", "day") == "day" and "ungrounded" not in event.get("flags", []))


def case_pairs(events: list[dict], event_type: str, window: int, only_two: bool = False) -> list[tuple[dict, dict]]:
    dated = [e for e in events if usable(e, event_type)]
    if only_two and len(dated) != 2:
        return []
    pairs = []
    for n, a in enumerate(dated):
        for b in dated[n + 1:]:
            gap = abs((date.fromisoformat(a["event_date"]) - date.fromisoformat(b["event_date"])).days)
            if 1 <= gap <= window and a["source"] != b["source"]:
                pairs.append((a, b))
    return pairs


def find_pairs(run_id: str, event_type: str = "inspection", window: int = 7, only_two: bool = False,
               runs: Path = RUNS, data: Path = DATA) -> list[Pair]:
    found = []
    for timeline in sorted(runs.glob(f"*/{run_id}/*/timeline.json")):
        case_dir = timeline.parent
        batch = case_dir.parent.parent.name
        events = json.loads(timeline.read_text(encoding="utf-8"))["events"]
        key_path = data / batch / case_dir.name / "ground_truth.json"
        key_dates = []
        if key_path.exists():
            key = json.loads(key_path.read_text(encoding="utf-8"))
            key_dates = sorted({e["event_date"] for e in key["events"]
                                if e.get("event_type") == event_type and e.get("event_date")})
        for a, b in case_pairs(events, event_type, window, only_two):
            found.append(Pair(batch, case_dir.name, a, b, key_dates))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    parser.add_argument("--type", default="inspection", help="event type (default inspection)")
    parser.add_argument("--window", type=int, default=7, help="most days apart (default 7)")
    parser.add_argument("--only-two", action="store_true", help="only cases with exactly two such events")
    args = parser.parse_args(argv)

    pairs = find_pairs(args.run_id, args.type, args.window, args.only_two)
    for p in pairs:
        verdict = "two real events in the key" if p.both_in_key else "one or none in the key"
        print(f"{p.batch} | {p.case} | {p.first['event_date']} vs {p.second['event_date']} | {verdict}")
        print(f"    A: {p.first['summary'][:110]}")
        print(f"    B: {p.second['summary'][:110]}")
    cases = len({(p.batch, p.case) for p in pairs})
    real = sum(p.both_in_key for p in pairs)
    print(f"\n{len(pairs)} {args.type} pairs in {cases} cases; {real} of them are two events the key lists separately.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
