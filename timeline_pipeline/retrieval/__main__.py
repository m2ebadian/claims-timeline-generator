# SG-3 demo command line.
#
#   python -m timeline_pipeline.retrieval index  <case> [--has-header] [--exclude NAME]
#   python -m timeline_pipeline.retrieval search <case> "<question>" [--has-header] [--exclude NAME]
#
# Both ingest the case the same way (stable ids from --batch-key + the folder name),
# so search knows the case's namespace and can check every hit's offsets.
# exit codes: 0 ok, 1 failed, 2 bad input

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from timeline_pipeline.ingest import cases as ingest_cases
from timeline_pipeline.run_case import case_name, resolve_case_keys, scrub
from timeline_pipeline.retrieval import search as retrieval
from timeline_pipeline.retrieval.case_store import PineconeCaseStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m timeline_pipeline.retrieval",
                                     description="Index and search one claim case in Pinecone.")
    commands = parser.add_subparsers(dest="command", required=True)

    index = commands.add_parser("index", help="chunk, embed and store one case")
    add_case_options(index)

    index_all = commands.add_parser("index-all", help="store every case folder or .zip inside a folder")
    index_all.add_argument("cases_root", type=Path, help="folder holding the cases (e.g. data/v1/level_2_packet_a)")
    index_all.add_argument("--batch-key", help="batch name, used for stable ids (default: the folder's name, "
                                               "same as `python -m timeline_pipeline batch`)")
    index_all.add_argument("--has-header", action="store_true", help="row 1 of every CSV holds the column names")
    index_all.add_argument("--exclude", action="append", default=[], metavar="NAME",
                           help="file to leave out of every case that has it (repeatable)")

    search = commands.add_parser("search", help="search one case")
    add_case_options(search)
    search.add_argument("query", help="question to search for")
    search.add_argument("--top-k", type=int, default=5)
    search.add_argument("--json", action="store_true", help="print the hits as JSON")
    return parser


def add_case_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("case", type=Path, help="case folder or .zip")
    command.add_argument("--batch-key", help="batch name, used for stable ids (default: local)")
    command.add_argument("--case-key", help="case name, used for stable ids (default: the folder or zip name)")
    command.add_argument("--has-header", action="store_true", help="row 1 of every CSV holds the column names")
    command.add_argument("--exclude", action="append", default=[], metavar="NAME",
                         help="file inside the case to leave out (repeatable)")


def load_case(args):
    if args.case.is_dir():
        missing = [name for name in args.exclude if not (args.case / name).is_file()]
        if missing:
            raise ValueError(f"--exclude matched no file in the case: {missing}")

    batch_key, case_key = resolve_case_keys(args.case, args.batch_key, args.case_key)
    case, _report = ingest_cases.ingest_case(
        args.case, batch_key=batch_key, case_key=case_key,
        has_header=True if args.has_header else None, exclude=set(args.exclude),
    )
    return case


def run_index(args) -> int:
    case = load_case(args)
    # chunks plus the per-artifact manifests, so `python -m timeline_pipeline run-stored <case_id>`
    # can rebuild the whole case from Pinecone later
    result = PineconeCaseStore().save(case)

    print(f"case_id:   {result.case_id}")
    print(f"namespace: {result.namespace}")
    print(f"indexed {result.chunks} chunks from {len(result.indexed_artifacts)} artifacts, "
          f"removed {result.removed_stale} stale chunks")
    for artifact in result.indexed_artifacts:
        print(f"  {artifact.filename}  ({artifact.artifact_id})")
    for artifact in result.skipped_artifacts:
        print(f"  skipped {artifact.filename}: no readable text (needs_ocr={artifact.needs_ocr})")
    return 0


def run_index_all(args) -> int:
    # same case discovery and ids as the pipeline's batch command, so run-stored finds them
    from timeline_pipeline.__main__ import excludes_in_case, find_cases

    root = args.cases_root
    batch_key = args.batch_key or root.resolve().name
    cases = find_cases(root)
    store = PineconeCaseStore()
    rows, failed = [], 0
    for number, path in enumerate(cases, start=1):
        case_key = case_name(path)
        try:
            case, _report = ingest_cases.ingest_case(
                path, batch_key=batch_key, case_key=case_key, has_header=True if args.has_header else None,
                exclude=set(excludes_in_case(path, args.exclude)),
            )
            result = store.save(case)
        except Exception as e:  # keep going: one bad case must not stop the rest
            failed += 1
            message = f"{type(e).__name__}: {e}"
            for secret in (os.getenv("PINECONE_API_KEY", ""), os.getenv("OPENROUTER_API_KEY", "")):
                message = scrub(message, secret)
            rows.append({"case_key": case_key, "status": "failed", "error": message})
            print(f"[{number}/{len(cases)}] {case_key}: FAILED {message}")
            continue
        rows.append({"case_key": case_key, "status": "indexed", "case_id": case.case_id, "chunks": result.chunks,
                     "artifacts": len(case.artifacts), "skipped_no_text": len(result.skipped_artifacts)})
        print(f"[{number}/{len(cases)}] {case_key}: {case.case_id}  {result.chunks} chunks, "
              f"{len(case.artifacts)} documents ({len(result.skipped_artifacts)} without text)")

    report_path = Path("runs") / "pinecone" / f"{batch_key}_index.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps({"batch_key": batch_key, "cases": rows}, indent=2) + "\n", encoding="utf-8")
    print(f"\n{len(cases) - failed} indexed, {failed} failed; case ids saved to {report_path}")
    print("build a timeline from Pinecone: python -m timeline_pipeline run-stored <case_id> --rag")
    return 1 if failed else 0


def run_search(args) -> int:
    if not args.query.strip():
        raise ValueError("search needs a question")
    if args.top_k < 1:
        raise ValueError("--top-k has to be at least 1")

    case = load_case(args)
    pinecone_index = retrieval.open_pinecone_index()
    store = retrieval.pinecone_store(pinecone_index, case.case_id)
    hits = retrieval.search_case(case.case_id, args.query, store, retrieval.make_embed_model(), top_k=args.top_k)

    if args.json:
        rows = [asdict(hit) | {"offsets_verified": retrieval.verify_hit(hit, case)} for hit in hits]
        print(json.dumps({"case_id": case.case_id, "query": args.query, "hits": rows}, indent=2))
        return 0

    print(f"case_id: {case.case_id}")
    print(f"query:   {args.query}")
    if not hits:
        print("no hits (if the case was just indexed, Pinecone may need a few seconds)")
    for rank, hit in enumerate(hits, start=1):
        verified = "yes" if retrieval.verify_hit(hit, case) else "NO"
        pages = f", pages {hit.page_start}-{hit.page_end}" if hit.page_start else ""
        print(f"\n#{rank}  score {hit.score:.4f}  {hit.filename}  ({hit.artifact_id})")
        print(f"    chars {hit.char_start}-{hit.char_end}{pages}, offsets reproduce passage: {verified}")
        for line in hit.text.splitlines():
            print(f"    | {line}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    secrets = [os.getenv("PINECONE_API_KEY", ""), os.getenv("OPENROUTER_API_KEY", "")]

    try:
        commands = {"index": run_index, "index-all": run_index_all, "search": run_search}
        return commands[args.command](args)
    except (ingest_cases.CaseInputError, retrieval.RetrievalError, ValueError,
            FileNotFoundError, NotADirectoryError) as e:
        code, message = 2, f"error: {e}"
    except Exception as e:  # network / API errors; never print the keys
        code, message = 1, f"error: {type(e).__name__}: {e}"

    for secret in secrets:
        message = scrub(message, secret)
    print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
