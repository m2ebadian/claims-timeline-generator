"""Score SG-2 extraction against AO ground truth, artifact by artifact.

This is not the SG-7 harness: it never builds a timeline. It asks the question
SG-2 alone can answer: for each ground-truth event, did extraction find an event
of that type, with that date, in the artifacts the ground truth cites?

    uv run python -m eval.extraction_check data/v1 [--label NAME] [--prompt-version extract_v1]
        [--model SLUG] [--batches level_2_packet_a,...] [--limit N] [--workers 8]

Writes runs/extraction/<label>/{summary.md, scores.json, misses.md, raw/<case>.json}.

Scoring rules, all per ground-truth (GT) event:
- reachable: at least one cited artifact has text (not needs_ocr). Unreachable
  events are counted, never scored: they need OCR (SG-12), not a better prompt.
- type hit: some cited, reachable artifact yielded an event of the same type.
- date hit: some cited artifact yielded a same-type event whose resolved date
  (explicit, or relative to artifact_date via dates.py) equals the expected date.
  Level 3's delivered Event Date is known to be wrong, so its expected date is
  derived from dependency_chain ("one week ago (anchor 2026-03-23)"); a Level 3
  event without a chain has no scorable date. cross_artifact GT events are scored
  separately: SG-2 is not expected to date them.
- artifact_date: the GT's per-evidence artifact_date vs the extraction's.
- grounded: the excerpt occurs in Artifact.text after whitespace/quote/dash
  normalization (exact substring otherwise).
- extra: an extracted event that matches no GT event citing its artifact (same
  type and, when both have a date, the same date). Extras are not all errors: GT
  lists only the events AO chose to score.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from eval.import_ao_packets import relative_days
from timeline_pipeline import config
from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.dates import resolve_extraction
from timeline_pipeline.extraction.extract import extract_case
from timeline_pipeline.schema import (
    ArtifactExtraction,
    Case,
    DateBasis,
    GroundTruth,
    GroundTruthEvent,
)

RUNS_DIR = Path("runs/extraction")
_ANCHOR = re.compile(r"^(?P<expr>.+?)\s*\(anchor (?P<anchor>\d{4}-\d{2}-\d{2})\)")
_TRANSLATE = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "–": "-", "—": "-", " ": " ",
})


def normalize_text(text: str) -> str:
    return " ".join(text.translate(_TRANSLATE).split())


def excerpt_grounded(excerpt: str, text: str) -> bool:
    needle = normalize_text(excerpt)
    return bool(needle) and needle in normalize_text(text)


def expected_date(event: GroundTruthEvent, level: int | None) -> date | None:
    """The date extraction should find, or None when GT gives no trustworthy one."""
    if level != 3:
        return event.event_date
    chain = event.dependency_chain or ""
    match = _ANCHOR.match(chain)
    if not match:
        return None  # L3's verbatim Event Date is the repeated, wrong one
    days = relative_days(match.group("expr"))
    if days is None:
        return None
    return date.fromisoformat(match.group("anchor")) - timedelta(days=days)


@dataclass
class ExtractedView:
    """One extracted event with its resolved date, for scoring."""
    artifact_id: str
    index: int
    event_type: str
    resolved_date: date | None
    summary: str
    excerpt: str
    date_basis: str
    grounded: bool


@dataclass
class CaseScore:
    case_key: str
    level: int | None
    gt_events: int = 0
    reachable: int = 0
    type_hits: int = 0
    date_scorable: int = 0
    date_hits: int = 0
    date_any_type_hits: int = 0
    cross_scorable: int = 0
    cross_hits: int = 0
    artifact_dates: int = 0
    artifact_date_hits: int = 0
    extracted: int = 0
    grounded: int = 0
    extra: int = 0
    failed_artifacts: int = 0
    misses: list[dict] = field(default_factory=list)
    extras: list[dict] = field(default_factory=list)
    artifact_date_misses: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


def views_for(case: Case, extractions: dict[str, ArtifactExtraction]) -> dict[str, list[ExtractedView]]:
    texts = {a.artifact_id: a.text for a in case.artifacts}
    out: dict[str, list[ExtractedView]] = {}
    for artifact_id, extraction in extractions.items():
        resolved = resolve_extraction(extraction)
        out[artifact_id] = [
            ExtractedView(
                artifact_id=artifact_id,
                index=i,
                event_type=event.event_type.value,
                resolved_date=resolved[i].event_date,
                summary=event.summary,
                excerpt=event.excerpt,
                date_basis=event.date_basis.value,
                grounded=excerpt_grounded(event.excerpt, texts.get(artifact_id, "")),
            )
            for i, event in enumerate(extraction.events)
        ]
    return out


def score_case(
    case_key: str,
    case: Case,
    truth: GroundTruth,
    extractions: dict[str, ArtifactExtraction],
    failed: set[str] = frozenset(),
) -> CaseScore:
    """Score one case. `failed` artifacts had text but no extraction: they count as misses."""
    score = CaseScore(case_key=case_key, level=truth.level)
    names = {a.artifact_id: a.filename for a in case.artifacts}
    has_text = {a.artifact_id for a in case.artifacts if not a.needs_ocr and a.text.strip()}
    views = views_for(case, extractions)
    matched: set[tuple[str, int]] = set()

    for gt in truth.events:
        score.gt_events += 1
        cited = [e.artifact_id for e in gt.evidence]
        reachable = [a for a in cited if a in has_text]
        if not reachable:
            continue
        score.reachable += 1
        candidates = [v for a in reachable for v in views.get(a, [])]
        same_type = [v for v in candidates if v.event_type == gt.event_type.value]
        want = expected_date(gt, truth.level)
        cross = gt.date_basis == DateBasis.CROSS_ARTIFACT

        type_hit = bool(same_type)
        score.type_hits += type_hit
        date_hit = None
        if want is not None:
            date_hit = any(v.resolved_date == want for v in same_type)
            if cross:
                score.cross_scorable += 1
                score.cross_hits += date_hit
            else:
                score.date_scorable += 1
                score.date_hits += date_hit
                score.date_any_type_hits += any(v.resolved_date == want for v in candidates)

        for v in same_type:
            if want is None or v.resolved_date is None or v.resolved_date == want:
                matched.add((v.artifact_id, v.index))

        if not type_hit or date_hit is False:
            score.misses.append({
                "gt_id": gt.event_id,
                "gt_type": gt.event_type.value,
                "gt_summary": gt.summary,
                "gt_basis": gt.date_basis.value,
                "expected_date": want.isoformat() if want else None,
                "dependency_chain": gt.dependency_chain,
                "miss": "type" if not type_hit else ("cross_date" if cross else "date"),
                "artifacts": [names.get(a, a) for a in reachable],
                "failed_artifacts": [names.get(a, a) for a in reachable if a in failed],
                "extracted": [
                    {"file": names.get(v.artifact_id), "type": v.event_type,
                     "date": v.resolved_date.isoformat() if v.resolved_date else None,
                     "basis": v.date_basis, "summary": v.summary}
                    for v in candidates
                ],
            })

    truth_artifact_dates: dict[str, date] = {}
    for gt in truth.events:
        for ev in gt.evidence:
            if ev.artifact_date is not None:
                truth_artifact_dates.setdefault(ev.artifact_id, ev.artifact_date)
    for artifact_id, extraction in extractions.items():
        if artifact_id in truth_artifact_dates:
            score.artifact_dates += 1
            if extraction.artifact_date == truth_artifact_dates[artifact_id]:
                score.artifact_date_hits += 1
            else:
                score.artifact_date_misses.append({
                    "file": names.get(artifact_id),
                    "expected": truth_artifact_dates[artifact_id].isoformat(),
                    "got": extraction.artifact_date.isoformat() if extraction.artifact_date else None,
                })

    for artifact_views in views.values():
        for v in artifact_views:
            score.extracted += 1
            score.grounded += v.grounded
            if (v.artifact_id, v.index) not in matched:
                score.extra += 1
                score.extras.append({
                    "file": names.get(v.artifact_id), "type": v.event_type,
                    "date": v.resolved_date.isoformat() if v.resolved_date else None,
                    "summary": v.summary, "grounded": v.grounded,
                })
    score.failed_artifacts = len(failed)
    return score


# ---- running ----

def find_cases(root: Path, batches: set[str] | None) -> list[Path]:
    if (root / "ground_truth.json").is_file():
        return [root]
    cases = sorted(p.parent for p in root.glob("*/*/ground_truth.json"))
    if batches:
        cases = [c for c in cases if c.parent.name in batches]
    return cases


def run_case(case_dir: Path, client, cache, prompt_version: str, raw_dir: Path) -> CaseScore:
    from timeline_pipeline.ingest import ingest_case

    case, _ = ingest_case(case_dir, case_dir.parent.name, case_dir.name, has_header=True)
    truth = GroundTruth.model_validate_json((case_dir / "ground_truth.json").read_text(encoding="utf-8"))
    if truth.case_id != case.case_id:
        raise RuntimeError(f"{case_dir}: case_id {case.case_id} does not match ground truth {truth.case_id}")
    run = extract_case(case, client, cache, prompt_version)
    failed = {r.artifact_id for r in run.report.results if r.status == "failed"}
    key = f"{case_dir.parent.name}/{case_dir.name}"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / f"{case_dir.parent.name}__{case_dir.name}.json").write_text(json.dumps({
        "case": key,
        "report": run.report.model_dump(mode="json"),
        "extractions": {
            f"{a.filename} [{a.artifact_id}]": run.extractions[a.artifact_id].model_dump(mode="json")
            for a in case.artifacts if a.artifact_id in run.extractions
        },
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    score = score_case(key, case, truth, run.extractions, failed)
    score.tokens = (run.report.input_tokens, run.report.output_tokens)  # type: ignore[attr-defined]
    return score


def _pct(n: int, d: int) -> str:
    return f"{n / d:.1%} ({n}/{d})" if d else "n/a"


def summarize(scores: list[CaseScore], header: str) -> str:
    by_level: dict[str, list[CaseScore]] = defaultdict(list)
    for s in scores:
        by_level[f"L{s.level}"].append(s)
    by_level["all"] = scores

    rows = [
        "| metric | " + " | ".join(by_level) + " |",
        "|---|" + "---|" * len(by_level),
    ]

    def row(name, num, den):
        cells = []
        for group in by_level.values():
            cells.append(_pct(sum(getattr(s, num) for s in group), sum(getattr(s, den) for s in group)))
        rows.append(f"| {name} | " + " | ".join(cells) + " |")

    def count(name, attr):
        rows.append(f"| {name} | " + " | ".join(str(sum(getattr(s, attr) for s in g)) for g in by_level.values()) + " |")

    rows.append("| cases | " + " | ".join(str(len(g)) for g in by_level.values()) + " |")
    row("GT events reachable (has text)", "reachable", "gt_events")
    row("type recall", "type_hits", "reachable")
    row("date accuracy (same type)", "date_hits", "date_scorable")
    row("date found (any type)", "date_any_type_hits", "date_scorable")
    row("cross-artifact dated in-document", "cross_hits", "cross_scorable")
    row("artifact_date accuracy", "artifact_date_hits", "artifact_dates")
    row("excerpt grounded", "grounded", "extracted")
    row("extra events (unmatched)", "extra", "extracted")
    count("failed artifacts", "failed_artifacts")
    tokens_in = sum(getattr(s, "tokens", (0, 0))[0] for s in scores)
    tokens_out = sum(getattr(s, "tokens", (0, 0))[1] for s in scores)
    return f"{header}\n\nTokens this run (cache hits count 0): {tokens_in} in / {tokens_out} out\n\n" + "\n".join(rows) + "\n"


def misses_markdown(scores: list[CaseScore]) -> str:
    out = ["# Misses\n"]
    for s in scores:
        if not (s.misses or s.artifact_date_misses):
            continue
        out.append(f"## {s.case_key}\n")
        for m in s.misses:
            out.append(f"- **{m['miss']} miss** {m['gt_id']} `{m['gt_type']}` {m['expected_date']} "
                       f"({m['gt_basis']}) — {m['gt_summary']}"
                       + (f" — chain: {m['dependency_chain']}" if m['dependency_chain'] else ""))
            out.append(f"  - cited: {', '.join(m['artifacts'])}"
                       + (f" (FAILED: {', '.join(m['failed_artifacts'])})" if m['failed_artifacts'] else ""))
            for e in m["extracted"]:
                out.append(f"    - {e['file']}: `{e['type']}` {e['date']} [{e['basis']}] {e['summary']}")
        for m in s.artifact_date_misses:
            out.append(f"- **artifact_date** {m['file']}: expected {m['expected']}, got {m['got']}")
        out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    from timeline_pipeline.extraction.client import OpenRouterClient

    parser = argparse.ArgumentParser(prog="python -m eval.extraction_check", description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path, help="data/v1, one batch folder, or one case folder")
    parser.add_argument("--label", help="run name (default: <prompt-version>)")
    parser.add_argument("--prompt-version", default=config.PROMPT_VERSION)
    parser.add_argument("--model", help="OpenRouter slug (default: TIMELINE_EXTRACTION_MODEL)")
    parser.add_argument("--batches", help="comma-separated batch folders to include")
    parser.add_argument("--limit", type=int, help="first N cases only")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--cache", type=Path, help="cache dir (default: TIMELINE_CACHE_DIR)")
    args = parser.parse_args(argv)

    cases = find_cases(args.root, set(args.batches.split(",")) if args.batches else None)[: args.limit]
    if not cases:
        print(f"no cases with ground_truth.json under {args.root}", file=sys.stderr)
        return 2
    client = OpenRouterClient(model=args.model)
    cache = ExtractionCache(args.cache)
    out_dir = RUNS_DIR / (args.label or args.prompt_version)
    raw_dir = out_dir / "raw"

    def work(case_dir: Path):
        try:
            return run_case(case_dir, client, cache, args.prompt_version, raw_dir)
        except Exception as exc:  # one broken case must not sink the run
            print(f"ERROR {case_dir}: {exc}", file=sys.stderr)
            return None

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(work, cases))
    scores = [s for s in results if s is not None]
    errors = len(results) - len(scores)

    header = (f"# Extraction check: {out_dir.name}\n\nmodel `{client.model}`, prompt `{args.prompt_version}`, "
              f"{len(scores)} cases" + (f", **{errors} errored**" if errors else ""))
    summary = summarize(scores, header)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.md").write_text(summary, encoding="utf-8")
    (out_dir / "misses.md").write_text(misses_markdown(scores), encoding="utf-8")
    (out_dir / "scores.json").write_text(json.dumps([s.as_dict() for s in scores], indent=2, default=str),
                                         encoding="utf-8")
    print(summary)
    print(f"wrote {out_dir}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
