# Runs one case end to end and saves everything needed to check the output afterward.
#
# From code: run_case(path) returns the Timeline, process_case(path) also returns the case
# and reports. Import them from this module; `python -m timeline_pipeline` is the normal CLI.
#
# exit codes:
# 0 every document was processed and the output was saved
# 1 partial output was saved
# 2 stopped before any model call (bad input, output files in the way, or no API key)
# 3 processing ran but saving failed, so API charges may have happened and output may be incomplete

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from timeline_pipeline import config
from timeline_pipeline.assembly import assemble_timeline
from timeline_pipeline.assembly.timeline import AssembledTimeline
from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import CacheOnlyClient, ExtractionError, LLMClient, OpenRouterClient
from timeline_pipeline.extraction.extract import ExtractionRun, extract_case
from timeline_pipeline.ingest.cases import GROUND_TRUTH_FILENAME, CaseInputError, ingest_case
from timeline_pipeline.ingest.report import IngestionReport
from timeline_pipeline.retrieval.errors import RetrievalError
from timeline_pipeline.run_report import Durations, FileNotProcessed, RunReport, UsageMeter
from timeline_pipeline.schema import Case, Flag, Timeline

CASE_FILE = "case.json"
INGESTION_FILE = "ingestion_report.json"
EXTRACTION_FILE = "extraction.json"
TIMELINE_FILE = "timeline.json"
TIMELINE_JSONL_FILE = "timeline.jsonl"
REPORT_FILE = "assembly_report.json"
RUN_REPORT_FILE = "run_report.json"
OUTPUT_FILES = (
    CASE_FILE, INGESTION_FILE, EXTRACTION_FILE, TIMELINE_FILE, TIMELINE_JSONL_FILE, REPORT_FILE, RUN_REPORT_FILE,
)

DEFAULT_BATCH_KEY = "local"
DEFAULT_OUTPUT_ROOT = Path("runs") / "output"
STORED_BATCH_KEY = "pinecone"  # output folder for runs of a case that is only in Pinecone
# all raised before any extraction call. With --via-pinecone a RetrievalError can come after
# the (cheap) embedding calls that indexing makes, but always before extraction starts.
START_ERRORS = (CaseInputError, ExtractionError, RetrievalError, ValueError, OSError)


class CaseStore:
    """What the pipeline needs from the remote database (retrieval.case_store.PineconeCaseStore)."""

    def save(self, case: Case): ...

    def load(self, case_id: str) -> Case: ...

    def search(self, case_id: str, query: str, top_k: int) -> list: ...  # RAG only

    def drop(self, case_id: str) -> list[str]: ...  # deleting a case (backend only)


def default_case_store() -> CaseStore:
    # imported here so a local run never loads LlamaIndex or Pinecone
    from timeline_pipeline.retrieval.case_store import PineconeCaseStore

    return PineconeCaseStore()


class OutputSaveError(Exception):
    """The model calls already happened, but the output couldn't be saved."""


@dataclass(frozen=True)
class PreparedCase:
    case: Case
    ingestion: IngestionReport
    client: LLMClient
    cache: ExtractionCache
    excludes: list[str]
    out_dir: Path | None
    overwrite: bool
    started_at: datetime
    ingestion_seconds: float
    text_source: str = "files"  # "pinecone": read back from the database; "pinecone_rag": search results only
    database_seconds: float = 0.0
    extraction_case: Case | None = None  # RAG: the retrieved passages extraction reads (None = the full case)
    retrieval: dict | None = None  # RAG: queries and retrieved passages, saved in the run report
    no_passages: tuple[str, ...] = ()  # RAG: artifact ids nothing was retrieved from
    verify_search: Callable[[str, int], list] | None = None  # SG-5: searches this case; None = no verification
    verify_reranker: object | None = None  # SG-5 optional reranker (--rerank); None = plain search order
    verify_skipped: str | None = None  # SG-5 was asked for but couldn't start (why); the run is partial
    progress: Callable[[int, int, str], None] | None = None  # extraction progress (backend background runs)


@dataclass(frozen=True)
class CaseRun:
    case: Case
    ingestion: IngestionReport
    extraction_run: ExtractionRun
    assembled: AssembledTimeline
    run_report: RunReport
    partial_reasons: list[str]
    summary: str  # safe to show: the API key has been removed
    out_dir: Path | None

    @property
    def timeline(self) -> Timeline:
        return self.assembled.timeline


def add_cache_only_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cache-only", action="store_true",
                        help="$0 replay: use only saved model answers (.cache/extraction); a document "
                             "with no saved answer is not sent to the model and the run is partial. "
                             "No OPENROUTER_API_KEY needed")


def add_output_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--model", help="OpenRouter model slug (default: TIMELINE_EXTRACTION_MODEL)")
    parser.add_argument("--has-header", action="store_true", help="first CSV row is a header")
    parser.add_argument("--exclude", action="append", default=[],
                        help="exact path inside the case to leave out, can be repeated")
    parser.add_argument("--overwrite", action="store_true", help="replace existing output files")
    parser.add_argument("--via-pinecone", action="store_true",
                        help="store the case in Pinecone, read it back, and extract from the database copy "
                             "(needs PINECONE_API_KEY)")
    add_cache_only_option(parser)
    add_rag_options(parser)


def add_rag_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--rag", action="store_true",
                        help="RAG: the model reads only passages returned by Pinecone searches "
                             "(one per event type); implies --via-pinecone")
    parser.add_argument("--top-k", type=int, default=8, help="passages per RAG search (default 8)")
    parser.add_argument("--verify", action="store_true",
                        help="SG-5: check doubtful events against passages searched in Pinecone (one model "
                             "call each; needs PINECONE_API_KEY). Also TIMELINE_VERIFY=1")
    parser.add_argument("--rerank", action="store_true",
                        help="with --verify: search 20 passages and keep the reranker's best 5 "
                             "(TIMELINE_RERANK_MODEL, e.g. mongodb/rerank-2.5-lite). Also TIMELINE_VERIFY_RERANK=1")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m timeline_pipeline.run_case",
        description="Ingest, extract and assemble one case, and save every report.",
    )
    parser.add_argument("case", type=Path, help="case folder or .zip")
    parser.add_argument("--batch-key", required=True, help="batch name, used for stable ids")
    parser.add_argument("--case-key", required=True, help="case name, used for stable ids")
    parser.add_argument("--out", type=Path, required=True, help="folder for the output files")
    parser.add_argument("--strip-folder", help="exact wrapper folder to remove from zip paths")
    add_output_options(parser)
    return parser


def case_name(case_path: Path) -> str:
    # the same name for a folder and its zip, so both give the same ids
    case_path = Path(case_path)
    return case_path.stem if case_path.suffix.lower() == ".zip" else case_path.resolve().name


def resolve_case_keys(case_path: Path, batch_key: str | None, case_key: str | None) -> tuple[str, str]:
    return batch_key or DEFAULT_BATCH_KEY, case_key or case_name(case_path)


def default_output_dir(batch_key: str, case_key: str) -> Path:
    return DEFAULT_OUTPUT_ROOT / batch_key / case_key


def check_outputs(out_dir: Path, overwrite: bool) -> None:
    if out_dir.exists() and not out_dir.is_dir():
        raise NotADirectoryError(f"{out_dir} is not a folder")

    if overwrite:
        return

    existing = [str(out_dir / name) for name in OUTPUT_FILES if (out_dir / name).exists()]
    if existing:
        raise FileExistsError(f"already exists (use --overwrite to replace): {', '.join(existing)}")


def check_out_is_outside_case(case_path: Path, out_dir: Path) -> None:
    # otherwise the next run would read our own output as claim documents
    if case_path.is_dir() and out_dir.resolve().is_relative_to(case_path.resolve()):
        raise ValueError("--out can't be inside the case folder")


def check_case_input(case: Case, ingestion: IngestionReport, excludes: list[str]) -> None:
    warned_keys = {warning.source_key for warning in ingestion.warnings}
    unmatched = [key for key in excludes if key not in warned_keys]
    if unmatched:
        raise ValueError(f"--exclude matched no file in the case: {unmatched}")

    if not case.artifacts:
        raise ValueError("the case has no documents that could be loaded")


def extraction_json(case: Case, extraction_run: ExtractionRun) -> str:
    extractions = {}
    for artifact_id, extraction in extraction_run.extractions.items():
        extractions[artifact_id] = extraction.model_dump(mode="json")

    return json.dumps({
        "case_id": case.case_id,
        "report": extraction_run.report.model_dump(mode="json"),
        "extractions": extractions,
    }, indent=2, ensure_ascii=False)


def scrub(text: str, secret: str) -> str:
    # an API error could echo the key back, and those errors get saved and printed
    if secret:
        return text.replace(secret, "[redacted]")
    return text


def partial_reasons(ingestion: IngestionReport, extraction_run: ExtractionRun, excludes: list[str],
                    no_passages: Iterable[str] = (), verify_skipped: str | None = None) -> list[str]:
    no_passages = list(no_passages)
    reasons = []

    if ingestion.failed:
        reasons.append(f"{len(ingestion.failed)} files failed to load")

    if ingestion.incomplete_coverage:
        reasons.append(f"{len(ingestion.incomplete_coverage)} documents have incomplete text")

    # leaving out ground truth is correct behaviour, it doesn't make the run partial
    other_warnings = [
        item for item in ingestion.warnings
        if item.source_key not in excludes and item.filename != GROUND_TRUTH_FILENAME
    ]
    if other_warnings:
        reasons.append(f"{len(other_warnings)} ingestion warning{'' if len(other_warnings) == 1 else 's'}")

    if no_passages:
        reasons.append(f"{len(no_passages)} documents had no passage retrieved (RAG)")

    failed = extraction_run.report.of_status("failed")
    if failed:
        reasons.append(f"{len(failed)} documents failed extraction")

    skipped = extraction_run.report.of_status("skipped")
    if skipped:
        reasons.append(f"{len(skipped)} documents skipped by extraction")

    if verify_skipped:
        reasons.append(f"verification skipped: {verify_skipped}")

    return reasons


def run_summary(ingestion, extraction_run, assembled, reasons: list[str], out_dir: Path,
                verification=None) -> str:
    timeline = assembled.timeline
    report = assembled.report
    ungrounded = [event for event in timeline.events if Flag.UNGROUNDED in event.flags]

    lines = [extraction_run.report.summary()]
    for item in ingestion.failed:
        lines.append(f"  load failed  {item.filename}: {item.reason}")
    for item in ingestion.warnings:
        lines.append(f"  warning  {item.filename}: {item.message}")

    lines += [
        "",
        f"ingestion failures: {len(ingestion.failed)}",
        f"extraction failures: {len(extraction_run.report.of_status('failed'))}",
        f"extraction skips: {len(extraction_run.report.of_status('skipped'))}",
        f"final events: {len(timeline.events)}",
        f"ungrounded events: {len(ungrounded)}",
        f"unresolved dates: {len(report.unresolved_dates)}",
        *([f"verified: {verification.events_checked} checked ({verification.supported} supported, "
           f"{verification.corrected} corrected, {verification.unsupported} unsupported), "
           f"{verification.failed} failed"] if verification is not None else []),
        f"saved to: {out_dir}",
        "",
    ]

    if reasons:
        lines.append("PARTIAL OUTPUT: " + "; ".join(reasons))
    else:
        lines.append("All documents were processed. This does not mean the timeline is correct.")

    return "\n".join(lines)


def write_outputs(out_dir: Path, texts: dict[str, str], secret: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        # an empty timeline.jsonl has to stay empty, a lone newline is a blank record
        ending = "\n" if text else ""
        (out_dir / name).write_text(scrub(text, secret) + ending, encoding="utf-8")


def timeline_jsonl(timeline: Timeline) -> str:
    return "\n".join(event.model_dump_json() for event in timeline.events)


def files_not_processed(ingestion: IngestionReport, extraction_run: ExtractionRun) -> list[FileNotProcessed]:
    source_keys = {item.artifact_id: item.source_key for item in ingestion.loaded}

    files = [
        FileNotProcessed(filename=item.filename, source_key=item.source_key, stage="ingestion",
                         status="failed", reason=item.reason)
        for item in ingestion.failed
    ]
    for status in ("failed", "skipped"):
        files += [
            FileNotProcessed(filename=item.filename, source_key=source_keys.get(item.artifact_id),
                             stage="extraction", status=status, reason=item.error)
            for item in extraction_run.report.of_status(status)
        ]
    return files


def build_run_report(prepared: PreparedCase, extraction_run: ExtractionRun, timeline: Timeline, meter: UsageMeter,
                     reasons: list[str], extraction_seconds: float, assembly_seconds: float,
                     verification=None, verification_seconds: float = 0.0) -> RunReport:
    extraction = extraction_run.report
    return RunReport(
        case_id=prepared.case.case_id,
        started_at=prepared.started_at,
        model=extraction.model,
        prompt_version=extraction.prompt_version,
        text_source=prepared.text_source,
        retrieval=prepared.retrieval,
        verification=verification.model_dump(mode="json") if verification is not None else None,
        status="partial" if reasons else "complete",
        partial_reasons=reasons,
        documents_loaded=len(prepared.case.artifacts),
        documents_extracted=len(extraction.of_status("extracted")),
        documents_cached=len(extraction.of_status("cached")),
        events=len(timeline.events),
        llm_calls=meter.calls,
        input_tokens=meter.input_tokens,
        output_tokens=meter.output_tokens,
        cost_usd=meter.cost_usd,
        durations=Durations(
            ingestion_seconds=round(prepared.ingestion_seconds, 3),
            extraction_seconds=round(extraction_seconds, 3),
            assembly_seconds=round(assembly_seconds, 3),
            database_seconds=round(prepared.database_seconds, 3),
            verification_seconds=round(verification_seconds, 3),
            total_seconds=round(prepared.ingestion_seconds + prepared.database_seconds
                                + extraction_seconds + assembly_seconds + verification_seconds, 3),
        ),
        files_not_processed=files_not_processed(prepared.ingestion, extraction_run) + [
            FileNotProcessed(filename=artifact.filename, source_key=artifact.source_key, stage="extraction",
                             status="skipped", reason="RAG: no passage of this document was retrieved")
            for artifact in prepared.case.artifacts if artifact.artifact_id in prepared.no_passages
        ],
        ingestion_warnings=prepared.ingestion.warnings,
    )


def save_failed_message(out_dir: Path, error: OSError) -> str:
    return (
        f"error: saving failed after processing already happened: {error}\n"
        "Extraction already ran, so API charges may have occurred.\n"
        f"The output in {out_dir} may be missing or incomplete, don't rely on it.\n"
        "A rerun reuses responses that were cached, but any that weren't can be charged again."
    )


def prepare_case(case_path: str | Path, *, batch_key: str | None = None, case_key: str | None = None,
                 out_dir: str | Path | None = None, model: str | None = None, has_header: bool | None = None,
                 exclude: Iterable[str] = (), strip_folder: str | None = None, overwrite: bool = False,
                 client: LLMClient | None = None, cache: ExtractionCache | None = None,
                 via_pinecone: bool = False, case_store: CaseStore | None = None,
                 rag: bool = False, top_k: int = 8, verify: bool = config.VERIFY,
                 rerank: bool = config.VERIFY_RERANK, reranker=None,
                 cache_only: bool = False) -> PreparedCase:
    # everything that can go wrong before money is spent.
    # cache_only: never call a model; documents with no saved answer fail (a $0 replay).
    # verify (SG-5): after assembly, check doubtful events against passages searched in Pinecone;
    # the case is indexed first if this run doesn't already store it.
    # via_pinecone (or passing a case_store): save the ingested case to the remote database, read
    # it back, and extract from what came back, so the timeline is built from database records.
    # rag: also search the database once per event type, and extract only from what was found.
    started_at = datetime.now(timezone.utc)
    case_path = Path(case_path)
    out_dir = Path(out_dir) if out_dir is not None else None
    excludes = list(exclude)

    if out_dir is not None:
        check_outputs(out_dir, overwrite)
        check_out_is_outside_case(case_path, out_dir)

    batch_key, case_key = resolve_case_keys(case_path, batch_key, case_key)
    started = time.perf_counter()
    case, ingestion = ingest_case(
        case_path,
        batch_key=batch_key,
        case_key=case_key,
        has_header=has_header,
        strip_folder=strip_folder,
        exclude=set(excludes),
    )
    ingestion_seconds = time.perf_counter() - started
    check_case_input(case, ingestion, excludes)
    # the model client is checked first, so a missing key fails before anything is indexed
    client = client if client is not None else model_client(model, cache_only)

    database = {}
    store = case_store
    if rag or via_pinecone or (case_store is not None and not verify):
        store = case_store if case_store is not None else default_case_store()
        database = use_database(store, case, save=True, rag=rag, top_k=top_k)
    case = database.pop("case", case)
    if verify:
        store = store if store is not None else default_case_store()
        if not database:  # not stored by this run yet: index it so it can be searched
            started = time.perf_counter()
            from_store(store.save, case)
            database["database_seconds"] = time.perf_counter() - started
        database["verify_search"] = searcher(store, case.case_id)
        if rerank:
            database["verify_reranker"] = make_reranker(reranker)

    return PreparedCase(
        case=case,
        ingestion=ingestion,
        client=client,
        cache=cache if cache is not None else ExtractionCache(),
        excludes=excludes,
        out_dir=out_dir,
        overwrite=overwrite,
        started_at=started_at,
        ingestion_seconds=ingestion_seconds,
        **database,
    )


def searcher(store: CaseStore, case_id: str) -> Callable[[str, int], list]:
    return lambda query, top_k: store.search(case_id, query, top_k)


def use_database(store: CaseStore, case_or_id: Case | str, *, save: bool, rag: bool, top_k: int) -> dict:
    # save (or just load) the case in the remote database, and for RAG, run the searches.
    # Returns PreparedCase fields. Everything here happens before any extraction call.
    if top_k < 1:
        raise ValueError("--top-k has to be at least 1")
    started = time.perf_counter()
    if save:
        case = round_trip(store, case_or_id)
    else:
        case = from_store(store.load, case_or_id)

    fields = {"case": case, "text_source": "pinecone"}
    if rag:
        from timeline_pipeline.retrieval.rag import build_rag_context

        context = from_store(
            build_rag_context, case, lambda query, k: store.search(case.case_id, query, k), None, top_k,
        )
        fields.update(text_source="pinecone_rag", extraction_case=context.view, retrieval=context.log(),
                      no_passages=tuple(context.artifacts_without_passages))
    fields["database_seconds"] = time.perf_counter() - started
    return fields


def from_store(action, *args):
    # network and API errors from Pinecone/OpenRouter become RetrievalError, so callers
    # report them like any other start error instead of crashing with a traceback
    try:
        return action(*args)
    except RetrievalError:
        raise
    except Exception as e:
        raise RetrievalError(scrub_keys(f"{type(e).__name__}: {e}")) from e


def round_trip(store: CaseStore, case: Case) -> Case:
    # the database copy must be the ingested case exactly, or evidence offsets would drift
    from_store(store.save, case)
    stored = from_store(store.load, case.case_id)
    if stored != case:
        raise RetrievalError(f"case {case.case_id} read back from the database differs from the ingested case")
    return stored


def ingestion_from_stored(case: Case) -> IngestionReport:
    # a stored case has no files to report on; list what the database held
    report = IngestionReport(case_id=case.case_id)
    for artifact in case.artifacts:
        report.add_artifact(artifact)
    return report


def prepare_stored_case(case_id: str, *, out_dir: str | Path | None = None, model: str | None = None,
                        overwrite: bool = False, client: LLMClient | None = None,
                        cache: ExtractionCache | None = None, case_store: CaseStore | None = None,
                        rag: bool = False, top_k: int = 8, verify: bool = config.VERIFY,
                        rerank: bool = config.VERIFY_RERANK, reranker=None,
                        cache_only: bool = False) -> PreparedCase:
    """Prepare a case that is already in the remote database, using only what the database holds."""
    started_at = datetime.now(timezone.utc)
    out_dir = Path(out_dir) if out_dir is not None else None
    if out_dir is not None:
        check_outputs(out_dir, overwrite)

    client = client if client is not None else model_client(model, cache_only)
    store = case_store if case_store is not None else default_case_store()
    database = use_database(store, case_id, save=False, rag=rag, top_k=top_k)
    case = database.pop("case")
    if verify:
        database["verify_search"] = searcher(store, case.case_id)
        if rerank:
            database["verify_reranker"] = make_reranker(reranker)
    ingestion = ingestion_from_stored(case)
    check_case_input(case, ingestion, [])

    return PreparedCase(
        case=case,
        ingestion=ingestion,
        client=client,
        cache=cache if cache is not None else ExtractionCache(),
        excludes=[],
        out_dir=out_dir,
        overwrite=overwrite,
        started_at=started_at,
        ingestion_seconds=0.0,
        **database,
    )


def execute_case(prepared: PreparedCase) -> CaseRun:
    case, ingestion = prepared.case, prepared.ingestion
    secret = getattr(prepared.client, "api_key", "")
    meter = UsageMeter(prepared.client)

    started = time.perf_counter()
    # RAG reads only the retrieved passages; assembly always grounds against the full text
    extraction_run = extract_case(prepared.extraction_case or case, meter, prepared.cache,
                                  progress=prepared.progress)
    extraction_seconds = time.perf_counter() - started

    started = time.perf_counter()
    assembled = assemble_timeline(case, extraction_run, auto_links=config.AUTO_ANCHOR_LINKS,
                                  fold_undated_events=config.FOLD_UNDATED,
                                  merge_restated_events=config.MERGE_RESTATEMENTS,
                                  set_aside_repeated_boilerplate=config.SET_ASIDE_BOILERPLATE,
                                  flag_contradictions=config.FLAG_CONTRADICTIONS,
                                  check_unconfirmed=config.CHECK_UNCONFIRMED)
    assembly_seconds = time.perf_counter() - started

    verification, verification_seconds = None, 0.0
    if prepared.verify_search is not None:
        started = time.perf_counter()
        assembled, verification = verify_timeline(case, assembled, prepared.verify_search, meter, prepared.cache,
                                                  prepared.verify_reranker)
        verification_seconds = time.perf_counter() - started

    reasons = partial_reasons(ingestion, extraction_run, prepared.excludes, prepared.no_passages,
                              prepared.verify_skipped)
    run_report = build_run_report(
        prepared, extraction_run, assembled.timeline, meter, reasons, extraction_seconds, assembly_seconds,
        verification, verification_seconds,
    )

    if prepared.out_dir is not None:
        texts = {
            CASE_FILE: case.model_dump_json(indent=2),
            INGESTION_FILE: ingestion.model_dump_json(indent=2),
            EXTRACTION_FILE: extraction_json(case, extraction_run),
            TIMELINE_FILE: assembled.timeline.model_dump_json(indent=2),
            TIMELINE_JSONL_FILE: timeline_jsonl(assembled.timeline),
            REPORT_FILE: assembled.report.model_dump_json(indent=2),
            RUN_REPORT_FILE: run_report.model_dump_json(indent=2),
        }
        try:
            # checked again because the model calls can take a while. a rerun is free from the cache
            check_outputs(prepared.out_dir, prepared.overwrite)
            write_outputs(prepared.out_dir, texts, secret)
        except OSError as e:
            raise OutputSaveError(scrub(save_failed_message(prepared.out_dir, e), secret)) from e

    summary = run_summary(ingestion, extraction_run, assembled, reasons, prepared.out_dir or "(not saved)",
                          verification)
    return CaseRun(
        case=case,
        ingestion=ingestion,
        extraction_run=extraction_run,
        assembled=assembled,
        run_report=run_report,
        partial_reasons=reasons,
        summary=scrub(summary, secret),
        out_dir=prepared.out_dir,
    )


def process_case(case_path: str | Path, **options) -> CaseRun:
    """Run one case and return everything it produced. Takes the options of prepare_case."""
    return execute_case(prepare_case(case_path, **options))


def run_case(case_path: str | Path, **options) -> Timeline:
    """Run one case and return its timeline. Nothing is saved unless out_dir is passed."""
    return process_case(case_path, **options).timeline


def run_from_args(args: argparse.Namespace) -> int:
    has_header = True if args.has_header else None
    out_dir = args.out or default_output_dir(*resolve_case_keys(args.case, args.batch_key, args.case_key))

    try:
        prepared = prepare_case(
            args.case, batch_key=args.batch_key, case_key=args.case_key, out_dir=out_dir, model=args.model,
            has_header=has_header, exclude=args.exclude, strip_folder=args.strip_folder, overwrite=args.overwrite,
            via_pinecone=getattr(args, "via_pinecone", False),
            rag=getattr(args, "rag", False), top_k=getattr(args, "top_k", 8),
            verify=getattr(args, "verify", False) or config.VERIFY,
            rerank=getattr(args, "rerank", False) or config.VERIFY_RERANK,
            cache_only=getattr(args, "cache_only", False),
        )
    except START_ERRORS as e:
        print(scrub_keys(f"error: {e}"), file=sys.stderr)
        return 2

    return finish(prepared)


def model_client(model: str | None = None, cache_only: bool = False) -> LLMClient:
    """The client a CLI run uses: OpenRouter, or with cache_only one that never calls a model."""
    return CacheOnlyClient(model=model) if cache_only else OpenRouterClient(model=model)


def scrub_keys(text: str) -> str:
    for name in ("OPENROUTER_API_KEY", "PINECONE_API_KEY"):
        text = scrub(text, os.getenv(name, ""))
    return text


def make_reranker(reranker=None):
    # built before any model call, so a missing TIMELINE_RERANK_MODEL stops the run for free
    if reranker is not None:
        return reranker
    from timeline_pipeline.retrieval.rerank import OpenRouterReranker

    return OpenRouterReranker()


def verify_timeline(case: Case, assembled: AssembledTimeline, search, client, cache, reranker=None):
    # SG-5 after assembly; imported here so runs without --verify never load it
    from timeline_pipeline.assembly.timeline import event_sort_key
    from timeline_pipeline.verification import verify_events

    if reranker is not None:
        events, report = verify_events(case, list(assembled.timeline.events), search, client, cache,
                                       top_k=config.VERIFY_RERANK_TOP_K, reranker=reranker)
    else:
        events, report = verify_events(case, list(assembled.timeline.events), search, client, cache)
    events.sort(key=event_sort_key)  # a corrected date can move an event
    # copies merged after verification: their candidates now belong to the event that was kept
    links = {link.event_id: link for link in assembled.report.event_links}
    for merged in report.merged_after_verification:
        kept, gone = links.get(merged.event_id), links.pop(merged.merged_event_id, None)
        if kept is not None and gone is not None:
            links[merged.event_id] = kept.model_copy(update={
                "candidate_indexes": sorted(set(kept.candidate_indexes) | set(gone.candidate_indexes))})
    assembly_report = assembled.report.model_copy(update={
        "event_links": [links[e.event_id] for e in events if e.event_id in links]})
    return AssembledTimeline(assembled.timeline.model_copy(update={"events": events}), assembly_report), report


def finish(prepared: PreparedCase) -> int:
    try:
        run = execute_case(prepared)
    except OutputSaveError as e:
        print(e, file=sys.stderr)
        return 3

    print(run.summary)
    return 1 if run.partial_reasons else 0


def run_stored_from_args(args: argparse.Namespace) -> int:
    out_dir = args.out or default_output_dir(STORED_BATCH_KEY, args.case_id)
    try:
        prepared = prepare_stored_case(args.case_id, out_dir=out_dir, model=args.model, overwrite=args.overwrite,
                                       rag=args.rag, top_k=args.top_k,
                                       verify=getattr(args, "verify", False) or config.VERIFY,
                                       rerank=getattr(args, "rerank", False) or config.VERIFY_RERANK,
                                       cache_only=getattr(args, "cache_only", False))
    except START_ERRORS as e:
        print(scrub_keys(f"error: {e}"), file=sys.stderr)
        return 2
    return finish(prepared)


def main(argv: list[str] | None = None) -> int:
    return run_from_args(build_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
