# Issue #21: which events does a run list that the answer keys leave out? Groups the extra events
# by keywords in their summaries, and says what precision would be if each group were dropped, so
# the data team can decide group by group. Extras that look like repeats of an event we already
# matched (same type, same day or undated, at least half the words shared) are a merge problem for
# the backend and get their own group.
#
#   uv run python -m eval.extra_events <run_id> [<batch> ...]     (default batch: level_1)
#
# Precision here is pooled (all matched / all our events); eval.compare_runs averages per case.
# Makes no model calls.

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

from eval.compare_runs import DATA, RUNS
from eval.score import score

REPEAT = "likely a repeat of a matched event (same type, same day or undated, similar words)"
OTHER = "other"

# first match wins, so the order matters (a "police report received" is police, not documents)
GROUPS = [
    ("hidden damage or supplement found", r"(hidden damage|additional (hidden )?damage|supplement|teardown|disassembly)"),
    ("medical (EMS, ER, doctor visits, pain)", r"\b(ems|ambulance|paramedic|emergency (department|room)|urgent care|"
                                               r"hospital|physician|doctor|diagnos|treated|treatment|chiropract|x-ray|"
                                               r"clinic|medical|injur|pain|discharged|follow-up visit|evaluated)"),
    ("tow and storage", r"\b(tow|towed|towing|storage)"),
    ("claim handling steps (assigned, reported, reviews, referrals)",
     r"(assigned|claim was reported|reported the claim|subrogation|liability review|weather verification|referral|"
     r"handling was authorized|valuation was completed|quality-control)"),
    ("rental car", r"\b(rental|renter|rent a)"),
    ("police and citations", r"\b(police|officer|citation|cited|ticket|sheriff|trooper|incident report)"),
    ("single call, email or message", r"\b(call(ed|s)?|phone|voicemail|e-?mail(ed)?|text(ed)? message|message|"
                                      r"spoke|left a|contacted|notified|informed|reached)"),
    ("documents sent or received", r"\b(received|submitted|sent|uploaded|provided|documentation|document|photos?|"
                                   r"invoice|receipt|statement|form|signed)"),
    ("scheduling", r"\b(scheduled|appointment|arranged|set up|booked)"),
    ("vehicle drop-off, pickup or release", r"\b(picked up|pick-up|pickup|dropped off|drop-off|released|delivered|returned)"),
]
STOP = {"the", "a", "an", "was", "were", "of", "to", "on", "at", "and", "for", "by", "in", "with", "is", "had", "been"}


def words(text: str | None) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9$.,]+", (text or "").lower()) if w not in STOP and not w.isdigit()}


def overlap(a: str | None, b: str | None) -> float:
    wa, wb = words(a), words(b)
    return len(wa & wb) / min(len(wa), len(wb)) if wa and wb else 0.0


def group_of(event: dict, matched_events: list[dict] = ()) -> str:
    for m in matched_events:
        if m["event_type"] != event["event_type"]:
            continue
        if event.get("event_date") and m.get("event_date") != event.get("event_date"):
            continue
        if overlap(event.get("summary"), m.get("summary")) >= 0.5:
            return REPEAT
    text = (event.get("summary") or "").lower()
    for name, pattern in GROUPS:
        if re.search(pattern, text):
            return name
    return OTHER


def collect(run_id: str, batches: list[str], runs: Path = RUNS, data: Path = DATA) -> dict:
    extras = defaultdict(list)
    matched_total = model_total = cases = 0
    for batch in batches:
        for key_path in sorted((data / batch).glob("*/ground_truth.json")):
            timeline = runs / batch / run_id / key_path.parent.name / "timeline.json"
            if not timeline.is_file():
                continue
            key = json.loads(key_path.read_text(encoding="utf-8"))["events"]
            model = json.loads(timeline.read_text(encoding="utf-8"))["events"]
            s = score(key, model)
            pairs = s["exact"] + s["other_type"] + s["close"]
            matched_total += len(pairs)
            model_total += len(model)
            cases += 1
            matched_events = [m for _, m in pairs]
            for m in s["extra"]:
                extras[group_of(m, matched_events)].append((key_path.parent.name, m))
    return {"extras": extras, "matched": matched_total, "model": model_total, "cases": cases}


def markdown(run_id: str, batches: list[str], result: dict) -> str:
    matched, model, extras = result["matched"], result["model"], result["extras"]
    n_extra = sum(len(v) for v in extras.values())
    if not model:
        return f"No saved timelines with answer keys for run {run_id} in {', '.join(batches)}."
    base = matched / model
    lines = [f"Run `{run_id}` ({', '.join(batches)}): {result['cases']} cases, {model} events, {matched} matched, "
             f"{n_extra} extra. Precision {base:.0%} (pooled).", "",
             "| Group | Extras | Dated / undated | Precision if dropped | Two examples |", "|---|---|---|---|---|"]
    for name, items in sorted(extras.items(), key=lambda kv: (kv[0] == OTHER, -len(kv[1]), kv[0])):
        dated = sum(1 for _, m in items if m.get("event_date"))
        remaining = model - len(items)
        p = matched / remaining if remaining else None  # dropping this group would empty the run
        dropped = f"{p:.0%} (+{(p - base) * 100:.0f} pts)" if p is not None else "-"
        examples = " · ".join(f"{case}: \"{m['summary'][:90]}\"" for case, m in items[:2]).replace("|", "/")
        lines.append(f"| {name} | {len(items)} | {dated} / {len(items) - dated} | {dropped} "
                     f"| {examples} |")
    decided = sum(len(v) for k, v in extras.items() if k != REPEAT)
    if decided and model > decided:
        lines += ["", f"Every group except the repeats dropped ({decided} events): {matched / (model - decided):.0%}."]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Group a run's extra events (issue #21).")
    parser.add_argument("run_id")
    parser.add_argument("batches", nargs="*", default=["level_1"])
    args = parser.parse_args(argv)
    print(markdown(args.run_id, args.batches, collect(args.run_id, args.batches)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
