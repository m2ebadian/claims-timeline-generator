# The pipeline's command line.
#
#   python -m timeline_pipeline run <case_dir_or_zip> [--via-pinecone]
#   python -m timeline_pipeline batch <cases_root> [--via-pinecone]
#   python -m timeline_pipeline run-stored <case_id> [--rag]   (a case already in Pinecone)
#   python -m timeline_pipeline ask <case_id> "<question>"     (SG-14: answer from a stored case)
#   add --rag to any of them: the model reads only passages Pinecone searches return (RAG)
#
# --via-pinecone stores each case in Pinecone, reads it back, and builds the timeline from the
# database copy. run-stored builds it from Pinecone alone, no local files needed.
#
# run exit codes are listed in run_case.py. batch exit codes:
# 0 every case was complete
# 1 at least one case was partial or failed (the others were still run and saved)
# 2 stopped before any model call
# 3 the cases ran but batch_report.json couldn't be saved

import argparse
import re
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from timeline_pipeline import config
from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import OpenRouterClient
from timeline_pipeline.run_case import (
    DEFAULT_OUTPUT_ROOT,
    START_ERRORS,
    add_cache_only_option,
    add_output_options,
    add_rag_options,
    model_client,
    case_name,
    default_case_store,
    process_case,
    run_from_args,
    run_stored_from_args,
    scrub,
    scrub_keys,
)
from timeline_pipeline.run_report import BatchCaseResult, BatchReport

BATCH_REPORT_FILE = "batch_report.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m timeline_pipeline", description="Build claim timelines.")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="process one case")
    run.add_argument("case", type=Path, help="case folder or .zip")
    run.add_argument("--batch-key", help="batch name, used for stable ids (default: local)")
    run.add_argument("--case-key", help="case name, used for stable ids (default: the folder or zip name)")
    run.add_argument("--out", type=Path, help="output folder (default: runs/output/<batch>/<case>)")
    run.add_argument("--strip-folder", help="exact wrapper folder to remove from zip paths")
    add_output_options(run)

    batch = commands.add_parser("batch", help="process every case folder or .zip directly inside a folder")
    batch.add_argument("cases_root", type=Path, help="folder holding the cases")
    batch.add_argument("--batch-key", help="batch name, used for stable ids (default: the folder's name)")
    batch.add_argument("--out", type=Path, help="output folder (default: runs/output/<batch>)")
    batch.add_argument("--run-id", help="keep this run apart from others: runs/output/<batch>/<run-id> "
                                        "(letters, digits, '.', '_', '-'; can't be combined with --out)")
    add_output_options(batch)

    stored = commands.add_parser("run-stored", help="build the timeline of a case already stored in Pinecone")
    stored.add_argument("case_id", help="the case's id (case-...), as printed when it was indexed")
    stored.add_argument("--out", type=Path, help="output folder (default: runs/output/pinecone/<case_id>)")
    stored.add_argument("--model", help="OpenRouter model slug (default: TIMELINE_EXTRACTION_MODEL)")
    stored.add_argument("--overwrite", action="store_true", help="replace existing output files")
    add_cache_only_option(stored)
    add_rag_options(stored)

    ask = commands.add_parser("ask", help="answer a question from a case stored in Pinecone (one model call)")
    ask.add_argument("case_id", help="the case's id (case-...), as printed when it was indexed")
    ask.add_argument("question", help="the question, in quotes")
    ask.add_argument("--model", help="OpenRouter model slug (default: TIMELINE_EXTRACTION_MODEL)")
    ask.add_argument("--top-k", type=int, default=8, help="passages searched (default 8)")
    ask.add_argument("--json", action="store_true", help="print the full result as JSON")

    return parser


def ask_from_args(args: argparse.Namespace, store=None, client=None, cache=None) -> int:
    """SG-14: read the case from Pinecone, search it, and answer with a checked quote.
    Exit codes: 0 answered, 1 not answered, 2 couldn't start."""
    from timeline_pipeline.verification.answer import answer_question

    try:
        store = store if store is not None else default_case_store()
        case = store.load(args.case_id)
        client = client if client is not None else OpenRouterClient(model=args.model)
        result = answer_question(case, args.question, lambda q, k: store.search(args.case_id, q, k), client,
                                 cache if cache is not None else ExtractionCache(), top_k=args.top_k)
    except START_ERRORS as e:
        print(scrub_keys(f"error: {e}"), file=sys.stderr)
        return 2
    if args.json:
        print(result.model_dump_json(indent=2))
    else:
        print(result.answer)
        if result.evidence is not None:
            print(f"\nFrom {result.filename}:\n  {result.evidence.excerpt}")
        cost = "unknown" if result.cost_usd is None else f"${result.cost_usd:.4f}"
        print(f"\n{result.passages} passages searched, cost {cost}{' (cached)' if result.cached else ''}")
    return 0 if result.answered else 1


def find_cases(root: Path) -> list[Path]:
    if not root.is_dir():
        raise NotADirectoryError(f"{root} is not a folder")

    cases = sorted(
        path for path in root.iterdir()
        if not path.name.startswith((".", "__"))
        and (path.is_dir() or path.suffix.lower() == ".zip")
    )
    if not cases:
        raise ValueError(f"no case folders or .zip files in {root}")

    names = [case_name(path).lower() for path in cases]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise ValueError(f"more than one case would get the same id: {repeated}")

    return cases


def excludes_in_case(case_path: Path, excludes: list[str]) -> list[str]:
    # a packet's README is in most cases, not all, and run_case refuses an exclude that matches nothing
    if case_path.is_dir():
        return [name for name in excludes if (case_path / name).is_file()]

    try:
        with zipfile.ZipFile(case_path) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, OSError):
        return []  # ingestion reports the bad zip for this case
    return [name for name in excludes if name in names]


def check_batch_inputs(root: Path, out_dir: Path, cases: list[Path], excludes: list[str], overwrite: bool) -> None:
    if out_dir.resolve().is_relative_to(root.resolve()):
        raise ValueError("--out can't be inside the cases folder, the next batch would read it as a case")

    report_path = out_dir / BATCH_REPORT_FILE
    if report_path.exists() and not overwrite:
        raise FileExistsError(f"already exists (use --overwrite to replace): {report_path}")

    found = {name for path in cases for name in excludes_in_case(path, excludes)}
    unmatched = [name for name in excludes if name not in found]
    if unmatched:
        raise ValueError(f"--exclude matched no file in any case: {unmatched}")


def run_one(path: Path, args, batch_key: str, out_dir: Path, client, cache, case_store=None) -> BatchCaseResult:
    case_key = case_name(path)
    secret = getattr(client, "api_key", "")
    started = time.perf_counter()

    try:
        run = process_case(
            path, batch_key=batch_key, case_key=case_key, out_dir=out_dir / case_key,
            has_header=True if args.has_header else None, exclude=excludes_in_case(path, args.exclude),
            overwrite=args.overwrite, client=client, cache=cache, case_store=case_store,
            rag=getattr(args, "rag", False), top_k=getattr(args, "top_k", 8),
            verify=getattr(args, "verify", False) or config.VERIFY,
            rerank=getattr(args, "rerank", False) or config.VERIFY_RERANK,
        )
    except Exception as e:  # one broken case must not lose the rest of a paid batch
        reason = scrub_keys(f"{type(e).__name__}: {e}")
        return BatchCaseResult(
            case_key=case_key, status="failed", reasons=[scrub(reason, secret)],
            seconds=round(time.perf_counter() - started, 3),
        )

    report = run.run_report
    return BatchCaseResult(
        case_key=case_key,
        status=report.status,
        case_id=report.case_id,
        events=report.events,
        llm_calls=report.llm_calls,
        input_tokens=report.input_tokens,
        output_tokens=report.output_tokens,
        cost_usd=report.cost_usd,
        seconds=report.durations.total_seconds,
        reasons=report.partial_reasons,
        output_dir=str(run.out_dir),
    )


def total_cost(results: list[BatchCaseResult]) -> float | None:
    costs = [result.cost_usd for result in results]
    return None if None in costs else sum(costs)


def batch_output_dir(batch_key: str, out: Path | None, run_id: str | None) -> Path:
    if run_id is None:
        return out or DEFAULT_OUTPUT_ROOT / batch_key
    if out is not None:
        raise ValueError("use either --out or --run-id, not both")
    # the id becomes a folder name, so it can't be allowed to climb out of the batch folder
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", run_id):
        raise ValueError(f"--run-id must be a plain name (letters, digits, '.', '_', '-'): {run_id!r}")
    return DEFAULT_OUTPUT_ROOT / batch_key / run_id


def run_batch(args: argparse.Namespace) -> int:
    root = args.cases_root
    started_at = datetime.now(timezone.utc)
    started = time.perf_counter()

    try:
        batch_key = args.batch_key or root.resolve().name
        out_dir = batch_output_dir(batch_key, args.out, args.run_id)
        cases = find_cases(root)
        check_batch_inputs(root, out_dir, cases, args.exclude, args.overwrite)
        client = model_client(args.model, getattr(args, "cache_only", False))
        uses_database = (getattr(args, "via_pinecone", False) or getattr(args, "rag", False)
                         or getattr(args, "verify", False) or config.VERIFY)
        case_store = default_case_store() if uses_database else None
    except START_ERRORS as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    cache = ExtractionCache()
    secret = client.api_key
    results = []
    for number, path in enumerate(cases, start=1):
        result = run_one(path, args, batch_key, out_dir, client, cache, case_store)
        results.append(result)
        print(f"[{number}/{len(cases)}] {result.case_key}: {result.status}, {result.events} events, "
              f"{result.seconds:.1f}s")
        for reason in result.reasons:
            print(f"    {reason}")

    report = BatchReport(
        batch_key=batch_key,
        model=client.model,
        started_at=started_at,
        total_seconds=round(time.perf_counter() - started, 3),
        complete=sum(result.status == "complete" for result in results),
        partial=sum(result.status == "partial" for result in results),
        failed=sum(result.status == "failed" for result in results),
        input_tokens=sum(result.input_tokens for result in results),
        output_tokens=sum(result.output_tokens for result in results),
        cost_usd=total_cost(results),
        cases=results,
    )

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / BATCH_REPORT_FILE).write_text(scrub(report.model_dump_json(indent=2), secret) + "\n", encoding="utf-8")
    except OSError as e:
        print(scrub(f"error: the cases ran, but {BATCH_REPORT_FILE} couldn't be saved: {e}", secret), file=sys.stderr)
        return 3

    cost = "unknown" if report.cost_usd is None else f"${report.cost_usd:.4f}"
    print(f"\n{report.complete} complete, {report.partial} partial, {report.failed} failed; "
          f"{report.input_tokens}/{report.output_tokens} tokens, cost {cost}")
    print(f"saved to: {out_dir}")
    print("A complete case had every document processed. This does not mean its timeline is correct.")

    return 0 if report.complete == len(results) else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "batch":
        return run_batch(args)
    if args.command == "run-stored":
        return run_stored_from_args(args)
    if args.command == "ask":
        return ask_from_args(args)
    return run_from_args(args)


if __name__ == "__main__":
    raise SystemExit(main())
