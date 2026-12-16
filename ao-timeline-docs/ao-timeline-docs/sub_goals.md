# AO Project 3: Claim Timeline Pipeline, Sub-Goals

**Goal:** turn a case's messy claim artifacts (adjuster notes, police reports, emails, estimates, payment records) into an evidence-grounded, chronological timeline of significant events, and prove its quality against a human-made ground-truth timeline.

| | |
|---|---|
| Team | Srikar (lead, frontend), Hitesh + Mehrshad (backend), Mint + Yernar (data / validation) |
| Partner | Auto-Owners (Discord contact: @Kestrel). Synthetic data only; proof of concept, not integrated with AO systems |
| Budget | $25 (OpenRouter tokens or one month of a paid plan) |
| Stack | Streamlit UI; Python package `timeline_pipeline`; LlamaIndex; Chroma (local in development, Chroma Cloud when deployed); text-embedding-3-small; LLM via OpenRouter; Pydantic; reranker optional; Azure Document Intelligence for OCR (stretch) |
| Version | v2, 2026-10-25 (updated after Mehrshad's stack review) |

All architecture and pipeline diagrams are in `pipeline_diagram.md`. This file is the task list.

### Changes in v2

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

**Not in MVP:** OCR, multi-agent architecture, sophisticated anomaly detection, natural-language Q&A, a polished UI.

## Critical path

The shortest route to a demoable MVP is SG-0 → SG-1 → SG-2 → SG-4 → SG-6 → SG-7, with the frontend (SG-8) building against mock JSON in parallel. The vector DB (SG-3) and retrieval verification (SG-5) add trust but are not on the critical path: per-document extraction already covers every document, so a correct timeline does not depend on retrieval. Chroma work can proceed in parallel, but it must not block extraction and assembly.

![Critical path](diagrams/sg-01-critical-path.png)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart LR
    SG0["SG-0 Contracts"] --> SG1["SG-1 Ingestion"]
    SG0 --> SG8["SG-8 Frontend"]
    SG0 --> SG9["SG-9 Data + ground truth"]
    SG1 --> SG2["SG-2 Extraction"]
    SG1 --> SG3["SG-3 Index"]
    SG2 --> SG4["SG-4 Assembly"]
    SG4 --> SG6["SG-6 Output + CLI"]
    SG3 --> SG5["SG-5 Verification"]
    SG4 --> SG5
    SG5 -.->|"optional for MVP"| SG6
    SG6 --> SG7["SG-7 Eval harness"]
    SG9 --> SG7
    SG6 --> SG8
    SG11["SG-11 Platform + deploy"] --> SG8
    SG7 --> SG10["SG-10 QA + failure log"]
    SG8 --> SG10
    SG10 --> SG13["SG-13 Showcase"]
    classDef critical stroke:#c2410c,stroke-width:3px
    class SG0,SG1,SG2,SG4,SG6,SG7 critical
```

</details>

Thick orange borders mark the critical path.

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

## Sub-goals

**Backend owners** (proposed Oct 25; confirm with the team): **Mehrshad** owns the retrieval side (SG-1 ingestion, SG-3 indexing, SG-5 verification). **Hitesh** owns the timeline side (SG-2 extraction, SG-4 assembly, SG-6 output). The two halves meet at one interface, the `Artifact` defined in SG-0, so both can work in parallel from day one. SG-7 is shared with the data team.

### SG-0 Shared contracts (everyone, do first)

Five people building in parallel only works if the data shapes are agreed before anyone writes pipeline code.

- [ ] Case layout: one folder or zip per case; `case_id` = folder name; `artifact_id` = file stem, stable across runs
- [ ] `Artifact` contract between ingestion (Mehrshad) and extraction (Hitesh): ingestion produces each document's full text once, with page boundaries; chunking and extraction both read that same text, so character offsets stored in Chroma and in extracted evidence line up
- [ ] Output schema for a timeline event (below), carried in every file as `schema_version`
- [ ] Ground-truth format = the same schema minus `confidence`, listing every acceptable source artifact per event
- [ ] Event-type taxonomy: one-line definition and one example for each of the eight types, so the prompt, the data team, and the eval all use identical labels
- [ ] Flag vocabulary: `contradiction`, `gap`, `ungrounded`, `unverified`, `undated`, `missing_artifact_date`, `merged_duplicate`
- [ ] Mock `timeline.json` for one Level 1 case, handed to the frontend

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
    {
      "artifact_id": "inspection_report_01",
      "excerpt": "Date of inspection: 03/12/2026",
      "page": 1,
      "char_start": 88,
      "char_end": 118
    },
    {
      "artifact_id": "adjuster_note_03",
      "excerpt": "Inspection was completed two days ago.",
      "page": 1,
      "char_start": 412,
      "char_end": 450
    }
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

### SG-1 Ingestion and normalization (Mehrshad)

- [ ] Loaders: LlamaIndex readers where they produce clean text (`.pdf`, `.docx`, `.txt`/`.md`); own loaders for `.xlsx`/`.csv` (one artifact per sheet, each row rendered as labelled text such as "Payment Date: 2026-03-20 | Amount: $8,450") and `.json`, because generic readers flatten these poorly; `.eml` if AO sends email exports
- [ ] Zip upload expands into one case
- [ ] Normalize to `Artifact {artifact_id, case_id, filename, mime_type, text, pages, metadata}`, produced once and shared by chunking (SG-3) and extraction (SG-2), with page offsets so excerpts can point to a page
- [ ] Detect scanned PDFs (empty text layer), mark them `needs_ocr`, and show that in the UI rather than silently producing zero events (OCR itself is SG-12)
- [ ] Never drop a file silently: unsupported types are listed in the run report
- [ ] Unit test per loader, using sample files from each AO format

**Done when:** every Level 1–4 case ingests with zero unexplained skips.

### SG-2 Per-document event extraction (Hitesh; prompt co-owned with the data team)

- [ ] Extraction prompt v1 stored as a versioned file (`prompts/extract_v1.md`); the data team tunes it, backend wires it in
- [ ] LlamaIndex structured output (`structured_predict` or `as_structured_llm`) with the `ArtifactExtraction` Pydantic schema, through LlamaIndex's OpenRouter LLM integration; confirm the chosen model supports JSON-schema mode; retry once with the validation error on failure, then record `extraction_failed` in the run report
- [ ] Extract `artifact_date` (when the document was written) separately from event dates
- [ ] Return `date_text` verbatim and a `date_basis` for every event
- [ ] Resolve relative dates in Python, not in the LLM: the model returns an offset and an anchor ("two days ago" → `-2`, `artifact_date`), and code does the arithmetic. Date math is where LLMs make off-by-one errors, and code is unit-testable
- [ ] Capture entities where present: people and roles, amounts, locations
- [ ] Verbatim excerpt for every event
- [ ] Response cache keyed by hash(artifact text + prompt version + model), so re-runs during development cost nothing
- [ ] Long artifacts: split by section with overlap only if one exceeds the model's comfortable context (confirm with AO volumes; likely unnecessary)

**Done when:** Level 1 recall and Level 3 relative-date accuracy meet the targets the team sets after the first baseline run (SG-7).

### SG-3 Indexing and vector store (Mehrshad)

- [ ] Lock in Chroma with the team (D1)
- [ ] Local development on a Chroma `PersistentClient` (on disk); the deployed app on Chroma Cloud through `CloudClient`. Switching is a config change, not a code change
- [ ] Connect through LlamaIndex's `ChromaVectorStore`
- [ ] Set text-embedding-3-small explicitly in LlamaIndex, and confirm whether OpenRouter serves it or whether to call OpenAI directly (OpenAI's lineup is `-small` and `-large`; there is no "medium"). Anything that queries Chroma outside LlamaIndex must pass the same embedding function; otherwise Chroma silently uses its own default model and searches degrade
- [ ] Chunk the SG-0 `Artifact` text with LlamaIndex's `SentenceSplitter`: a few hundred tokens with overlap; each chunk stores text plus `{case_id, artifact_id, filename, page, chunk_index, char_start, char_end}`
- [ ] Case isolation: a `case_id` metadata filter on every query (or one collection per case), so retrieval can never pull evidence from another case
- [ ] Deterministic chunk IDs built from `artifact_id` + chunk index. LlamaIndex assigns random IDs by default, which would duplicate chunks every time a case is re-indexed
- [ ] Store the embedding model name in the collection metadata and refuse to query a collection built with a different model
- [ ] Keep the vector store behind one adapter interface so a provider change stays a one-file change

**Done when:** indexing a case twice yields an identical chunk count, and a top-k search for a known phrase returns the right artifact.

### SG-4 Timeline assembly (Hitesh)

- [ ] Grounding check: each excerpt must be found in its artifact's text (fuzzy match, e.g. rapidfuzz partial ratio ≥ 90); store char offsets and page; failures get `ungrounded`
- [ ] Cross-artifact dating (Level 4): events anchored to another event ("three days after the inspection") are dated once the anchor event is dated
- [ ] Type sanity rules on top of the LLM's label (a payment should carry an amount, for example); flag mismatches instead of overriding
- [ ] Deduplicate across artifacts: same type + compatible date + similar summary → merge, union the evidence, flag `merged_duplicate`
- [ ] Contradictions: merged events that disagree on date or amount keep every value in `conflicts` and get `contradiction`; never silently pick one
- [ ] Undated events are kept, flagged `undated`, and placed in a separate undated bucket rather than guessed into the order
- [ ] Ordering: `event_date`, then precision (day before month), then `artifact_date`, then artifact order
- [ ] Confidence computed in code from date basis, grounding, corroboration, and contradiction (formula in `pipeline_diagram.md`). LLM self-reported confidence is poorly calibrated
- [ ] Basic gap rules (Level 6), e.g. a payment with no estimate, a document referenced but not present

**Done when:** a case with a duplicated event yields one merged event with two evidence links, and seeded Level 5 conflicts carry `contradiction` with both values.

### SG-5 Retrieval verification (Mehrshad)

- [ ] For each event that is contradictory, ungrounded, or below a confidence threshold: query Chroma for the top k (about 8) chunks inside the case, and ask the LLM to verify using only those chunks
- [ ] Verifier returns `supported`, `corrected`, or `unsupported`, with the excerpt and chunk ID it relied on
- [ ] A correction keeps the original value in `conflicts`; `unsupported` sets `unverified` and lowers confidence; nothing is deleted
- [ ] Reranker is optional: once there is a working baseline, try `rerank-2.5-lite` (top 20 → 5) and keep it only if the eval improves. It is Voyage AI's model; confirm whether it is billed through OpenRouter or the Voyage API
- [ ] Ablation: run the eval with verification off, on, and on with the reranker

**Done when:** the eval report shows verification's measured effect, with and without the reranker.

### SG-6 Output, CLI, and run report (Hitesh)

- [ ] Package entry point `run_case(case_path) -> Timeline`, imported directly by Streamlit. No FastAPI server for the MVP (D7); `run_case()` is the function an endpoint would wrap if one is ever needed
- [ ] CLI: `python -m timeline_pipeline run <case_dir>` and `python -m timeline_pipeline batch <cases_root>` for evaluation runs
- [ ] Write `timeline.json` and `timeline.jsonl` (one event per line)
- [ ] Run report: model, prompt version, schema version, token usage and cost, skipped files, durations

**Done when:** the frontend renders a real run with no code changes from the mock.

### SG-7 Evaluation harness (Hitesh + Mehrshad, with the data team)

- [ ] One-to-one event matching between prediction and ground truth (type, date distance, summary similarity) using Hungarian assignment (`scipy.optimize.linear_sum_assignment`)
- [ ] Metrics: event precision / recall / F1; date accuracy (exact and within one day); ordering (Kendall tau on matched events); classification accuracy; evidence-link accuracy; contradiction and gap flag recall; hallucination rate
- [ ] Break results down by case, level, line of business, model, and prompt version
- [ ] Baseline: the full-context single-prompt approach, scored by the same eval, to show where the pipeline gains or loses events
- [ ] Generate the `results.md` the lead asked for: test case (type, number, level), model, accuracy, winning model
- [ ] Keep every run's output and metrics so regressions are visible

**Done when:** one command scores every case and writes `results.md`.

### SG-8 Frontend (Srikar)

- [ ] Upload a case (zip or files) and trigger processing, with progress shown
- [ ] Timeline view: chronological tiles with date, type, summary, confidence
- [ ] Evidence view: click an event to see its source artifact with the excerpt highlighted (the most important screen)
- [ ] Explicit and inferred dates visually distinct (badge from `date_basis`, styling for low confidence)
- [ ] Filters: event type, source artifact, confidence range, flags
- [ ] Contradiction and gap flags shown with both conflicting values
- [ ] Undated bucket
- [ ] Download JSON / JSONL
- [ ] Build against mock JSON until SG-6 lands

**Done when:** a first-time reviewer can verify any event's source in two clicks.

### SG-9 Synthetic data and ground truth (Mint, Yernar)

- [x] Review all 20 Level 1 cases
- [x] Run Level 1 cases through several LLMs (Gemini, ChatGPT, Claude, a local model, a low-cost frontier model); outputs were consistent
- [ ] About 5 self-made cases each at Levels 2–4, using Level 1 as the style reference
- [ ] Ingest AO's Level 2–4 sets (about 15–20 each across auto, property, and other lines) when they arrive; follow up by email if late
- [ ] Level 5 (conflicting) and Level 6 (incomplete) cases, seeding duplicates, relative dates, ambiguous references, contradictions, missing info, and irrelevant details
- [ ] Format variety: standardized forms, terse field notes, Excel, PDF-style text
- [ ] Human-written ground truth for every case in the SG-0 format, with each case's seeded traps listed
- [ ] Version the dataset (`data/v1`, `data/v2`, ...) so metrics stay comparable
- [ ] Confirm the primary model (and the reranker, if SG-5 shows it helps)

**Done when:** every level has cases whose ground truth validates against the schema.

### SG-10 Testing and QA (Mint, Yernar)

- [ ] Run every case and level through the pipeline; log failures by category: missed event, wrong date, wrong type, hallucinated event, broken evidence link, bad duplicate merge, missed contradiction, missed gap
- [ ] Confirm seeded contradictions and gaps are flagged
- [ ] Keep a failure-modes and known-limitations log for the Touchpoint 4 readout
- [ ] Test the frontend end to end: evidence links resolve, uncertainty is visible, the timeline reads well to a first-time reviewer
- [ ] Regression run after every significant change
- [ ] Choose and stage the demo cases

**Done when:** a failure-mode summary exists with counts per category per level.

### SG-11 Platform, cost, and deployment (backend + lead)

- [ ] Repo with the package layout in `pipeline_diagram.md`, `pyproject.toml`, pinned dependencies, README
- [ ] Secrets (OpenRouter key, OpenAI key if embeddings go direct, Chroma Cloud API key) in environment variables / `st.secrets`, never committed; ship a `.env.example`
- [ ] Deploy the Streamlit app (Community Cloud is free), since the checkpoints expect something deployed; it talks to Chroma Cloud because the host's disk does not persist
- [ ] Password gate on the deployed app: a public URL with the OpenRouter key behind it can burn the $25 quickly
- [ ] Cost guardrails: credit limit on the OpenRouter key, development on a cheaper model, final runs on the chosen model, response cache on
- [ ] Unit tests for loaders, date resolver, grounding check, dedupe, and schema validation, run in CI (GitHub Actions)

**Done when:** a fresh clone plus one command processes a case, and the deployed URL works behind a password.

### SG-12 Stretch (only after M7)

- [ ] OCR with Azure Document Intelligence (D4): route `needs_ocr` files through it and feed the text back into SG-1 as a normal `Artifact`
- [ ] Chat Q&A over the timeline and files, with citations to artifact and page
- [ ] Human confirm / edit / reject workflow that keeps provenance
- [ ] Richer gap detection and cross-document reasoning
- [ ] Specialized agents compared against the simple baseline
- [ ] Enhanced visualization

### SG-13 Reporting and presentations (everyone)

- [x] Advanced Checkpoint 1 slides (Oct 15)
- [ ] Architecture and stack decision write-up: harness vs standalone site vs extension, plus the stack choices, with reasons (AO asked for this explicitly; draft in `pipeline_diagram.md` section 12)
- [ ] Notes from the biweekly AO syncs (Wednesdays 8:30 AM)
- [ ] Showcase: metrics, failure modes, live demo plus a backup video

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
| Handle format variety | SG-1, SG-9 | Loader tests per format |
| Explain the architecture choice | SG-13 | AO readout |
| Something deployed | SG-11 | Live URL |

## Decisions

| # | Decision | Status | Choice | Why |
|---|---|---|---|---|
| D1 | Vector DB | Decided | Chroma: local `PersistentClient` in development, Chroma Cloud when deployed | The same code runs locally and in the cloud, and LlamaIndex's Chroma integration is mature (Mehrshad's proposal; replaces v1's Supabase recommendation) |
| D2 | LLM | Open | Via OpenRouter; model chosen on Level 4–6 eval results | Level 1 is too easy to separate models. Top-tier models cost several times more per token, so develop on a cheaper model with the cache on and spend the budget on final eval runs |
| D3 | Embedding and reranker | Embedding decided; reranker optional | text-embedding-3-small; `rerank-2.5-lite` only if the eval shows a gain | Fewer moving parts until a baseline exists to measure against |
| D4 | OCR | Decided; stretch | Azure Document Intelligence | Strong on handwriting. Billed per page, so a 10-page scan costs ten units; Azure for Students credit may cover it entirely. Build only after the MVP works |
| D5 | Interface | Recommended | Standalone Streamlit app plus a CLI harness, both importing one Python package | The CLI serves batch evaluation, the app serves reviewers, and an extension has no host to extend because the tool isn't integrated into AO systems |
| D6 | Extraction strategy | Decided | Per-document extraction; retrieval only to verify doubtful events; full-context prompt as the benchmark | Reading every document guarantees nothing is skipped; retrieval-only extraction can silently miss documents. With small cases, full-context may score as well as the pipeline, and the eval decides |
| D7 | API layer | Open (Mehrshad proposed FastAPI) | Recommended: no FastAPI for the MVP; Streamlit calls `run_case()` directly | Streamlit is already Python. FastAPI would need a second host (Streamlit Community Cloud runs only Streamlit apps), its own secrets, and background jobs, because processing a case can take minutes. Revisit if the frontend moves off Streamlit |
| D8 | Framework | Decided | LlamaIndex only | One framework for chunking, indexing, retrieval, and structured output, instead of two abstractions over the same LLM calls |

## Assumptions

- The backend split above (Mehrshad: retrieval side; Hitesh: timeline side) still needs the team's confirmation.
- One case = one zip or folder from AO.
- Cases stay small enough that each artifact fits in a single LLM call.
