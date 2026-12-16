# Project Status and To-Do

Snapshot: 2026-11-08, branch `backend`. Owners come from `sub_goals.md`. The checkboxes in `sub_goals.md` are stale, so this file is checked against the code.

## 1. What has been done

| Area | SG | Owner | Status | Evidence in repo | Caveat |
|---|---|---|---|---|---|
| Shared contracts (artifact, case, timeline, ground truth, taxonomy, flags, stable IDs) | SG-0 | Everyone | Done | `timeline_pipeline/schema.py`, `config.py` | Mock `timeline.json` exists only for the Auto Claim 1 fixture |
| Ingestion: TXT/MD, PDF, DOCX, CSV, XLSX, JSON, EML, images; zip and folder cases; ingestion report | SG-1 | Mehrshad | Done | `timeline_pipeline/ingest/` | Images are `needs_ocr` placeholders; OCR is SG-12 |
| Per-document extraction: versioned prompt, LLM client, cache, relative-date math, validation retry, report | SG-2 | Hitesh | Built and unit-tested (64 tests); quality not measured | `timeline_pipeline/extraction/`, `prompts/extract_v1.md` | No live model call yet, so JSON-schema support is unconfirmed; excerpts are not grounding-checked |
| Extraction scoring against AO ground truth (per artifact, not a full harness) | SG-7 (partial) | Hitesh | Written, uncommitted until this push | `eval/extraction_check.py`, `tests/test_extraction_check.py` | Needs an API key and model to produce numbers |
| Prompt iterations v2 and v3 | SG-2 | Hitesh + data team | Drafted, uncommitted until this push | `prompts/extract_v2.md`, `prompts/extract_v3.md` | Not yet compared against v1 |
| Hybrid retriever (BM25 + embeddings + rerank, in memory) | SG-3 (partial) | Mehrshad | Built, not wired in | `timeline_pipeline/retrieval/` | No Chroma; `/rerank` request shape never tested live |
| AO ground-truth importer (Levels 2-4) | SG-9 | Data team | Done | `eval/import_ao_packets.py`, `data/v1/` | 75 cases: L2 = 30, L3 = 15, L4 = 30; L3 dates are verbatim and known wrong |
| Backend storage API (create case, upload, read) | SG-6 / SG-11 | Backend | Done as an adapter | `backend/` | The UI does not use it |
| Streamlit UI: home grid, timeline tiles, evidence expander, type and source filters, JSON/JSONL view | SG-8 | Srikar | Partly done | `frontend/` | Renders demo timelines; uploads show only the ingestion report |
| Level 1 review across several LLMs | SG-9 | Data team | Done | `sub_goals.md` | n/a |
| Test suite | SG-10 | All | Done for existing code | `tests/` (about 212 tests) | No CI |

## 2. What is left to do

| # | Task | SG | Suggested owner | Depends on | Priority |
|---|---|---|---|---|---|
| 1 | Get an `OPENROUTER_API_KEY` and pick `TIMELINE_EXTRACTION_MODEL`; confirm it supports JSON-schema output | SG-2 | Hitesh + lead | Key and model slug | Blocker |
| 2 | Run `eval.extraction_check` on `data/v1` and compare prompts v1, v2, v3 | SG-2 / SG-7 | Hitesh + data team | Task 1 | High |
| 3 | Decide whether to land the repaired Level 3 dates (`--repair-l3-dates`) | SG-9 | Data team | Decision | High |
| 4 | Obtain the missing Level 3 packets (1-5, 20-29, batches A, E, F) and any Levels 5-6 | SG-9 | Mint, Yernar | AO delivery | Medium |
| 5 | Add ground truth for Level 1 (22 cases currently unscorable) | SG-9 | Mint, Yernar | None | Medium |
| 6 | Write Level 5 (conflicting) and Level 6 (incomplete) cases with ground truth | SG-9 | Mint, Yernar | None | Medium |
| 7 | Timeline assembly: grounding check, cross-artifact dating, dedupe, contradictions, undated bucket, ordering, computed confidence, gap rules | SG-4 | Hitesh | Task 2 | High (critical path) |
| 8 | Chroma index (local and cloud), deterministic chunk IDs, case isolation, embedding-model guard | SG-3 | Mehrshad | Retriever (done) | High |
| 9 | Retrieval verification: supported / corrected / unsupported | SG-5 | Mehrshad | Tasks 7, 8 | Medium |
| 10 | `run_case()`, CLI (`run`, `batch`), `timeline.json`/`.jsonl` writer, run report | SG-6 | Hitesh | Task 7 | High |
| 11 | Full evaluation harness: Hungarian matching, P/R/F1, date and order metrics, per-level breakdown, baseline, `results.md` | SG-7 | Hitesh + Mehrshad | Tasks 7, 10 | High |
| 12 | Frontend: wire uploads to `run_case()`, click-to-highlight evidence, confidence and flag filters, conflict display, undated bucket | SG-8 | Srikar | Task 10 | Medium |
| 13 | Failure-mode log, end-to-end UI test, regression runs, demo case selection | SG-10 | Mint, Yernar | Task 11 | Medium |
| 14 | Cost tracking, deployment, README with pinned dependencies | SG-11 | Backend + lead | Task 10 | Low |
| 15 | OCR for scanned PDFs and images (14 Level 3 dates need it) | SG-12 | Stretch | After MVP | Low |
| 16 | Tick the stale SG-0 and SG-1 boxes in `sub_goals.md` | Docs | Anyone | None | Low |

## 3. What other people can pick up now (no dependency on the API key)

| Person | Task | Task # above |
|---|---|---|
| Mehrshad | Chroma indexing adapter and case isolation | 8 |
| Srikar | Confidence and flag filters, conflict rendering, undated bucket in the UI | 12 |
| Mint, Yernar | Level 1 ground truth, Level 5-6 cases, chase missing Level 3 packets | 4, 5, 6 |
| Data team | Decide on the Level 3 date repair | 3 |
| Anyone | Update the stale checkboxes | 16 |
