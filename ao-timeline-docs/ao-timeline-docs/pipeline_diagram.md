# AO Claim Timeline: Pipeline and Architecture Diagrams

Companion to `sub_goals.md`. Sub-goal IDs (SG-x) link each box back to the task list. Version 2, 2026-10-25: updated for the stack agreed after Mehrshad's review (LlamaIndex, Chroma, optional reranker, Azure Document Intelligence for OCR) and the backend split between Mehrshad and Hitesh.

**Viewing:** each diagram is a PNG image in the `diagrams/` folder, shown inline. Its Mermaid source sits underneath in a collapsed "Mermaid source" block, so a diagram can be edited and re-rendered (on GitHub or at mermaid.live).

**Colour key used in the diagrams:** blue = frontend (Srikar), green = Mehrshad's retrieval side, violet = Hitesh's timeline side, amber = hosted services, dashed amber = optional or stretch, pink = evaluation (with Mint and Yernar).

**Contents**

1. System architecture
2. End-to-end pipeline, step by step
3. Request sequence
4. Stage detail: ingestion
5. Stage detail: extraction and date resolution
6. Stage detail: timeline assembly
7. Stage detail: retrieval verification
8. Evaluation harness
9. Data model
10. Chat over the case (stretch)
11. Code layout
12. Architecture and stack decisions

---

## 1. System architecture

![1. System architecture](diagrams/pd-01-system-architecture.png)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart LR
    reviewer(["Claims reviewer"])

    subgraph UI["Streamlit app — Frontend, Srikar"]
        upload["Upload case<br/>zip or files"]
        tlview["Timeline view"]
        evview["Evidence view"]
        filters["Filters and flags"]
        chatui["Chat panel<br/>stretch"]
    end

    subgraph CORE["timeline_pipeline package — called in-process, no API server"]
        ingest["1. Ingest + normalize<br/>SG-1 · Mehrshad"]
        index["2. Chunk, embed, index<br/>LlamaIndex · SG-3 · Mehrshad"]
        extract["3. Per-document extraction<br/>LlamaIndex structured output<br/>SG-2 · Hitesh"]
        assemble["4. Assemble timeline<br/>SG-4 · Hitesh"]
        verify["5. Verify with retrieval<br/>SG-5 · Mehrshad"]
        export["6. Export JSON / JSONL<br/>SG-6 · Hitesh"]
    end

    subgraph EXT["Hosted services"]
        llm["LLM via OpenRouter"]
        emb["Embeddings<br/>text-embedding-3-small"]
        vdb[("Chroma Cloud<br/>local Chroma in dev<br/>filtered by case_id")]
        rr["Reranker, optional<br/>rerank-2.5-lite"]
        ocr["Azure Document Intelligence<br/>OCR, stretch"]
    end

    subgraph STORE["Local storage"]
        cache[("LLM response cache")]
        runs[("runs/<br/>timeline.json + run report")]
    end

    subgraph EVAL["Offline evaluation — SG-7, SG-9, SG-10"]
        gt[("Ground-truth timelines")]
        harness["Eval harness<br/>CLI batch runs"]
        report["results.md<br/>per case, level, model"]
    end

    reviewer --> upload
    upload --> ingest
    ingest -.->|"scanned files"| ocr
    ingest --> index
    ingest --> extract
    index --> emb
    index --> vdb
    extract --> llm
    extract <--> cache
    extract --> assemble
    assemble --> verify
    verify --> vdb
    verify -.-> rr
    verify --> llm
    verify --> export
    export --> runs
    runs --> tlview
    tlview --> evview
    tlview --> filters
    chatui -.-> vdb
    chatui -.-> llm
    runs --> harness
    gt --> harness
    harness --> report

    classDef fe fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef mehr fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef hit fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    classDef ext fill:#fef3c7,stroke:#b45309,color:#0f172a
    classDef opt fill:#fffbeb,stroke:#b45309,stroke-dasharray:4 3,color:#0f172a
    classDef ev fill:#fce7f3,stroke:#be185d,color:#0f172a
    class upload,tlview,evview,filters,chatui fe
    class ingest,index,verify mehr
    class extract,assemble,export hit
    class llm,emb,vdb ext
    class rr,ocr opt
    class gt,harness,report ev
```

</details>

The system has one Python package at its centre, `timeline_pipeline`, which does all the real work. Two things call it: the Streamlit app, when a reviewer uploads a case, and the evaluation harness, which runs every case in batch without a UI. Both get identical output because they share the same code path, which is what makes the eval numbers meaningful for the demo. Streamlit imports the package directly, so there is no separate API server to deploy (section 12).

The backend splits cleanly in two. Mehrshad's side (green) gets documents in and keeps the Chroma index that verification searches. Hitesh's side (violet) turns documents into events and events into the timeline. The only hand-off between them is the `Artifact`: the full text of each document, produced once by ingestion and read by both chunking and extraction.

The vector database is deliberately on a side branch. Every document is read in full by the extraction step, so the timeline never depends on retrieval finding the right chunk. Retrieval is used only to double-check doubtful events (step 5) and, later, to answer chat questions.

---

## 2. End-to-end pipeline, step by step

![2. End-to-end pipeline, step by step](diagrams/pd-02-end-to-end-pipeline-step-by-step.png)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart TD
    A["Step 1 — Upload<br/>case zip or files in Streamlit"] --> B["Step 2 — Ingest<br/>route by file type, extract text, keep page offsets"]
    B --> C{"Text layer<br/>present?"}
    C -->|"no, scanned"| C1["Mark needs_ocr<br/>Azure DI OCR is stretch"]
    C -->|"yes"| D["Step 3 — Normalize<br/>Artifact: full text once, pages, metadata"]
    D --> E["Step 4 — Chunk + embed<br/>LlamaIndex into Chroma under case_id"]
    D --> F["Step 5 — Extract per artifact<br/>LlamaIndex structured output + Pydantic<br/>artifact_date, events, excerpts"]
    F --> G["Step 6 — Resolve dates<br/>explicit, referenced, relative, in code"]
    G --> H["Step 7 — Ground<br/>excerpt must exist in artifact text"]
    H --> I["Step 8 — Cross-artifact dating<br/>events anchored to other events"]
    I --> J["Step 9 — Dedupe + detect conflicts<br/>merge evidence, keep all conflicting values"]
    J --> K["Step 10 — Score confidence<br/>date basis, grounding, corroboration"]
    K --> L{"Conflict, ungrounded,<br/>or low confidence?"}
    L -->|"yes"| M["Step 11 — Verify with retrieval<br/>Chroma top-k, reranker optional,<br/>LLM checks chunks only"]
    L -->|"no"| N["Step 12 — Order<br/>date, precision, artifact date<br/>undated bucket last"]
    E -.->|"chunks"| M
    M --> N
    N --> O["Step 13 — Export<br/>timeline.json, timeline.jsonl, run report"]
    C1 -.->|"listed in run report"| O
    O --> P["Step 14 — Render<br/>timeline, evidence, filters, flags"]
    O --> Q["Step 15 — Evaluate<br/>against ground truth, offline"]

    classDef fe fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
    classDef mehr fill:#dcfce7,stroke:#15803d,color:#0f172a
    classDef hit fill:#ede9fe,stroke:#6d28d9,color:#0f172a
    classDef ev fill:#fce7f3,stroke:#be185d,color:#0f172a
    class A,P fe
    class B,C,C1,D,E,M mehr
    class F,G,H,I,J,K,L,N,O hit
    class Q ev
```

</details>

| Step | What it does | Output | Owner |
|---|---|---|---|
| 1. Upload | Reviewer drops a case zip or its files into the Streamlit app and clicks Process | Raw files + `case_id` | Srikar |
| 2. Ingest | Picks a loader by file type and pulls out plain text, keeping page boundaries so evidence can point to a page. Scanned PDFs with no text layer are marked `needs_ocr` instead of quietly producing nothing | Text per file | Mehrshad |
| 3. Normalize | Wraps every file in the same `Artifact` shape, holding the document's full text exactly once, so nothing downstream cares whether it came from Excel or a PDF | `Artifact` list | Mehrshad |
| 4. Chunk + embed | LlamaIndex splits each artifact's text into overlapping chunks of a few hundred tokens, embeds them with text-embedding-3-small, and stores them in Chroma under the case's ID with artifact, page, and offset metadata | Indexed chunks | Mehrshad |
| 5. Extract | Sends each artifact, one at a time, to the LLM through LlamaIndex's structured output. The Pydantic schema forces valid JSON: the document's own date, plus every event with its date phrase, date basis, type, summary, and a verbatim excerpt | `ArtifactExtraction` per artifact | Hitesh |
| 6. Resolve dates | Turns date phrases into calendar dates in Python. "March 12" parses directly; "two days ago" becomes artifact date minus 2; "March 2026" keeps month precision instead of pretending it is March 1 | Dated events | Hitesh |
| 7. Ground | Searches each excerpt in its artifact's text. A hit records the exact location; a miss flags the event `ungrounded`, which is the main hallucination guard | Grounded events | Hitesh |
| 8. Cross-artifact dating | Dates events that are only defined relative to another event ("after the inspection") once that anchor event has a date (Level 4) | More dated events | Hitesh |
| 9. Dedupe + conflicts | Finds the same real-world event reported by several artifacts and merges them into one event with several evidence links. If they disagree on date or amount, all values are kept and the event is flagged `contradiction` (Level 5) | Merged events | Hitesh |
| 10. Confidence | Scores each event in code from how its date was established, whether it is grounded, how many artifacts corroborate it, and whether it conflicts | Scored events | Hitesh |
| 11. Verify | Re-checks only the doubtful events against chunks retrieved from Chroma; outcomes are supported, corrected (old value kept), or unsupported (flagged, not deleted). A reranker is added only if the eval shows it helps | Verified events | Mehrshad |
| 12. Order | Sorts by date, then precision, then document date. Events with no establishable date go in a separate undated bucket rather than being guessed into place (Level 6) | Ordered timeline | Hitesh |
| 13. Export | Writes `timeline.json`, `timeline.jsonl`, and a run report (model, prompt version, tokens, cost, skipped files) | Files in `runs/` | Hitesh |
| 14. Render | Shows the timeline; clicking an event opens the source with the excerpt highlighted | UI | Srikar |
| 15. Evaluate | Scores the export against the human ground truth | Metrics | Hitesh + Mehrshad, with Mint and Yernar |

---

## 3. Request sequence

What happens, in order, when a reviewer processes one case.

![3. Request sequence](diagrams/pd-03-request-sequence.png)

<details>
<summary>Mermaid source</summary>

```mermaid
sequenceDiagram
    autonumber
    actor R as Reviewer
    participant UI as Streamlit app
    participant P as timeline_pipeline
    participant C as Response cache
    participant L as LLM via OpenRouter
    participant E as Embedding API
    participant V as Chroma
    participant K as Reranker, optional

    R->>UI: Upload case zip, click Process
    UI->>P: run_case(case_path)
    P->>P: Ingest and normalize into Artifacts
    P->>E: Embed chunks
    E-->>P: Vectors
    P->>V: Upsert chunks under case_id
    loop Each artifact
        P->>C: Lookup hash of text, prompt version, model
        alt Cache hit
            C-->>P: Stored extraction
        else Cache miss
            P->>L: Extraction prompt with artifact text
            L-->>P: ArtifactExtraction JSON
            P->>C: Store result
        end
    end
    P->>P: Resolve dates, ground, cross-date, dedupe, flag conflicts, score
    loop Each doubtful event
        P->>E: Embed event query
        P->>V: Top-k search filtered to case_id
        V-->>P: Candidate chunks
        opt Reranker enabled after eval
            P->>K: Rerank candidates
            K-->>P: Best chunks
        end
        P->>L: Verify event using only these chunks
        L-->>P: supported, corrected, or unsupported
    end
    P->>P: Order and export JSON, JSONL, run report
    P-->>UI: Timeline object
    UI-->>R: Timeline with evidence links and flags
```

</details>

The cache matters for the $25 budget: during development the same artifacts get re-run dozens of times, and only a change in the artifact text, prompt version, or model triggers a new paid call. The `opt` block marks the reranker as optional; verification works without it.

---

## 4. Stage detail: ingestion (SG-1, Mehrshad)

![4. Stage detail: ingestion (SG-1, Mehrshad)](diagrams/pd-04-stage-detail-ingestion.png)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart LR
    Z["Case zip or files"] --> R{"Route by extension<br/>and MIME type"}
    R -->|".txt .md"| T["Read as text"]
    R -->|".json"| J["Own loader<br/>pretty-print, keys kept as labels"]
    R -->|".csv .xlsx"| X["Own loader<br/>one artifact per sheet,<br/>rows as labelled text"]
    R -->|".pdf"| P["LlamaIndex PDF reader<br/>text per page"]
    R -->|".docx"| W["LlamaIndex DOCX reader<br/>paragraphs and tables"]
    R -->|".eml"| M["Headers and body<br/>Date header as artifact date hint"]
    R -->|"image or unknown"| U["needs_ocr or unsupported<br/>listed in run report"]
    P --> S{"Page text<br/>empty?"}
    S -->|"yes"| U
    S -->|"no"| N
    U -.->|"stretch"| OCR["Azure Document Intelligence<br/>OCR"]
    OCR -.-> N
    T --> N["Artifact: full text, produced once<br/>artifact_id, case_id, type, text, pages, metadata"]
    J --> N
    X --> N
    W --> N
    M --> N
    N --> CH["To chunking<br/>SG-3"]
    N --> EX["To extraction<br/>SG-2"]
```

</details>

LlamaIndex readers handle the formats where they produce clean text (PDF, DOCX, plain text). Spreadsheets and JSON get small custom loaders, because an LLM reads a labelled row ("Payment Date: 2026-03-20 | Amount: $8,450 | Payee: ...") far more reliably than the flattened grid a generic reader produces.

The key rule is at the bottom of the diagram: each document's text is produced once and handed to both chunking and extraction. If the two sides each re-read the file, their character offsets drift apart, and the grounding check in step 7 starts failing for reasons nobody can see. Nothing is ever dropped without a line in the run report, so a missing event can always be traced to a file that wasn't read. When OCR is built (stretch), Azure Document Intelligence turns `needs_ocr` files into ordinary artifacts that rejoin this same path.

---

## 5. Stage detail: extraction and date resolution (SG-2, Hitesh)

![5. Stage detail: extraction and date resolution (SG-2, Hitesh)](diagrams/pd-05-stage-detail-extraction-and-date-resolution.png)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart TD
    A["Artifact text"] --> Q{"Cache hit?<br/>hash of text, prompt, model"}
    Q -->|"yes"| G
    Q -->|"no"| B["Extraction prompt vN<br/>+ ArtifactExtraction schema"]
    B --> C["LLM via OpenRouter<br/>LlamaIndex structured output"]
    C --> D{"Valid against<br/>schema?"}
    D -->|"no"| E["Retry once with the<br/>validation error in the prompt"]
    E --> D2{"Valid?"}
    D2 -->|"no"| F["Record extraction_failed<br/>in run report"]
    D2 -->|"yes"| G
    D -->|"yes"| G["artifact_date + events<br/>each with date_text, date_basis, excerpt"]
    G --> H{"date_basis"}
    H -->|"explicit or referenced"| I["Parse event_date<br/>precision: day, month, or year"]
    H -->|"relative to artifact date"| J{"artifact_date<br/>known?"}
    J -->|"yes"| K["event_date = artifact_date + offset_days<br/>computed in Python"]
    J -->|"no"| L["event_date null<br/>flag missing_artifact_date"]
    H -->|"cross_artifact, or relative<br/>to another event"| M["Defer to assembly<br/>resolved once anchor is dated"]
    H -->|"unknown"| N["event_date null<br/>flag undated"]
    I --> O["Dated ExtractedEvents<br/>for this artifact"]
    K --> O
    L --> O
    M --> O
    N --> O
```

</details>

How each difficulty level flows through this stage:

| Level | Example | `date_basis` | Path |
|---|---|---|---|
| 1 Explicit | "Inspection completed March 12." | `explicit` | Parsed directly |
| 2 Referenced | March 14 note: "Inspection was completed March 12." | `referenced` | Parsed directly; `artifact_date` = March 14, event date = March 12 |
| 3 Relative | March 14 note: "Inspection was completed two days ago." | `relative` | Model returns offset −2 anchored on `artifact_date`; Python computes March 12 |
| 4 Cross-artifact | "Repairs began three days after the inspection" (inspection dated elsewhere) | `cross_artifact` | Deferred to assembly |
| 5 Conflicting | Two artifacts give different inspection dates | any | Both extracted as-is; the conflict is caught in assembly |
| 6 Incomplete | A payment references an estimate no artifact contains | `unknown` | Kept undated; the gap is flagged in assembly |

The model is asked for the date phrase and the offset, not the final arithmetic, because "two business days before last Tuesday" style reasoning is where LLMs slip and code can be unit-tested.

---

## 6. Stage detail: timeline assembly (SG-4, Hitesh)

![6. Stage detail: timeline assembly (SG-4, Hitesh)](diagrams/pd-06-stage-detail-timeline-assembly.png)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart TD
    A["ExtractedEvents<br/>from every artifact"] --> B{"Excerpt found in<br/>artifact text?<br/>fuzzy match"}
    B -->|"yes"| B1["Store page and char offsets"]
    B -->|"no"| B2["Flag ungrounded"]
    B1 --> C["Cross-artifact dating<br/>date events anchored to other events"]
    B2 --> C
    C --> D["Candidate duplicate pairs<br/>same type and dates within a window,<br/>or one side undated"]
    D --> E{"Summary similarity"}
    E -->|"high"| F["Merge: union evidence<br/>flag merged_duplicate"]
    E -->|"borderline"| G["LLM adjudicates<br/>same real-world event?"]
    E -->|"low"| H["Keep separate"]
    G -->|"same"| F
    G -->|"different"| H
    F --> I{"Members disagree on<br/>date or amount?"}
    I -->|"yes"| J["Flag contradiction<br/>all values kept in conflicts"]
    I -->|"no"| K["Score confidence in code"]
    J --> K
    H --> K
    K --> L["Basic gap rules<br/>payment without estimate,<br/>referenced document missing"]
    L --> M["Assembled events<br/>ready for verification and ordering"]
```

</details>

Dedupe works in two passes because comparing every event with every other is wasteful and error-prone. Cheap rules first narrow the candidates (same type, nearby dates), then text similarity decides the clear cases, and the LLM is only consulted for the borderline band.

Confidence is computed, not asked for. Starting weights, to be tuned against eval results:

```python
from timeline_pipeline.schema import DateBasis, Flag, TimelineEvent

BASIS_PRIOR: dict[DateBasis, float] = {
    DateBasis.EXPLICIT: 0.95,
    DateBasis.REFERENCED: 0.90,
    DateBasis.RELATIVE: 0.80,
    DateBasis.CROSS_ARTIFACT: 0.70,
    DateBasis.INFERRED: 0.50,
    DateBasis.UNKNOWN: 0.30,
}


def score_confidence(event: TimelineEvent) -> float:
    score = BASIS_PRIOR[event.date_basis]
    if Flag.UNGROUNDED in event.flags:
        score *= 0.5
    if Flag.UNVERIFIED in event.flags:
        score *= 0.7
    if Flag.CONTRADICTION in event.flags:
        score -= 0.15
    independent_sources = len({ev.artifact_id for ev in event.evidence})
    score += min(0.03 * (independent_sources - 1), 0.06)
    return round(max(0.0, min(0.99, score)), 2)
```

---

## 7. Stage detail: retrieval verification (SG-5, Mehrshad)

![7. Stage detail: retrieval verification (SG-5, Mehrshad)](diagrams/pd-07-stage-detail-retrieval-verification.png)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart LR
    A["Doubtful event<br/>conflict, ungrounded,<br/>or low confidence"] --> B["Query<br/>summary + date_text"]
    B --> C["Embed with the SAME<br/>model used for indexing"]
    C --> D["Chroma top-k, about 8<br/>filtered to case_id"]
    D --> F["LLM verifier<br/>answer only from these chunks"]
    D -.->|"optional, only if eval shows a gain"| E["Reranker<br/>top 20 to 5"]
    E -.-> F
    F --> G{"Verdict"}
    G -->|"supported"| H["Attach chunk as evidence<br/>raise confidence"]
    G -->|"corrected"| I["Apply correction<br/>old value kept in conflicts"]
    G -->|"unsupported"| J["Flag unverified<br/>lower confidence, keep event"]
```

</details>

Only doubtful events take this path, which keeps verification cheap. Version 1 goes straight from Chroma's top results to the verifier; the dashed reranker path is tried only after a baseline exists, and stays only if the eval shows it improves verification. The `case_id` filter is non-negotiable: without it, a similar-sounding sentence from another case's police report could "confirm" an event. Nothing is ever deleted here; a reviewer sees an unverified event with a flag and decides.

---

## 8. Evaluation harness (SG-7)

![8. Evaluation harness (SG-7)](diagrams/pd-08-evaluation-harness.png)

<details>
<summary>Mermaid source</summary>

```mermaid
flowchart TD
    subgraph INPUTS["Inputs per case"]
        GT[("Ground truth<br/>data/vN/case/ground_truth.json")]
        PR[("Pipeline output<br/>runs/run_id/case/timeline.json")]
        BL[("Baseline output<br/>full-context single prompt")]
    end
    GT --> M["Match events one-to-one<br/>type + date distance + summary similarity<br/>Hungarian assignment"]
    PR --> M
    BL --> M
    M --> P1["Event precision, recall, F1"]
    M --> P2["Date accuracy<br/>exact and within 1 day"]
    M --> P3["Ordering accuracy<br/>Kendall tau"]
    M --> P4["Classification accuracy"]
    M --> P5["Evidence-link accuracy"]
    M --> P6["Flag recall<br/>contradiction, gap"]
    M --> P7["Hallucination rate<br/>unmatched, ungrounded predictions"]
    P1 & P2 & P3 & P4 & P5 & P6 & P7 --> AGG["Aggregate by level, line of business,<br/>model, prompt version"]
    AGG --> OUT["results.md + results.json"]
    AGG --> FAIL["Failure log for QA<br/>SG-10"]
```

</details>

Matching comes first because a predicted event and its ground-truth counterpart will never have identical wording. Each predicted event is paired with at most one ground-truth event using a combined similarity score; unmatched predictions count against precision (and are likely hallucinations), unmatched ground-truth events count against recall (missed events). Every metric is then computed on the matched pairs.

The baseline runs through the same harness. If full-context prompting matches the pipeline on small cases, that is a legitimate finding for the readout, and the pipeline's case rests on traceability, uncertainty handling, and scaling to larger cases. The same harness also answers the open questions: verification on or off, and reranker on or off.

`results.md` follows the lead's requested format:

| Case | Line | Level | Model | Prompt | Event F1 | Date acc. | Order τ | Type acc. | Evidence acc. | Winner |
|---|---|---|---|---|---|---|---|---|---|---|
| L1-03 | Auto | 1 | model-a | v2 | | | | | | |

---

## 9. Data model (SG-0)

![9. Data model (SG-0)](diagrams/pd-09-data-model.png)

<details>
<summary>Mermaid source</summary>

```mermaid
classDiagram
    class Case {
        +str case_id
        +list~Artifact~ artifacts
    }
    class Artifact {
        +str artifact_id
        +str filename
        +str mime_type
        +str text
        +list~Page~ pages
        +bool needs_ocr
    }
    class ArtifactExtraction {
        +date artifact_date
        +list~ExtractedEvent~ events
    }
    class ExtractedEvent {
        +str summary
        +EventType event_type
        +str date_text
        +date event_date
        +DatePrecision date_precision
        +DateBasis date_basis
        +RelativeDate relative
        +str excerpt
    }
    class TimelineEvent {
        +str event_id
        +date event_date
        +DateBasis date_basis
        +EventType event_type
        +str summary
        +str source
        +str source_excerpt
        +float confidence
        +list~Flag~ flags
        +list~Conflict~ conflicts
    }
    class Evidence {
        +str artifact_id
        +str excerpt
        +int page
        +int char_start
        +int char_end
    }
    class Timeline {
        +str case_id
        +str model
        +str prompt_version
        +list~TimelineEvent~ events
    }
    Case "1" --> "*" Artifact
    Artifact "1" --> "1" ArtifactExtraction : extraction
    ArtifactExtraction "1" --> "*" ExtractedEvent
    ExtractedEvent "*" --> "1" TimelineEvent : merged into
    TimelineEvent "1" --> "1..*" Evidence
    Timeline "1" --> "*" TimelineEvent
```

</details>

`Artifact` is the hand-off between Mehrshad's ingestion and Hitesh's extraction, and its `text` field is the single copy of each document that both chunking and extraction read. After that come two schemas, on purpose. `ArtifactExtraction` is what the LLM fills for one document; it is kept flat because small schemas extract more reliably. `TimelineEvent` is what assembly produces after grounding, merging, and scoring; the LLM never fills it directly.

```python
# timeline_pipeline/schema.py
from __future__ import annotations

from datetime import date, datetime
from enum import Enum

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.0"


class EventType(str, Enum):
    LOSS = "loss"
    CONTACT = "contact"
    INSPECTION = "inspection"
    ESTIMATE = "estimate"
    REPAIR = "repair"
    PAYMENT = "payment"
    DECISION = "decision"
    OTHER = "other"


class DateBasis(str, Enum):
    EXPLICIT = "explicit"              # Level 1: date stated with the event
    REFERENCED = "referenced"          # Level 2: later document restates the date
    RELATIVE = "relative"              # Level 3: "two days ago", resolved in code
    CROSS_ARTIFACT = "cross_artifact"  # Level 4: needs another artifact or event
    INFERRED = "inferred"              # model judgement, no direct statement
    UNKNOWN = "unknown"                # Level 6: event implied, date not establishable


class DatePrecision(str, Enum):
    DAY = "day"
    MONTH = "month"
    YEAR = "year"
    UNKNOWN = "unknown"


class Flag(str, Enum):
    CONTRADICTION = "contradiction"
    GAP = "gap"
    UNGROUNDED = "ungrounded"
    UNVERIFIED = "unverified"
    UNDATED = "undated"
    MISSING_ARTIFACT_DATE = "missing_artifact_date"
    MERGED_DUPLICATE = "merged_duplicate"


# ---- What the LLM returns for ONE artifact ----

class RelativeDate(BaseModel):
    offset_days: int = Field(description="Days from the anchor; 'two days ago' -> -2")
    anchor: str = Field(
        description="'artifact_date', or a short description of the event this date is relative to"
    )


class ExtractedEvent(BaseModel):
    summary: str = Field(description="One sentence, only facts stated in the text")
    event_type: EventType
    date_text: str | None = Field(description="Verbatim phrase that dates the event, or null")
    event_date: date | None = Field(description="Only when the text states a calendar date")
    date_precision: DatePrecision
    date_basis: DateBasis
    relative: RelativeDate | None = None
    excerpt: str = Field(description="Verbatim supporting text copied from the artifact")
    people: list[str] = Field(default_factory=list)
    amounts: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)


class ArtifactExtraction(BaseModel):
    artifact_date: date | None = Field(
        description="Date this document was written or sent, not the date of events in it"
    )
    events: list[ExtractedEvent]


# ---- What assembly produces ----

class Evidence(BaseModel):
    artifact_id: str
    excerpt: str
    page: int | None = None
    char_start: int | None = None
    char_end: int | None = None


class Conflict(BaseModel):
    attribute: str  # "event_date" | "amount" | "description"
    values: list[str]
    artifact_ids: list[str]


class TimelineEvent(BaseModel):
    event_id: str
    event_date: date | None
    date_precision: DatePrecision
    date_basis: DateBasis
    date_text: str | None
    event_type: EventType
    summary: str
    source: str  # primary artifact_id (Auto-Owners spec field)
    artifact_date: date | None
    source_excerpt: str
    evidence: list[Evidence] = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    flags: list[Flag] = Field(default_factory=list)
    conflicts: list[Conflict] = Field(default_factory=list)


class Timeline(BaseModel):
    schema_version: str = SCHEMA_VERSION
    case_id: str
    generated_at: datetime
    model: str
    prompt_version: str
    events: list[TimelineEvent]
```

---

## 10. Chat over the case (stretch, SG-12)

![10. Chat over the case (stretch, SG-12)](diagrams/pd-10-chat-over-the-case.png)

<details>
<summary>Mermaid source</summary>

```mermaid
sequenceDiagram
    actor R as Reviewer
    participant UI as Streamlit chat
    participant E as Embedding API
    participant V as Chroma
    participant K as Reranker, optional
    participant L as LLM

    R->>UI: Question about the case
    UI->>E: Embed question with the indexing model
    UI->>V: Top-k search filtered to case_id
    V-->>UI: Candidate chunks
    opt Reranker enabled after eval
        UI->>K: Rerank
        K-->>UI: Best chunks
    end
    UI->>L: Question, best chunks, timeline.json
    L-->>UI: Answer citing artifact and page
    UI-->>R: Answer with clickable citations
```

</details>

Chat reuses the Chroma index built in step 4, so it costs no extra ingestion work once the MVP exists. Passing `timeline.json` alongside the chunks lets it answer "what happened between the inspection and the first payment?" without re-deriving the timeline.

---

## 11. Code layout

Each box in the diagrams maps to one module with one owner, so the backend pair can work in parallel without merge conflicts.

```text
ao-timeline/
├── app/
│   └── streamlit_app.py    # SG-8   Srikar: UI only, imports timeline_pipeline
├── timeline_pipeline/
│   ├── schema.py           # SG-0   everyone: Pydantic models, Artifact contract
│   ├── config.py           #        model names, thresholds, prompt version, Chroma mode
│   ├── ingest/             # SG-1   Mehrshad: router, LlamaIndex readers, xlsx/json loaders
│   ├── index/              # SG-3   Mehrshad: chunker, embeddings, Chroma store adapter
│   ├── verify/             # SG-5   Mehrshad: retrieve, optional rerank, verifier
│   ├── extract/            # SG-2   Hitesh: LlamaIndex LLM (OpenRouter), cache, dates
│   ├── assemble/           # SG-4   Hitesh: grounding, dedupe, conflicts, confidence
│   ├── run.py              # SG-6   Hitesh: run_case(), JSON, JSONL, run report
│   └── __main__.py         # SG-6   Hitesh: CLI run, batch
├── eval/                   # SG-7   match.py, metrics.py, baseline.py, report.py
├── prompts/                #        extract_v1.md, verify_v1.md (data team tunes)
├── data/                   # SG-9   v1/<case_id>/ artifacts + ground_truth.json
├── runs/                   #        pipeline outputs (gitignored)
├── tests/                  # SG-11  loaders, dates, grounding, dedupe, schema
├── pyproject.toml
└── .env.example            #        OPENROUTER_API_KEY, CHROMA_API_KEY, ...
```

---

## 12. Architecture and stack decisions

Auto-Owners asked the team to choose and justify its design. These are the reasons to give.

**Interface: a standalone Streamlit app plus a command-line harness, both built on one shared Python package.** The harness exists because evaluation is a batch job: scoring a prompt change means re-running sixty-plus cases across six levels and several models, and nobody should click through a UI to do that. The web app exists because the reviewer's job is visual: scan the timeline, click an event, check the highlighted source. Putting all logic in the shared package means the demo and the metrics come from identical code. An extension was rejected because there is no host application to extend; the project is explicitly not integrated into Auto-Owners' systems.

**No separate API server for the MVP (FastAPI deferred; still open for team discussion).** Streamlit is already Python, so it calls `run_case()` in-process. A FastAPI service would need a second host, since Streamlit Community Cloud runs only Streamlit apps; it would need its own secrets; and it would need background jobs with polling, because processing a case makes many LLM calls and can outlast an ordinary web request. That is real work that doesn't move the MVP forward. If the frontend ever leaves Streamlit, `run_case()` is already the function an endpoint would wrap.

**One framework: LlamaIndex.** It covers chunking, indexing, retrieval, and structured output with Pydantic, so the pipeline needs nothing from LangChain. Two frameworks would mean two abstractions over the same LLM calls and two sets of version upgrades.

**Vector store: Chroma.** A local Chroma database on disk during development and Chroma Cloud for the deployed app, with the same code in both places; LlamaIndex's Chroma integration is mature. Two settings matter: chunk IDs are built from the artifact ID and chunk number (LlamaIndex's defaults are random and would duplicate chunks on every re-index), and the embedding model is set explicitly so nothing falls back to Chroma's built-in default.

**Extraction: every document read in full; retrieval only verifies.** Retrieving top-k chunks and extracting from those can silently skip documents whose chunks don't rank. Reading each document whole guarantees coverage, and retrieval is kept for what it is good at: checking doubtful events and answering chat questions.

**Reranker: optional.** It is one more paid service to configure. It is added only after the baseline exists and only if the eval shows it improves verification.

**OCR: Azure Document Intelligence, after the MVP.** It handles handwriting well, which open-source OCR does poorly. Billing is per page, and at this project's volume the cost is cents; Azure for Students credit may cover it entirely.
