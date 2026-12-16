# Claims Timeline Generator: Architecture and Stack Decisions

*MSU AI Club × Auto-Owners, AO Project 3. Draft, updated 2026-11-29 (SG-13). Synthetic data only; a proof of concept that is not connected to any Auto-Owners system.*

## Summary

The tool takes every document in a claim (FNOLs, police reports, adjuster notes, emails, estimates, invoices, payment records, spreadsheets, photos) and builds one chronological timeline of the claim's significant events. Every event links to the exact passage it came from, separates *when the event happened* from *when the document was written*, and says how sure it is instead of guessing.

We built it as a **standalone web app with a command-line harness**, both running the same Python pipeline. An AI model does one job, finding events in each document. Everything that has to be exact (dates, quote checking, deduplication, ordering, confidence) is ordinary code that can be tested and repeated.

![Claims Timeline Pipeline](claims_pipeline.png)

## 1. Interface: harness vs standalone site vs extension

| Option | What it would mean | Verdict |
|---|---|---|
| **Standalone site** | A web app where a reviewer uploads a claim's documents, generates the timeline and checks each event's evidence | **Chosen** (Streamlit UI + FastAPI backend). The reviewer workflow needs its own screen: timeline, filters, and click-through to the highlighted source passage |
| **Harness** (command line) | `run` one case, `batch` a folder of cases, then score against answer keys | **Chosen as well.** Evaluation runs dozens of cases unattended, and the same code path as the app means the scores describe what reviewers see |
| **Extension** (plug-in to an existing system) | Add the timeline inside a claims or document system | **Rejected.** The project isn't integrated with Auto-Owners systems and uses synthetic data, so there is no host application to extend |

Both the app and the harness import one Python package (`timeline_pipeline`), so a fix in the pipeline reaches both.

## 2. How a timeline is built

| Step | What happens | AI? |
|---|---|---|
| 1. Read the files | PDF, Word, CSV, text and images become plain text with page boundaries (Excel, JSON and email aren't supported yet: no test data uses them). Images and scanned PDF pages are read with OCR (optional). Nothing is dropped silently: skipped content is reported | OCR only (Azure) |
| 2. Find the events | The model reads **one document at a time** and returns each event with a verbatim quote, the date wording, and the date the document was written | **Yes** |
| 3. Build the timeline | Code checks every quote really is in its document, resolves relative dates ("two days ago") against the document date, links dates across documents, merges the same event told by several documents, flags contradictions and gaps, sets filler aside, scores confidence and sorts | No |
| 4. Verify (optional) | Doubtful events are checked against passages searched in the case's vector database; a second model call answers supported / corrected / unsupported, and code checks its quote too | Yes (opt-in) |
| 5. Save and score | Timeline, evidence and a run report (cost, timing, every warning) are saved; the harness scores runs against human-made answer keys | No |

**Design rules that shaped it:**

- **Read every document.** Asking a search index "what happened?" can silently skip a document; per-document extraction can't. Retrieval is used only to *check* events (step 4) and as an experimental mode.
- **The model never does date arithmetic.** It returns "two days before the inspection"; code computes the date. Date math is where models make off-by-one errors, and code is testable.
- **Never invent, never silently pick.** Undated events stay undated. When two documents disagree, both values are kept and the event is flagged `contradiction`. Every merge and every set-aside event is listed in the report.
- **Evidence by position.** Each quote is stored with its character offsets in the document text, which the UI uses to highlight it. The text is produced once at ingestion and reused everywhere, so offsets can't drift.

## 3. Stack choices

| Area | Choice | Why | Changed from the plan? |
|---|---|---|---|
| Language and packaging | Python 3.12+ (developed on 3.14), `uv` | One language for pipeline, API and UI; `uv.lock` pins every dependency | — |
| Event extraction model | GPT-6.1 Sol via **OpenRouter** | OpenRouter lets us switch models with one setting. In the data team's Level 1 test (5 claims), Claude Opus 5.5 scored F1 94% and GPT-6.1 Sol 89% at half the cost; we run GPT-6.1 Sol for cost | Model choice (D2) is still open |
| Structured output | JSON schema in the prompt, validated with **Pydantic**; one retry with the validation error | Rejects malformed answers instead of guessing; every answer is cached by document text + prompt + model, so re-runs cost nothing | Plan said LangChain, then LlamaIndex; extraction ended up calling OpenRouter directly, which kept it small and testable |
| Vector database | **Pinecone** (one namespace per case), via **LlamaIndex** | *(Reason to confirm: Mehrshad.)* Hosted with a free tier, so the deployed app needs no disk; the team's notes called it "lean for a simple PoC". The database holds a full, checked copy of each case, so a timeline can be built from the database alone | Plan (D1) said Chroma; the team switched to Pinecone during SG-3 |
| Embeddings | `text-embedding-3-small` via OpenRouter | One fixed model for indexing and every query | — |
| Reranker | `rerank-2.5-lite` (Voyage, listed as `mongodb/rerank-2.5-lite`), optional | Tested on 81 cases: cost under $0.01 but changed only 4 of 78 verdicts, so it stays off | — |
| OCR | **Azure Document Intelligence** (Read model), free F0 tier, off by default; the reviewer turns it on with a sidebar switch, and the backend keeps the choice | Strong on handwriting; free tier covers our test data (500 pages a month). Results are cached so text never changes between runs | Planned as stretch; built and measured |
| Backend | **FastAPI** | *(Reason to confirm: Mehrshad.)* Cases, uploads and runs live in one place the UI calls over HTTP; Docker runs UI and API as two services | Plan (D7) recommended no API layer; the team added one when wiring the UI to stored cases |
| Frontend | **Streamlit** | Python only, fast to build the reviewer screens. Three looks over the same screens (`UI_THEME`): the default dark one, Monochrome Editorial, and Auto-Owners blues with a dark-mode switch | — |
| Evaluation | Own scoring scripts: one-to-one optimal matching (Hungarian), per-level / per-line-of-business tables, failure log | Answer keys use our event schema, so scoring is direct | — |
| Quality | 1,300+ unit tests, run on every push by GitHub Actions; no test calls a paid service | — | — |

## 4. Results so far

Scored against Auto-Owners' answer keys (Levels 2–4, 75 cases), with OCR on:

| Level | Cases | Recall | Precision | F1 |
|---|---|---|---|---|
| 2 (referenced dates) | 30 | 100% | 98% | 99% |
| 3 (relative dates) | 25 | 21% | 18% | 19% (94% against repaired keys) |
| 4 (cross-document dates) | 30 | 96% | 79% (86% with verification) | 86% (90%) |

- **Level 3 is not a real measurement yet.** Its answer key gives every event the same date (the last document's), while its own columns imply other dates; our model's dates match those columns. We've asked AO to confirm.
- **Biggest single gains:** OCR (Level 2 recall 89% → 100%), merging the same event told by several documents (Level 2 precision 66% → 98%), and verification dating undated copies (Level 4 precision 79% → 86%).
- **Levels 5–6:** AO sent them (30 + 30 cases, 603 documents) and they are imported with answer keys, but not run yet: the first run costs about $2.05 and needs a working OpenRouter key. Every Level 5 case seeds one contradiction and every Level 6 case one gap. On 6 developer-made cases, gaps were caught 100% and contradictions 67%. AO's cases are different, so expect lower numbers before the changes below:
  - Level 5: 27 of the 30 contradictions are **repair** events and 3 are **inspections**: two documents give dates 1–2 days apart for the same assignment id (for example `SYN-L5-002-FS`). Our contradiction check covers only loss dates and payment / estimate amounts.
  - Level 6: the gap is work that was assigned and followed up but never confirmed, with no date ("No completion date is recorded"). Our gap check covers only "a payment with no estimate", and prompt v4 tells the model to leave out things that didn't happen.
  - The scorer now matches AO's undated key events too (they have no date by design); before, they could only count as missed.

**Cost:** about $0.0034 per AO document extracted on GPT-6.1 Sol (about $0.006 for the longer Level 1 documents) and $0.005 per event verified; answers are cached, so re-scoring after a code change is free. The full SG-5 comparison (81 cases, three runs) cost $0.86.

## 5. Limitations and next steps

- Contradictions are flagged automatically only for loss dates and payment/estimate amounts (AO's Level 5 needs repair and inspection dates with a shared assignment id).
- Gaps are flagged only for a payment with no estimate (AO's Level 6 needs assigned-but-unconfirmed work).
- Verification confirms that an event is *in the documents*, not that it is *significant*, so it doesn't remove noise.
- Confidence scores are rule-based, not calibrated probabilities.
- On 5 Level 1 claims, one prompt that reads the whole claim scored a higher F1 (89-94%) than the pipeline (74%). Both found every answer-key event; the pipeline also lists finer-grained events the keys leave out (EMS transport, tows, single calls). Whether those belong in a timeline is an open question (see below).
- The test data has no real handwriting, scans or phone photos; OCR was checked on simulated ones.
- Next: run and score AO's Levels 5–6, add the two checks above, the Level 3 answer-key fix, and deployment with a password.

## Questions for Auto-Owners

1. Can you confirm the Level 3 answer keys' "Event Date" column (every event shares one date)?
2. Levels 5–6: should a contradicted event show both dates with no single date (as your keys do), and should assigned-but-unconfirmed work appear in the timeline as an undated event marked "gap"?
3. Should the timeline include administrative filing notes ("Documentation received and filed"), or only claim events? We currently set them aside.
4. Should the timeline list finer-grained events (EMS transport, tows, single phone calls), or only the milestones your answer keys list?
5. Is there a real (redacted) handwritten note or scanned document we could test OCR on?
