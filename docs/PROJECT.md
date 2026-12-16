# Claims Timeline Generator — PROJECT.md

> Living doc. Update as new decisions, files, and data batches arrive.

## What we're building

AI-driven PoC for Auto-Owners (MSU AI Club, Fall 2026): take a collection of **synthetic claim/case artifacts** (adjuster notes, police/incident reports, emails, estimates, invoices, payment records, CSVs, photos) and produce an **evidence-grounded chronological timeline** of significant events so a reviewer can understand how a case progressed without reading every artifact.

## MVP success criteria (by Touchpoint 4)

- Accept a case's artifact collection; identify significant events.
- Extract/determine **event dates**, distinguishing **event date vs. artifact/document date** (incl. relative/referenced dates anchored to artifact date).
- **Classify** events, assemble in chronological order, **dedupe** repeats.
- Every event keeps **source + excerpt pointer**; never invent facts — mark uncertainty via **confidence / date_basis / flags**.
- Evaluate against a **human-authored ground-truth timeline** (precision/recall, date/order accuracy, classification accuracy, evidence-link accuracy).
- Reviewer-usable timeline UI with evidence view.

**Not MVP:** OCR/handwriting, multi-agent architecture, sophisticated anomaly detection, timeline Q&A/chat, polished UI. These are stretch only.

## Team (per latest notes)

- Backend pair: RAG/vector-DB tooling + no-UI PoC, Streamlit wiring.
- Data/validation pair: test data + ground truth, LLM comparison testing, extraction prompt ownership.
- (Original plan: 1 frontend / 2 backend / 1 data+tester — see Roles doc.)

## Agreed pipeline (02-ao-notes.md)

1. **Index (once per doc):** Streamlit upload → extract plain text → chunk (~few hundred tokens, overlap) → embed with **one fixed embedding model** → store chunk text + metadata (doc ID, filename, page, chunk index) in vector DB.
2. **Timeline (each run):** Per-document extraction via OpenRouter LLM + fixed system prompt → enforce JSON via LangChain `with_structured_output()` + Pydantic schema → merge/sort/dedupe → retrieval-verify conflicting/low-confidence events (same embedding model, top-k) → flag unsupported events → render in Streamlit (MVP: `st.columns`/`st.container` tiles), export JSON/JSONL.
3. **Chat (stretch):** embed question → top-k chunks as context → answer with source/page citations.

Key design rule: per-document extraction (cover every document). Pure top-k "make the timeline" query is rejected — it can silently skip documents. Full-context single prompt kept only as a Level-1 baseline.

Open alternative: cheaper retrieval-only queries (loss date, treatment, correspondence, payments) merged — no coverage guarantee.

## Tech stack (under consideration — nothing finalized)

- Frontend: **Streamlit** (agreed for MVP).
- Vector DB: **Pinecone** (cloud, auto-embedding, free tier; lean for simple PoC) **or ChromaDB + LlamaIndex** (self-hosted; a member has hands-on experience).
- Embeddings: **Nomic Embed** (lead uses locally) vs **Qwen** vs **Gemma v2** — one fixed model for index + all queries.
- LLM ("brain"): whichever frontier model on **OpenRouter** has best cost/token — Level-1 tests showed no meaningful quality gap (Gemini, ChatGPT, Claude, local consumer-GPU model, low-cost frontier all consistent/accurate).
- Structuring: LangChain `with_structured_output()` + Pydantic; confirm chosen OpenRouter model supports JSON-schema mode.
- Budget: **$25 total** (Claude Pro or OpenRouter tokens). PoC only — no integration with Auto-Owners infra.

## Data

- Synthetic only, no real claims. Level 1 batch received: `reference/test_data/level_1/` (~20 cases, auto + property, PDF/DOCX/CSV/TXT/JPG).
- Difficulty ladder: L1 explicit → L2 referenced → L3 relative → L4 cross-artifact → L5 conflicting → L6 incomplete.
- Level 1 rules: all material dates explicit & consistent; duplicates intentional (dedupe, not conflict); doc date may differ from event date.
- Requested from Auto-Owners: Levels 2–4 (~15–20 cases each).

## Output contract (do not break)

`event_date, event_type, summary, source, confidence` + `date_basis (explicit|inferred), artifact_date, source_excerpt, flags[]`.
`event_type ∈ loss, contact, inspection, estimate, repair, payment, decision, other`.

## SG-4 assembly baseline

Working baseline for turning per-document extractions into a timeline with a report. It is not full SG-4.

Commands (PowerShell, from the repo root):

```powershell
# run the tests (no API calls)
uv run python -m unittest discover tests

# offline demo: made-up documents and scripted answers, no API key needed
uv run python -m timeline_pipeline.assembly.demo --out <new-folder>

# one real case (calls OpenRouter, needs OPENROUTER_API_KEY). saves case.json, ingestion_report.json,
# extraction.json, timeline.json and assembly_report.json
uv run python -m timeline_pipeline.run_case "<case-folder-or-zip>" `
  --batch-key <batch> --case-key <case> --model <openrouter-model-id> --has-header `
  --exclude <packet-readme-if-any> --out <new-folder>

# rebuild a timeline from a saved run plus reviewed date links (no API calls)
uv run python -m timeline_pipeline.replay_case <saved-run-folder> --links <reviewed-links.json> --out <new-folder>
```

Exit codes for `run_case`: 0 all documents processed, 1 partial output saved, 2 stopped before any model call, 3 processing ran but saving failed. `replay_case` uses 0, 1, 2 and 3 the same way, except 1 means a reviewed link didn't resolve. A reviewed-links file only works on the exact `case.json` and `extraction.json` it was reviewed against (SHA-256 checked).

Current limitations:

- **Automatic anchor proposals are report-only.** `anchor_discoveries` lists possible anchors but never sets a date. Cross-document dates only resolve from links someone supplies, and `run_case` has no way to supply them, so use `replay_case`.
- **Real duplicate merging is limited.** Merges need matching summaries, excerpts and entities, so real reworded repeats mostly appear as possible duplicates instead. The real Level 1 run had no merges.
- **Occurrence links require caller input.** Date conflicts are only found between accounts someone explicitly links, through `assemble_timeline`. Those links are not verified event identity, and no correct date is chosen. There are no amount conflicts yet.
- **Confidence is provisional.** Scores are judgment-based caps, not probabilities, and don't account for conflicts. Every event stays `unverified`, because nothing checks that an excerpt supports the summary or date.
- **OCR is deferred.** Images are skipped, so a case containing one reports partial output.
- **Extraction still needs review.** Level 4 Packet 1 produced five undated extras, including document metadata mistaken for events. Relative-date vagueness is a word-list check.

## Sources

- `reference/documents/Claims Timeline Builder Roles Description.md` — roles, MVP, schema.
- `reference/documents/MSU AI Club Fall 26 Proposed Glidepath.docx` — 4 touchpoints (Extract → Build → Challenge → Prove), success criteria.
- `reference/documents/MSU_AI_Club_Auto-Owners_Project_Ideas_Fall_2026.docx` — business spec (Timeline Builder is the chosen idea; meeting-summarizer + risk-scoring were alternatives).
- `reference/documents/01-ao-notes.md` — kickoff Q&A (synthetic data, no-stack-restrictions, Discord comms).
- `reference/documents/02-ao-notes.md` — pipeline, stack options, action items (latest technical decisions).
