# AO Project 3: Claim Timeline Pipeline, Sub-Goals

**Goal:** turn a case's messy claim artifacts (adjuster notes, police reports, emails, estimates, payment records) into an evidence-grounded, chronological timeline of significant events, and prove its quality against a human-made ground-truth timeline.

| | |
|---|---|
| Team | Srikar (lead, frontend), Hitesh + Mehrshad (backend), Mint + Yernar (data / validation) |
| Partner | Auto-Owners (Discord contact: Kestrel). Synthetic data only; proof of concept, not integrated with AO systems |
| Budget | $25 (OpenRouter tokens or one month of a paid plan) |
| Stack | Streamlit UI + FastAPI backend; Python package `timeline_pipeline`; LlamaIndex; Pinecone (D1 planned Chroma; the team switched during SG-3); text-embedding-3-small; LLM via OpenRouter; Pydantic; reranker optional; Azure Document Intelligence (Read model) for OCR: **built, off by default** (SG-12, D4) |
| Version | v4.3, 2026-11-30 (SG-14 case Q&A added, issues #28-#33). v4.2, 2026-11-29 (prompt v4, verify run, baseline, zip and CSV uploads, GitHub issues #7-#27). v4.1, 2026-11-29 (same-day milestone merge, Level 3 date repair measured, `backend` → `main` PR, deploy plan flagged as out of date). v4, 2026-11-29 (subgoals grouped into five workstreams, see below). v3, 2026-11-28 (OCR integrated; checkboxes brought up to date with the code, notes in *italics* where the build differs from the plan). v2, 2026-10-25 (updated after Mehrshad's stack review) |

All architecture and pipeline diagrams are in `pipeline_diagram.pdf`. This file is the task list.

## Changes in v4.3

- **SG-14 added: case Q&A.** The question box (#16) now indexes a case again when its documents change, logs every question with its cost, has a command-line version, and has a scoring script. Open: a live check (#28), a reviewed question key (#29), AO's view on scope (#30) and Pinecone capacity (#31). It stays outside the MVP until AO says otherwise.

## Changes in v4.2

Every open item now has a GitHub issue (#7 to #27). The issue number is next to each item below.

- **SG-2 / SG-9:** prompt `extract_v3` is the default again (2026-12-08, #7: on Level 4, v4 lost recall 96% -> 87% because it drops "Photos cataloged"). Prompt `extract_v4` (v3 plus Mint's event-counting rules) stays available with `TIMELINE_PROMPT_VERSION=extract_v4`. On 18 cases, Level 1 precision went from 61% to 66%, and recall stayed at 100%. AO Levels 2-4 are not re-run yet (#7). Warning: v4 says photos are not events, but AO's Level 4 keys list "Photos cataloged" as an inspection in 21 cases (`docs/FAILURE_MODES.md`).
- **SG-4:** a merged event keeps the most detailed summary (35 summaries changed, scores unchanged).
- **SG-5:** the end-to-end `--verify` run on 30 Level 4 cases matches the replay: precision 79% to 86%, F1 86% to 90%, cost $0.0055.
- **SG-7:** pipeline vs full-context baseline on Mint's 5 Level 1 claims: pipeline F1 74%, baseline 89% (GPT-6.1 Sol) and 94% (Claude Opus 5.5). Both find every key event; the pipeline loses on extra events (#21).
- **SG-8 / SG-11:** the UI takes `.zip` uploads and has a "First row of a CSV is column names" box. Docker shares the caches with the host and starts the API with OCR on.
- **SG-9:** packet README files are left out of Mint's test cases (precision 46% to 52-54%).
- **SG-10:** failure-modes draft in `docs/FAILURE_MODES.md` (#26) and demo script in `docs/DEMO.md` (#27).

## Changes in v4.1

- **SG-4:** same-day milestone merge done (inspection / estimate / decision / repair / payment told by two documents on one day). Level 1 precision 57% → 61%, Level 2 86% → 96%, recall unchanged.
- **SG-7:** Level 3 answer keys rebuilt with `--repair-l3-dates` (in a scratch folder, not in `data/v1`): Level 3 F1 22% → 94% on the same run. Replacing the keys waits on AO / Srikar. New item: review the Level 3 label → type mapping.
- **SG-11:** `main` merged into `backend` on `merge-main-into-backend`; PR #6 into `main` is open for review. The deploy item's plan (Community Cloud + Chroma Cloud) no longer fits the app.
- **SG-5:** new item: one end-to-end `--verify` run to confirm the second merge outside a replay.

## Changes in v4

- **Subgoals grouped into five workstreams** (table below): Assembly & verification, Evaluation, Data & QA, Platform + deploy, Reporting, plus Stretch. Every SG section keeps its number; its heading now names its workstream, or says it is closed.
- **Closed (nothing left):** SG-0, SG-1, SG-2, SG-3, SG-6, SG-8. SG-2's long-document item was closed as not needed; its prompt work moved to Data & QA (SG-9).
- **Moved:** the decision on running OCR in the deployed app (was SG-12) is now an SG-11 item.
- **New items:** flag date contradictions automatically and merge duplicates again after verification (SG-4); prompt `extract_v4` without filing-note filler (SG-9); merge `backend` into `main` (SG-11).
- **SG-5 finished** (ablation run 2026-11-29); SG-5 now sits with SG-4.

## Changes in v3

- **OCR is built** (SG-12's first item, D4). Images (JPG/PNG/TIFF/BMP) and the scanned pages of PDFs are read by Azure Document Intelligence's `prebuilt-read` model and become normal `Artifact` text, so extraction, grounding and the UI treat them like any other document. Code: `timeline_pipeline/ingest/ocr.py`, wired into the image and PDF loaders.
- **Off unless `TIMELINE_OCR=1`.** Having the Azure keys in `.env` sends nothing, so no run uses Azure pages by accident.
- **Free tier, $0.** One F0 resource (`westus2`; Azure for Students only allows `westus2`, `northcentralus`, `canadacentral`, `norwayeast`, `denmarkeast`) on the Azure for Students subscription. F0 is never billed: 500 pages a month, first 2 pages of each document, files up to 4 MB. `scripts/setup_azure_ocr.ps1` creates it and writes the endpoint and key to `.env`.
- **The SG-0 `Artifact` contract still holds.** OCR text is cached by file bytes + pages + model (`.cache/ocr/`), so `Artifact.text` and every evidence offset are identical on every run. PDFs send only their scanned pages; typed pages keep their extracted text and aren't billed. Failures become ingestion warnings and the file stays `needs_ocr`, as before.
- **First result:** Level 1 Auto Claim 1's tow receipt (`09_Tow_Receipt.jpg`) was read word for word and produced a grounded tow event that was missing before.

## Changes in v2

- Vector DB decided: Chroma, local during development and Chroma Cloud when deployed (D1). This replaces the Supabase recommendation in v1.
- LlamaIndex is the one framework, covering chunking, indexing, retrieval, and structured output; LangChain is dropped (D8).
- The reranker is optional and is added only if the eval shows it helps (D3, SG-5).
- OCR tool chosen: Azure Document Intelligence, still a stretch goal (D4).
- No FastAPI server for the MVP; Streamlit calls the package directly (D7, still open for team discussion).
- Backend split by side: Mehrshad on ingestion, indexing, and verification; Hitesh on extraction, assembly, and output.
- New SG-0 item: the `Artifact` contract, the one interface between the two backend halves.

---

## MVP definition

The MVP is done when one command (or one button in the UI) takes a case folder and produces a timeline in which every event:

1. is identified and dated, with the event date kept separate from the document date
2. is classified (loss, contact, inspection, estimate, repair, payment, decision, other) and placed in order
3. links to the exact source artifact and excerpt that supports it
4. carries its uncertainty (date basis, confidence, flags) instead of invented facts

and an evaluation script scores that output against the ground-truth timeline.

**Not in MVP:** multi-agent architecture, sophisticated anomaly detection, natural-language Q&A, a polished UI. OCR is not required for the MVP either; it is now built and can be switched on (SG-12).

## Critical path

The shortest route to a demoable MVP is SG-0 → SG-1 → SG-2 → SG-4 → SG-6 → SG-7, with the frontend (SG-8) building against mock JSON in parallel. The vector DB (SG-3) and retrieval verification (SG-5) add trust but are not on the critical path: per-document extraction already covers every document, so a correct timeline does not depend on retrieval. Chroma work can proceed in parallel, but it must not block extraction and assembly. OCR (SG-12) feeds SG-1 and is off the critical path.

```mermaid
flowchart LR
  SG0[SG-0 Contracts] --> SG1[SG-1 Ingestion] --> SG2[SG-2 Extraction] --> SG4[SG-4 Assembly] --> SG6[SG-6 Output + CLI]
  SG0 --> SG9[SG-9 Data + ground truth] --> SG7
  SG0 --> SG8[SG-8 Frontend]
  SG1 --> SG3[SG-3 Index] --> SG5[SG-5 Verification]
  SG4 --> SG5
  SG5 -. optional for MVP .-> SG6
  SG6 --> SG7[SG-7 Eval harness]
  SG6 --> SG8
  SG11[SG-11 Platform + deploy] --> SG8
  SG7 --> SG10[SG-10 QA + failure log]
  SG8 --> SG10 --> SG13[SG-13 Showcase]
  SG12[SG-12 OCR] -. needs_ocr files .-> SG1
```

Critical path: SG-0, SG-1, SG-2, SG-4, SG-6, SG-7.

## Milestones

| # | Milestone | What it proves | Sub-goals | Status |
|---|---|---|---|---|
| M0 | Advanced Checkpoint 1 (Oct 15) | Plan, roles, and stack presented | SG-13 | Done |
| M1 | Contracts frozen | Everyone builds against the same JSON and `Artifact` shape | SG-0 | |
| M2 | Toy pipeline on Level 1 | One case in, `timeline.json` out, from the CLI | SG-1, SG-2, SG-4 (basic), SG-6 | |
| M3 | Deployed UI on real output | A reviewer can click an event and see its evidence | SG-8, SG-11 | |
| M4 | Eval harness live | Metrics per case, level, and model in `results.md` | SG-7 | |
| M5 | Levels 2–4 handled | Referenced, relative, and cross-artifact dates resolve | SG-2, SG-4, SG-9 | |
| M6 | Levels 5–6 handled | Contradictions and gaps are flagged, not hidden | SG-4, SG-5, SG-10 | |
| M7 | Next AO checkpoint: working MVP | End to end on all levels with metrics | All MVP sub-goals | |
| M8 | Showcase / Touchpoint 4 readout | Metrics, failure modes, live demo | SG-10, SG-13 | |

---

## Workstreams (v4)

The open work, grouped so each group has one set of owners and one place to look. The checklists stay in the SG sections below; tick items there.

| Workstream | Combines | Owners | What's left |
|---|---|---|---|
| **Assembly & verification** | SG-4 + SG-5 | Hitesh (Mehrshad reviews SG-5) | Done 2026-11-29: contradiction flagging, the second merge, the same-day milestone merge, the end-to-end `--verify` run. Left: Mehrshad's SG-5 review (#17); contradiction checks for more event types once Level 5 data arrives (#14) |
| **Evaluation** | SG-7 + SG-10's regression item | Hitesh | Baseline comparison done 2026-11-29. Left: prompt v4 on AO Levels 2-4 (#7, needs budget); repaired Level 3 keys once AO confirms (#13); Level 3 label → type mapping (#22); a scoring run (`eval.compare_runs` + `eval.failure_log`) after every significant change |
| **Data & QA** | SG-9 + SG-10 (+ SG-2's prompt work) | Mint, Yernar (prompt: chocomatchaneedsyou) | Finer-grained events decision (#21); Level 5/6 cases (#8); self-made Level 2-4 cases (#25); real OCR samples (#9); confirm the model (#23); review prompt v4 (#24); first-time-reviewer UI test (#10); finish the failure-modes log (#26) and demo cases (#27), both drafted |
| **Platform + deploy** | SG-11 (+ SG-12's OCR-in-deploy decision) | lead + backend | Deploy on Azure Container Apps (#11) with a password (#12); credit limit (#20); OCR on/off in the deployed app (#19); review and merge PR #6 (`backend` into `main`) |
| **Reporting** | SG-13 | everyone | Architecture write-up to AO after Mehrshad confirms 2 reasons (#18); AO sync notes; showcase (demo script drafted in `docs/DEMO.md`) |
| Stretch | SG-12 | later | DOCX picture OCR (#15); question box over a case (#16); confirm/edit/reject; richer gaps; agents; visualisation |
| **Case Q&A** | SG-14 | Hitesh (code), Mint + Yernar (question key), Srikar (AO) | Live check (#28); question key (#29); AO scope decision (#30); Pinecone capacity (#31); code review and commit (#33); follow-ups are stretch (#32) |

Closed, nothing left: SG-0, SG-1, SG-2, SG-3, SG-6, SG-8.

## Sub-goals

**Backend owners** (proposed Oct 25; confirm with the team): **Mehrshad** owns the retrieval side (SG-1 ingestion, SG-3 indexing, SG-5 verification). **Hitesh** owns the timeline side (SG-2 extraction, SG-4 assembly, SG-6 output). The two halves meet at one interface, the `Artifact` defined in SG-0, so both can work in parallel from day one. SG-7 is shared with the data team.

### SG-0 Shared contracts (everyone, do first) · *closed*

Five people building in parallel only works if the data shapes are agreed before anyone writes pipeline code.

- [x] Case layout: one folder or zip per case; `case_id` = folder name; `artifact_id` = file stem, stable across runs *(Built with stable UUIDs instead (`case-…` / `art-…` from batch, case and file path), so ids never depend on file names.)*
- [x] `Artifact` contract between ingestion (Mehrshad) and extraction (Hitesh): ingestion produces each document's full text once, with page boundaries; chunking and extraction both read that same text, so character offsets stored in Chroma and in extracted evidence line up
- [x] Output schema for a timeline event (below), carried in every file as `schema_version`
- [x] Ground-truth format = the same schema minus `confidence`, listing every acceptable source artifact per event
- [x] Event-type taxonomy: one-line definition and one example for each of the eight types, so the prompt, the data team, and the eval all use identical labels
- [x] Flag vocabulary: `contradiction`, `gap`, `ungrounded`, `unverified`, `undated`, `missing_artifact_date`, `merged_duplicate`
- [x] Mock `timeline.json` for one Level 1 case, handed to the frontend

**Done when:** the schema is committed as Pydantic models (`timeline_pipeline/schema.py`), one mock output and one ground-truth file validate against it, and there is a sample `Artifact` for each file type.

Agreed event shape. The five Auto-Owners fields are unchanged; everything else is an addition.

```json
{
  "event_id": "evt_007",
  "event_date": "2026-03-12",
  "date_precision": "day",
  "date_basis": "explicit",
  "date_text": "Date of inspection: 03/12/2026",
  "event_type": "inspection",
  "summary": "Field adjuster inspected the insured vehicle",
  "source": "inspection_report_01",
  "artifact_date": "2026-03-12",
  "source_excerpt": "Date of inspection: 03/12/2026",
  "evidence": [
    {"artifact_id": "inspection_report_01", "excerpt": "Date of inspection: 03/12/2026",
     "page": 1, "char_start": 88, "char_end": 118},
    {"artifact_id": "adjuster_note_03", "excerpt": "Inspection was completed two days ago.",
     "page": 1, "char_start": 412, "char_end": 450}
  ],
  "confidence": 0.98,
  "flags": ["merged_duplicate"],
  "conflicts": []
}
```

| Field | Source | Meaning |
|---|---|---|
| `event_date` | AO spec | ISO date the event happened; `null` when it cannot be established |
| `event_type` | AO spec | One of the eight types |
| `summary` | AO spec | One sentence; no facts that are absent from the evidence |
| `source` | AO spec | Primary `artifact_id` (the strongest supporting artifact) |
| `confidence` | AO spec | 0–1, computed in code (SG-4), not taken from the LLM |
| `event_id` | Added | Stable ID so the UI, eval, and QA logs can refer to one event |
| `date_precision` | Added | `day` / `month` / `year` / `unknown`; "March 2026" is not March 1 |
| `date_basis` | Added (lead's suggestion) | `explicit` / `referenced` / `relative` / `cross_artifact` / `inferred` / `unknown`; maps onto difficulty levels 1–6 |
| `date_text` | Added | Verbatim phrase the date came from, so a reviewer can check the resolution |
| `artifact_date` | Added (lead's suggestion) | Date the primary source document was written |
| `source_excerpt` | Added (lead's suggestion) | Verbatim supporting text from the primary source |
| `evidence` | Added | Every artifact that supports the event, after duplicates are merged |
| `flags` | Added (lead's suggestion) | Tags from the flag vocabulary |
| `conflicts` | Added | For contradictions: which field, the competing values, and which artifacts said what |

### SG-1 Ingestion and normalization (Mehrshad) · *closed*

- [x] Loaders: LlamaIndex readers where they produce clean text (`.pdf`, `.docx`, `.txt` / `.md`); own loaders for `.xlsx` / `.csv` (one artifact per sheet, each row rendered as labelled text such as "Payment Date: 2026-03-20 \| Amount: $8,450") and `.json`, because generic readers flatten these poorly; `.eml` if AO sends email exports *(Built with pypdf, python-docx and our own CSV / XLSX / JSON / EML loaders.)*
- [x] Zip upload expands into one case *(Zips work from the CLI and, since 2026-11-29, the UI uploader too.)*
- [x] Normalize to `Artifact {artifact_id, case_id, filename, mime_type, text, pages, metadata}`, produced once and shared by chunking (SG-3) and extraction (SG-2), with page offsets so excerpts can point to a page
- [x] Detect scanned PDFs (empty text layer) and images, mark them `needs_ocr`, and show that in the UI rather than silently producing zero events. With OCR on (SG-12) these files are read instead; a file OCR couldn't read stays `needs_ocr` with a warning
- [x] Never drop a file silently: unsupported types are listed in the run report
- [x] Unit test per loader, using sample files from each AO format

**Done when:** every Level 1–4 case ingests with zero unexplained skips.

### SG-2 Per-document event extraction (Hitesh; prompt co-owned with the data team) · *closed; prompt work → Data & QA*

- [x] Extraction prompt v1 stored as a versioned file (`prompts/extract_v1.md`); the data team tunes it, backend wires it in *(Now `prompts/extract_v3.md`.)*
- [x] LlamaIndex structured output (`structured_predict` or `as_structured_llm`) with the `ArtifactExtraction` Pydantic schema, through LlamaIndex's OpenRouter LLM integration; confirm the chosen model supports JSON-schema mode; retry once with the validation error on failure, then record `extraction_failed` in the run report *(Built with a JSON-schema prompt and Pydantic validation over OpenRouter directly (no LlamaIndex); retries once with the validation error.)*
- [x] Extract `artifact_date` (when the document was written) separately from event dates
- [x] Return `date_text` verbatim and a `date_basis` for every event
- [x] Resolve relative dates in Python, not in the LLM: the model returns an offset and an anchor ("two days ago" → `-2`, `artifact_date`), and code does the arithmetic. Date math is where LLMs make off-by-one errors, and code is unit-testable
- [x] Capture entities where present: people and roles, amounts, locations
- [x] Verbatim excerpt for every event
- [x] Response cache keyed by hash(artifact text + prompt version + model), so re-runs during development cost nothing
- [x] Long artifacts: split by section with overlap only if one exceeds the model's comfortable context (confirm with AO volumes; likely unnecessary) *(Closed 2026-11-29: not needed, every AO document fits in one call.)*

**Done when:** Level 1 recall and Level 3 relative-date accuracy meet the targets the team sets after the first baseline run (SG-7).

### SG-3 Indexing and vector store (Mehrshad) · *closed*

- [x] Lock in Chroma with the team (D1) *(Changed: Pinecone was chosen instead of Chroma.)*
- [x] Local development on a Chroma `PersistentClient` (on disk); the deployed app on Chroma Cloud through `CloudClient`. Switching is a config change, not a code change *(Replaced by Pinecone (one hosted index for development and deployment).)*
- [x] Connect through LlamaIndex's `ChromaVectorStore` *(Built with LlamaIndex's Pinecone vector store.)*
- [x] Set text-embedding-3-small explicitly in LlamaIndex, and confirm whether OpenRouter serves it or whether to call OpenAI directly (OpenAI's lineup is `-small` and `-large`; there is no "medium"). Anything that queries Chroma outside LlamaIndex must pass the same embedding function; otherwise Chroma silently uses its own default model and searches degrade *(Served through OpenRouter.)*
- [x] Chunk the SG-0 `Artifact` text with LlamaIndex's `SentenceSplitter`: a few hundred tokens with overlap; each chunk stores text plus `{case_id, artifact_id, filename, page, chunk_index, char_start, char_end}`
- [x] Case isolation: a `case_id` metadata filter on every query (or one collection per case), so retrieval can never pull evidence from another case *(One namespace per case, plus a `case_id` filter; a hit from another case raises.)*
- [x] Deterministic chunk IDs built from `artifact_id` + chunk index. LlamaIndex assigns random IDs by default, which would duplicate chunks every time a case is re-indexed
- [x] Store the embedding model name in the collection metadata and refuse to query a collection built with a different model
- [x] Keep the vector store behind one adapter interface so a provider change stays a one-file change

**Done when:** indexing a case twice yields an identical chunk count, and a top-k search for a known phrase returns the right artifact.

### SG-4 Timeline assembly (Hitesh) · *workstream: Assembly & verification*

- [x] Grounding check: each excerpt must be found in its artifact's text (fuzzy match, e.g. rapidfuzz partial ratio ≥ 90); store char offsets and page; failures get `ungrounded` *(Built as an exact match (unique / ambiguous / unmatched), not fuzzy.)*
- [x] Cross-artifact dating (Level 4): events anchored to another event ("three days after the inspection") are dated once the anchor event is dated
- [x] Type sanity rules on top of the LLM's label (a payment should carry an amount, for example); flag mismatches instead of overriding
- [x] Deduplicate across artifacts: same type + compatible date + similar summary → merge, union the evidence, flag `merged_duplicate` *(Identical restatements merge; reworded ones from different documents merge too since 2026-11-28.)*
- [x] Contradictions: merged events that disagree on date or amount keep every value in `conflicts` and get `contradiction`; never silently pick one
- [x] Undated events are kept, flagged `undated`, and placed in a separate undated bucket rather than guessed into the order
- [x] Ordering: `event_date`, then precision (day before month), then `artifact_date`, then artifact order *(Last tie-break is event_id, which keeps the order stable.)*
- [x] Confidence computed in code from date basis, grounding, corroboration, and contradiction (formula in `pipeline_diagram.pdf`). LLM self-reported confidence is poorly calibrated
- [x] Basic gap rules (Level 6), e.g. a payment with no estimate, a document referenced but not present
- [x] Flag date contradictions automatically *(Done 2026-11-29, `assembly/conflicting.py`: loss dates 1-7 days apart and same-day payment/estimate amounts that share nothing are merged with both values in conflicts. No false alarm on the 75 AO cases; dev Level 5 "contradictions caught" 0% → 67%. Other types (e.g. two inspections days apart) aren't checked: wording can't tell them from two real events.)*
- [x] Merge duplicates again after verification *(Done 2026-11-29: each event verification dates joins the one same-type, same-day event from another document. On the saved runs it merged 30 copies; Level 4 precision 79% → 86%, F1 86% → 90%, recall unchanged. Only runs with `--verify`.)*
- [x] Merge same-day loss events from different documents *(Done 2026-11-29: a claim has one loss, so they merge however they're worded. 10 groups on the saved runs, each matching an answer key with one loss that day; Level 1 precision 53% → 57%, nothing else changed. Many of Level 1's remaining extra events are finer-grained events (citations, single calls, rental pickup) the data team's keys leave out; decide whether they belong.)*
- [x] Merge same-day inspection / estimate / decision / repair / payment events from different documents *(Done 2026-11-29, `merge_same_day_milestones`: one event told twice, e.g. "Payment was issued." next to "A repair payment of $3,786.70 was issued to Northside Collision", too different for the duplicate finder. Same safeguards as the loss merge plus a shared person, and a decision about a payment never merges with another kind of decision. 48 groups on the saved runs; Level 1 precision 57% → 61%, Level 2 86% → 96%, recall unchanged everywhere. Level 1 still has 105 extra events, mostly finer-grained other/contact events (EMS transport, tows, calls) the keys leave out: a question for the data team, not more merging.)*

**Done when:** a case with a duplicated event yields one merged event with two evidence links, and seeded Level 5 conflicts carry `contradiction` with both values.

### SG-5 Retrieval verification (Mehrshad) · *workstream: Assembly & verification*

- [x] For each event that is contradictory, ungrounded, or below a confidence threshold: query Chroma for the top k (about 8) chunks inside the case, and ask the LLM to verify using only those chunks *(Built 2026-11-29 with Pinecone: `--verify`, `timeline_pipeline/verification/`, threshold 0.5, top 8; off by default.)*
- [x] Verifier returns `supported`, `corrected`, or `unsupported`, with the excerpt and chunk ID it relied on *(The excerpt must be found verbatim in the cited passage, or the answer counts as unsupported.)*
- [x] A correction keeps the original value in `conflicts`; `unsupported` sets `unverified` and lowers confidence; nothing is deleted
- [x] Reranker is optional: once there is a working baseline, try `rerank-2.5-lite` (top 20 → 5) and keep it only if the eval improves. It is Voyage AI's model; confirm whether it is billed through OpenRouter or the Voyage API *(Built 2026-11-29: `--verify --rerank`, top 20 → 5. Voyage rerank-2.5-lite is billed through OpenRouter as `mongodb/rerank-2.5-lite`.)*
- [x] Ablation: run the eval with verification off, on, and on with the reranker *(Run 2026-11-29 on 81 cases (Levels 2-4 + dev Levels 5-6), $0.86 in total; `runs/eval/compare_ocr_on_vs_verify_on_vs_verify_rerank.md`. Scores unchanged in all three: verification never adds or removes events. 78 doubtful events checked, 0 failures. It filled in 30 missing dates, all 21 checkable ones right; "supported" mostly confirms filler that is in the text but isn't a claim event. The reranker cost under $0.01 and changed 4 verdicts. Keep both off by default; next: merge duplicates again after verification so newly dated copies join their originals.)*
- [x] One end-to-end `--verify` run to confirm the second merge in a real run (so far measured on a replay) *(Done 2026-11-29 on the 30 AO Level 4 cases: precision 79% → 86%, F1 86% → 90%, the same as the replay; 61 events checked, 0 failed; $0.0055.)*
- [ ] Code review by Mehrshad (#17) *(A pre-review found no bugs and 2 small points, listed in the issue.)*

**Done when:** the eval report shows verification's measured effect, with and without the reranker.

### SG-6 Output, CLI, and run report (Hitesh) · *closed*

- [x] Package entry point `run_case(case_path) -> Timeline`, imported directly by Streamlit. No FastAPI server for the MVP (D7); `run_case()` is the function an endpoint would wrap if one is ever needed *(A FastAPI backend wraps it too (D7 changed).)*
- [x] CLI: `python -m timeline_pipeline run <case_dir>` and `python -m timeline_pipeline batch <cases_root>` for evaluation runs
- [x] Write `timeline.json` and `timeline.jsonl` (one event per line)
- [x] Run report: model, prompt version, schema version, token usage and cost, skipped files, durations

**Done when:** the frontend renders a real run with no code changes from the mock.

### SG-7 Evaluation harness (Hitesh + Mehrshad, with the data team) · *workstream: Evaluation*

- [x] One-to-one event matching between prediction and ground truth (type, date distance, summary similarity) using Hungarian assignment (`scipy.optimize.linear_sum_assignment`) *(Hungarian assignment since 2026-11-29.)*
- [x] Metrics: event precision / recall / F1; date accuracy (exact and within one day); ordering (Kendall tau on matched events); classification accuracy; evidence-link accuracy; contradiction and gap flag recall; hallucination rate *(Contradiction and gap recall added 2026-11-29; they show "-" until a case has flagged answer-key events.)*
- [x] Break results down by case, level, line of business, model, and prompt version *(`eval.compare_runs` adds line of business and prompt version / model.)*
- [x] Baseline: the full-context single-prompt approach, scored by the same eval, to show where the pipeline gains or loses events *(Partly: full-context replies from several LLMs are scored (`eval.make_report`), but not side by side with pipeline runs on the same cases.)* *(Mint's Level 1 results are this baseline on 5 claims; next, score the pipeline on the same 5 claims.)* *(Done 2026-11-29: on the same 5 claims the pipeline scores F1 74% (recall 100%, precision 59%), the baseline 89% (GPT-6.1 Sol) and 94% (Claude Opus 5.5). The gap is extra events the keys leave out (#21).)*
- [x] Generate the `results.md` the lead asked for: test case (type, number, level), model, accuracy, winning model *(`eval.make_report` writes RESULTS.md; `eval.compare_runs` compares pipeline runs.)*
- [x] Keep every run's output and metrics so regressions are visible *(2026-11-29: the 25 new cases (Mint's 15 + Level 3 packets 20-29) ran with OCR for $1.08, all complete. First Level 1 scores against Mint's keys: recall 100%, date 100%, precision 57% after the loss merge. All 106 cases re-assembled with today's pipeline ($0): run id `today`.)*
- [ ] Level 3 answer keys with real dates (#13) *(Measured 2026-11-29: `eval.import_ao_packets --repair-l3-dates` rebuilds all 178 events of the 25 AO Level 3 cases (80 from anchor + relative expression, 98 from the source's "occurred on" sentence, none left undated). Spot-checked by hand on packet 6; no document has two "occurred on" sentences. Scored against the repaired keys, run `today` goes from F1 22% to 94% on Level 3 (recall 100%, precision 90%, date 100%). Write them into `data/v1` once AO or Srikar confirms.)*
- [ ] Review the Level 3 label → type mapping (#22) *(With repaired dates, 21 of 24 type mismatches are the pipeline saying `other` where `LABEL_TO_TYPE` says repair / decision / inspection / estimate, e.g. "tow service" → repair, "liability review" → decision. Decide with the data team which side is right.)*

**Done when:** one command scores every case and writes `results.md`.

### SG-8 Frontend (Srikar) · *closed*

- [x] Upload a case (zip or files) and trigger processing, with progress shown *(Files or a zip in the UI; a spinner while it runs. CSV header box added 2026-11-29.)*
- [x] Timeline view: chronological tiles with date, type, summary, confidence
- [x] Evidence view: click an event to see its source artifact with the excerpt highlighted (the most important screen)
- [x] Explicit and inferred dates visually distinct (badge from `date_basis`, styling for low confidence)
- [x] Filters: event type, source artifact, confidence range, flags *(Flag filter added 2026-11-29.)*
- [x] Contradiction and gap flags shown with both conflicting values
- [x] Undated bucket
- [x] Download JSON / JSONL
- [x] Build against mock JSON until SG-6 lands

**Done when:** a first-time reviewer can verify any event's source in two clicks.

### SG-9 Synthetic data and ground truth (Mint, Yernar) · *workstream: Data & QA*

- [x] Review all 20 Level 1 cases
- [x] Run Level 1 cases through several LLMs (Gemini, ChatGPT, Claude, a local model, a low-cost frontier model); outputs were consistent
- [ ] About 5 self-made cases each at Levels 2–4 (#25), using Level 1 as the style reference *(Found on the `data` branch 2026-11-29: Mint's 5 harder cases (`level_1/test_cases/L1test-MINT-01…05`) are 2 at Level 2, 2 at Level 3, 1 at Level 4, with answer keys; now in `backend`. About 10 more to reach 5 per level.)*
- [x] Ingest AO's Level 2–4 sets (about 15–20 each across auto, property, and other lines) when they arrive; follow up by email if late *(Levels 2–4 are in `reference/test_data/` and `data/v1/` (Level 3's answer key has a date problem; see AGENTS.md).)* *(Level 3 Packets 20-29 added 2026-11-29 from Mint's `data` branch: Level 3 now has 25 cases.)*
- [ ] Level 5 (conflicting) and Level 6 (incomplete) cases (#8), seeding duplicates, relative dates, ambiguous references, contradictions, missing info, and irrelevant details *(3 + 3 developer-made cases in `data/v1/level_5_dev` and `level_6_dev` (traps in `data/generated/TRAPS.md`); AO's Levels 5–6 still to come.)*
- [ ] Format variety: standardized forms, terse field notes, Excel, PDF-style text, and images (now readable with OCR)
- [ ] Human-written ground truth for every case in the SG-0 format, with each case's seeded traps listed *(Mint's hand-written keys for Level 1 Auto Claims 1-10 and her 5 test cases are now in `backend` (`reference/test_data/level_1/answer_keys/`).)*
- [x] Version the dataset (`data/v1`, `data/v2`, ...) so metrics stay comparable *(`data/v1`.)*
- [ ] Confirm the primary model (#23) (and the reranker, if SG-5 shows it helps) *(Mint's Level 1 comparison (`level_1/results/results.md`, 5 claims, prompt p3): Claude Opus 5.5 F1 94% at $0.088 per claim vs GPT-6.1 Sol 89% at $0.043. The pipeline currently runs GPT-6.1 Sol.)*
- [x] Prompt `extract_v4` that skips filing-note filler ("Documentation received and filed") *(Done 2026-11-29: Mint's draft merged with v3, now the default; review in #24, Levels 2-4 test in #7.)* *(Moved from SG-2 in v4; owner chocomatchaneedsyou. The filler rule hides these today; re-extracting costs money.)*

**Done when:** every level has cases whose ground truth validates against the schema.

### SG-10 Testing and QA (Mint, Yernar) · *workstream: Data & QA (regression runs: Evaluation)*

- [x] Run every case and level through the pipeline; log failures by category: missed event, wrong date, wrong type, hallucinated event, broken evidence link, bad duplicate merge, missed contradiction, missed gap *(`eval.failure_log <run_id>` counts every category per level; run it after each evaluation.)*
- [ ] Confirm seeded contradictions and gaps are flagged (#8)
- [ ] Keep a failure-modes and known-limitations log for the Touchpoint 4 readout (#26) *(Draft: `docs/FAILURE_MODES.md`.)*
- [ ] Test the frontend end to end: evidence links resolve, uncertainty is visible, the timeline reads well to a first-time reviewer (#10)
- [ ] Regression run after every significant change *(Unit tests on every push (CI); scoring with `eval.compare_runs` + `eval.failure_log` after model or prompt changes.)*
- [ ] Choose and stage the demo cases (#27) *(Draft: `docs/DEMO.md`, three cases staged in `runs/demo/showcase/`.)*

**Done when:** a failure-mode summary exists with counts per category per level.

### SG-11 Platform, cost, and deployment (backend + lead) · *workstream: Platform + deploy*

- [x] Repo with the package layout in `pipeline_diagram.pdf`, `pyproject.toml`, pinned dependencies, README
- [x] Secrets (OpenRouter key, OpenAI key if embeddings go direct, Chroma Cloud API key, Azure Document Intelligence endpoint + key) in environment variables / `st.secrets`, never committed; ship a `.env.example`
- [ ] Deploy the Streamlit app (#11) (Community Cloud is free), since the checkpoints expect something deployed; it talks to Chroma Cloud because the host's disk does not persist *(Plan out of date: the app is now a FastAPI service plus a Streamlit UI, and the API saves cases to a `storage/` volume (`compose.yaml`); vectors are in Pinecone. Community Cloud can't host the API or keep that disk, so pick a host that runs both services with persistent storage.)* *(Recommended 2026-11-29: Azure Container Apps.)*
- [ ] Password gate on the deployed app (#12): a public URL with the OpenRouter key behind it can burn the $25 quickly
- [ ] Cost guardrails (#20): credit limit on the OpenRouter key, development on a cheaper model, final runs on the chosen model, response cache on. OCR stays off (`TIMELINE_OCR=0`) unless a run needs it; the Azure resource is on the free F0 tier, which can't be billed *(Partly: response and OCR caches are on and OCR is opt-in; check the OpenRouter credit limit. About $2.25 of the key's $17.50 was left at the end of 2026-11-29.)*
- [ ] Decide whether the deployed app runs with OCR on (#19) (free tier quota is shared by everyone using it) *(Moved from SG-12 in v4.)*
- [ ] Merge `backend` into `main` *(New in v4: the branches have split; a dry run shows 103 conflicting files, 28 of them code or docs. Do it on a separate branch with a PR.)* *(2026-11-29: `main` merged into `backend` on `merge-main-into-backend` (104 conflicts resolved: Pinecone kept over the BM25 retriever, XLSX/JSON/EML loaders left deferred, the API-client UI kept, duplicate AO data folders dropped); all tests pass. PR #6 into `main` is open for Srikar's review.)*
- [x] Unit tests for loaders, date resolver, grounding check, dedupe, and schema validation, run in CI (GitHub Actions) *(`.github/workflows/tests.yml` runs all tests on every push and pull request.)*

**Done when:** a fresh clone plus one command processes a case, and the deployed URL works behind a password.

### SG-12 Stretch (only after M7) · *stretch*

- [x] **OCR with Azure Document Intelligence (D4): route `needs_ocr` files through it and feed the text back into SG-1 as a normal `Artifact`.** Built 2026-11-28 (`timeline_pipeline/ingest/ocr.py`):
  - images and the scanned pages of PDFs are read with `prebuilt-read`; typed PDF pages are never sent
  - off unless `TIMELINE_OCR=1`; free F0 resource set up with `scripts/setup_azure_ocr.ps1`
  - results cached by file bytes + pages + model, so the `Artifact` text and evidence offsets never change between runs
  - failures and pages the free tier didn't read (it reads only the first 2 pages of a document) become warnings and stay `needs_ocr`
  - 24 unit tests with a fake client; verified on Level 1 Auto Claim 1's tow receipt (read word for word, tow event now in the timeline)
- [ ] OCR follow-ups:
  - [x] Eval run with OCR on for Levels 2–4 *(Done 2026-11-29, all 116 images read: recall Level 2 89% → 100%, Level 3 13% → 20%, Level 4 90% → 96%; F1 86% → 94%, 12% → 18%, 83% → 86%. Azure rated all 116 images 0% handwritten.)*
  - [x] Test on harder inputs: a scanned multi-page PDF, a phone photo, handwriting (the reason D4 chose Azure) *(Tested 2026-11-28 on a scanned 3-page PDF, a simulated phone photo and handwriting fonts: all read 100%. No real handwriting in the test data yet.)*
  - [x] Show OCR'd text as OCR'd in the UI (artifacts carry `metadata["ocr"]`), since it can contain misreads *(Sources read by OCR are labelled in the sidebar, with the handwritten share.)*
  - [ ] Pictures inside Word documents are not OCR'd yet (#15)
- [ ] Chat Q&A over the timeline and files, with citations to artifact and page (#16)
- [ ] Human confirm / edit / reject workflow that keeps provenance
- [ ] Richer gap detection and cross-document reasoning
- [ ] Specialized agents compared against the simple baseline
- [ ] Enhanced visualization

### SG-13 Reporting and presentations (everyone) · *workstream: Reporting*

- [x] Advanced Checkpoint 1 slides (Oct 15)
- [ ] Architecture and stack decision write-up: harness vs standalone site vs extension, plus the stack choices, with reasons (AO asked for this explicitly; draft in `pipeline_diagram.pdf` section 12) *(Draft 2026-11-29: `docs/ARCHITECTURE.md`; team to review before it goes to AO (#18).)*
- [ ] Notes from the biweekly AO syncs (Wednesdays 8:30 AM)
- [ ] Showcase: metrics, failure modes, live demo plus a backup video

### SG-14 Case Q&A (backend + data team) · *stretch, outside the MVP until AO says otherwise*

A reviewer asks a question about one claim. The app searches that claim's documents in Pinecone, gives the model only those passages (`prompts/answer_v1.md`), and shows the answer only when its quote is in the cited passage word for word. One model call per question, about $0.005. It builds on the question box (#16).

- [x] Question box in the case view and `POST /cases/{id}/ask` *(Built 2026-11-29, #16.)*
- [x] Index a case again whenever its documents change *(Built 2026-11-30: `CaseRecord.indexed_fingerprint`. Before, a case was indexed only the first time, so new uploads weren't searched. Not committed yet, #33.)*
- [x] Log every question with its answer, model and cost *(Built 2026-11-30: `storage/<case_id>/questions.jsonl`, `GET /cases/{id}/questions`, shown under the question box. Not committed yet, #33.)*
- [x] Command line: `python -m timeline_pipeline ask <case_id> "<question>"` for a case stored in Pinecone alone *(Built 2026-11-30. Not committed yet, #33.)*
- [x] Scoring: `eval/score_answers.py` (correct / wrong / declined / missed) *(Built 2026-11-30, with a 6-question example key. Not committed yet, #33.)*
- [ ] Live check with real questions (#28) *(About $0.03 for the example key.)*
- [ ] A reviewed question key: about 20 questions over 3-4 cases, with about 4 that the documents can't answer (#29, data team)
- [ ] Ask AO whether they want question answering, and in what form (#30, Srikar)
- [ ] Check that Pinecone's free tier holds every case the app indexes (#31, Mehrshad)
- [ ] Stretch: follow-up questions, and answers that use the timeline's events (#32)

---

## Requirements traceability

| Requirement | Sub-goals | Verified by |
|---|---|---|
| Identify events | SG-2 | Event precision / recall (SG-7) |
| Extract and date events | SG-2, SG-4 | Date accuracy |
| Event date vs document date | SG-2 | `artifact_date` field; Level 2–3 cases |
| Classify events | SG-2, SG-4 | Classification accuracy |
| Order events | SG-4 | Kendall tau |
| Link each event to source evidence | SG-1, SG-2, SG-4, SG-8 | Evidence-link accuracy, grounding check, UI test |
| Represent uncertainty, don't invent facts | SG-4, SG-5, SG-8 | `date_basis`, flags, confidence; Level 5–6 flag recall; hallucination rate |
| Evaluate against ground truth | SG-7, SG-9 | `results.md` |
| Handle format variety | SG-1, SG-9, SG-12 (OCR for images and scans) | Loader tests per format; OCR tests; recall on image-cited events |
| Explain the architecture choice | SG-13 | AO readout |
| Something deployed | SG-11 | Live URL |

## Decisions

| # | Decision | Status | Choice | Why |
|---|---|---|---|---|
| D1 | Vector DB | Decided | Chroma: local `PersistentClient` in development, Chroma Cloud when deployed | The same code runs locally and in the cloud, and LlamaIndex's Chroma integration is mature (Mehrshad's proposal; replaces v1's Supabase recommendation) |
| D2 | LLM | Open | Via OpenRouter; model chosen on Level 4–6 eval results | Level 1 is too easy to separate models. Top-tier models cost several times more per token, so develop on a cheaper model with the cache on and spend the budget on final eval runs |
| D3 | Embedding and reranker | Embedding decided; reranker optional | text-embedding-3-small; `rerank-2.5-lite` only if the eval shows a gain | Fewer moving parts until a baseline exists to measure against |
| D4 | OCR | **Decided; built, off by default** | Azure Document Intelligence, `prebuilt-read`, free F0 tier (`westus2`) on Azure for Students | Strong on handwriting. Billed per page on paid tiers; F0 is free (500 pages a month, first 2 pages per document), so it costs nothing. Opt-in with `TIMELINE_OCR=1` so no run spends quota by accident |
| D5 | Interface | Recommended | Standalone Streamlit app plus a CLI harness, both importing one Python package | The CLI serves batch evaluation, the app serves reviewers, and an extension has no host to extend because the tool isn't integrated into AO systems |
| D6 | Extraction strategy | Decided | Per-document extraction; retrieval only to verify doubtful events; full-context prompt as the benchmark | Reading every document guarantees nothing is skipped; retrieval-only extraction can silently miss documents. With small cases, full-context may score as well as the pipeline, and the eval decides |
| D7 | API layer | Open (Mehrshad proposed FastAPI) | Recommended: no FastAPI for the MVP; Streamlit calls `run_case()` directly | Streamlit is already Python. FastAPI would need a second host (Streamlit Community Cloud runs only Streamlit apps), its own secrets, and background jobs, because processing a case can take minutes. Revisit if the frontend moves off Streamlit |
| D8 | Framework | Decided | LlamaIndex only | One framework for chunking, indexing, retrieval, and structured output, instead of two abstractions over the same LLM calls |

## Assumptions

- The backend split above (Mehrshad: retrieval side; Hitesh: timeline side) still needs the team's confirmation.
- One case = one zip or folder from AO.
- Cases stay small enough that each artifact fits in a single LLM call.
