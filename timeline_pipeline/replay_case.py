# Rebuilds a timeline from a saved run plus human-reviewed date links. No model calls.
#
# exit codes: 0 every link resolved, 1 output saved but a link didn't resolve,
# 2 stopped before writing (bad input, a link that doesn't fit this run, or files in the way),
# 3 saving failed, so the output may be missing or incomplete

import argparse
import hashlib
import sys
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from timeline_pipeline.assembly import CandidateLink, LinkStatus, assemble_timeline, build_case_candidates
from timeline_pipeline.assembly.anchor_discovery import reference_ids
from timeline_pipeline.assembly.candidates import AssemblyCandidate
from timeline_pipeline.assembly.report import check_run_consistency
from timeline_pipeline.extraction.extract import ExtractionRun
from timeline_pipeline.extraction.report import ExtractionReport
from timeline_pipeline.schema import ArtifactExtraction, Case

TIMELINE_FILE = "timeline.json"
REPORT_FILE = "assembly_report.json"


class SavedExtraction(BaseModel):
    case_id: str
    report: ExtractionReport
    extractions: dict[str, ArtifactExtraction]


class ReviewedLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dependent_index: int
    dependent_artifact_id: str
    dependent_event_index: int
    anchor_index: int
    anchor_artifact_id: str
    anchor_event_index: int
    reference_id: str
    offset_days: int


class ReviewedLinks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str
    case_id: str
    case_sha256: str
    extraction_sha256: str
    links: list[ReviewedLink]


class ReplaySaveError(Exception):
    pass


def check_file_hash(name: str, content: bytes, expected: str) -> None:
    actual = hashlib.sha256(content).hexdigest()
    if actual != expected:
        raise ValueError(f"{name} isn't the file these links were reviewed against (sha256 {actual})")


def parse_saved_run(case_bytes: bytes, extraction_bytes: bytes) -> tuple[Case, ExtractionRun]:
    case = Case.model_validate_json(case_bytes)
    saved = SavedExtraction.model_validate_json(extraction_bytes)

    if saved.case_id != case.case_id:
        raise ValueError(f"extraction.json is for {saved.case_id}, but case.json is {case.case_id}")

    return case, ExtractionRun(report=saved.report, extractions=saved.extractions)


def load_reviewed_links(path: Path) -> ReviewedLinks:
    return ReviewedLinks.model_validate_json(path.read_text(encoding="utf-8"))


def candidate_problems(name: str, index: int, artifact_id: str, event_index: int, reference_id: str,
                       candidates: list[AssemblyCandidate]) -> list[str]:
    if index < 0 or index >= len(candidates):
        return [f"{name} index {index} is out of range"]

    candidate = candidates[index]
    problems = []

    if candidate.artifact_id != artifact_id:
        problems.append(f"{name} {index} is in {candidate.artifact_id}, not {artifact_id}")

    if candidate.resolved_date.index != event_index:
        problems.append(f"{name} {index} is event {candidate.resolved_date.index} of its document, not {event_index}")

    evidence = candidate.grounding.evidence
    if evidence is None or reference_id not in reference_ids(evidence.excerpt):
        problems.append(f"{name} {index}'s grounded excerpt doesn't contain {reference_id}")

    return problems


def link_problems(link: ReviewedLink, candidates: list[AssemblyCandidate]) -> list[str]:
    problems = candidate_problems(
        "dependent", link.dependent_index, link.dependent_artifact_id, link.dependent_event_index,
        link.reference_id, candidates,
    )
    problems += candidate_problems(
        "anchor", link.anchor_index, link.anchor_artifact_id, link.anchor_event_index,
        link.reference_id, candidates,
    )

    if 0 <= link.dependent_index < len(candidates):
        relative = candidates[link.dependent_index].event.relative
        if relative is None:
            problems.append(f"dependent {link.dependent_index} has no relative date")
        elif relative.offset_days != link.offset_days:
            problems.append(
                f"dependent {link.dependent_index} has offset {relative.offset_days}, not {link.offset_days}"
            )

    return problems


def check_reviewed_links(reviewed: ReviewedLinks, case: Case, candidates: list[AssemblyCandidate]) -> None:
    if reviewed.case_id != case.case_id:
        raise ValueError(f"the links are for {reviewed.case_id}, but this run is {case.case_id}")

    problems = []
    for link in reviewed.links:
        problems += link_problems(link, candidates)

    if problems:
        raise ValueError("the reviewed links don't fit this run: " + "; ".join(problems))


def check_output_folder(run_dir: Path, out_dir: Path, overwrite: bool) -> None:
    # even --overwrite must never touch the original run
    if out_dir.resolve() == run_dir.resolve():
        raise ValueError("--out has to be a different folder from the saved run")

    if out_dir.exists() and not out_dir.is_dir():
        raise NotADirectoryError(f"{out_dir} is not a folder")

    if overwrite:
        return

    existing = [str(out_dir / name) for name in (TIMELINE_FILE, REPORT_FILE) if (out_dir / name).exists()]
    if existing:
        raise FileExistsError(f"already exists (use --overwrite to replace): {', '.join(existing)}")


def run_replay(run_dir: Path, links_path: Path, out_dir: Path, overwrite: bool = False,
               generated_at: datetime | None = None):
    check_output_folder(run_dir, out_dir, overwrite)
    reviewed = load_reviewed_links(links_path)

    # read once, so the bytes we hash are the same bytes we use
    case_bytes = (run_dir / "case.json").read_bytes()
    extraction_bytes = (run_dir / "extraction.json").read_bytes()
    check_file_hash("case.json", case_bytes, reviewed.case_sha256)
    check_file_hash("extraction.json", extraction_bytes, reviewed.extraction_sha256)

    case, extraction_run = parse_saved_run(case_bytes, extraction_bytes)
    check_run_consistency(case, extraction_run)
    check_reviewed_links(reviewed, case, build_case_candidates(case, extraction_run))

    links = [CandidateLink(link.dependent_index, link.anchor_index) for link in reviewed.links]
    assembled = assemble_timeline(case, extraction_run, generated_at, links)

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / TIMELINE_FILE).write_text(assembled.timeline.model_dump_json(indent=2) + "\n", encoding="utf-8")
        (out_dir / REPORT_FILE).write_text(assembled.report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    except OSError as e:
        raise ReplaySaveError(str(e)) from e

    return assembled


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m timeline_pipeline.replay_case",
        description="Rebuild a timeline from a saved run and a reviewed date-links file, with no model calls.",
    )
    parser.add_argument("run_dir", type=Path, help="folder holding case.json and extraction.json")
    parser.add_argument("--links", type=Path, required=True, help="reviewed links JSON file")
    parser.add_argument("--out", type=Path, required=True, help="separate folder for the replayed files")
    parser.add_argument("--overwrite", action="store_true", help="replace existing replay files")
    args = parser.parse_args(argv)

    try:
        assembled = run_replay(args.run_dir, args.links, args.out, args.overwrite)
    except ReplaySaveError as e:
        print(f"error: saving failed: {e}", file=sys.stderr)
        print(f"The output in {args.out} may be missing or incomplete, don't rely on it.", file=sys.stderr)
        return 3
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    print("reviewed links applied, no model calls made")
    print(assembled.report.summary())
    print(f"saved to: {args.out}")

    failed = [item for item in assembled.report.date_link_resolutions if item.status != LinkStatus.RESOLVED]
    if failed:
        print(f"WARNING: {len(failed)} reviewed links did not resolve")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
