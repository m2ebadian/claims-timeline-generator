# Claims Timeline Generator

Evidence-backed insurance claim timelines, document retrieval, and case Q&A.

Built as an **MSU AI Club × Auto-Owners proof of concept**. This is Mehrshad Bagherebadian's public portfolio copy of a collaborative team project. It is not an Auto-Owners production system.

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?logo=streamlit&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)

## Showcase awards

Our team received **Most Technical** and **Best Use of AI** at the MSU AI Club showcase, earning **$500** for the project.

<img src="docs/assets/awards/most-technical-best-use-of-ai.png" alt="Original certificates recognizing the Auto-Owners project for Most Technical and Best Use of AI" width="780">

## What it does

A claim can span reports, emails, estimates, invoices, and scanned documents. The application extracts events from those files, assembles a chronological timeline, and keeps the source passages available for review.

- Ingest PDF, DOCX, CSV, TXT, images, folders, and ZIP archives.
- Read images and scanned PDF pages with optional Azure Document Intelligence OCR.
- Extract structured events through OpenRouter and validate responses with Pydantic.
- Resolve supported date references, merge duplicate accounts, flag selected conflict patterns, and calculate provisional confidence scores in Python.
- Inspect evidence and confirm, edit, or reject events through a Streamlit interface backed by FastAPI.
- Search case-scoped documents using LlamaIndex and Pinecone, with source-checked Q&A and optional event verification.
- Save cases, reports, review decisions, and model-response caches for repeatable runs.

## My contributions

I worked on multi-format ingestion and FastAPI integration; UUID-based document identity and validation; evidence grounding, date handling, duplicate policies, confidence scoring and timeline/report output; LlamaIndex and Pinecone retrieval; passage validation and indexing freshness; targeted contradiction and unconfirmed-assignment rules; and Docker/Azure deployment with GitHub Actions.

These contributions build on the team's shared schemas, extraction, prompt engineering, OCR integration, datasets, evaluation, and UI work. See [Credits](CREDITS.md) for attribution and snapshot provenance.

## Application walkthrough

Screenshots from the Azure-deployed proof of concept using synthetic claim documents.

### Visual claims timeline

Chronological event cards group the loss, inspections, estimates, repairs, and decisions by date.

![Visual claims timeline](docs/assets/screenshots/01-visual-timeline.jpg)

<details>
<summary><strong>Source evidence and merged accounts</strong></summary>

Expand an event to inspect highlighted passages from its supporting documents. Merged events retain multiple evidence links for comparison and review.

![Source evidence and merged accounts](docs/assets/screenshots/02-source-evidence.jpg)

</details>

<details>
<summary><strong>RAG-powered case Q&A</strong></summary>

Ask natural-language questions using LlamaIndex and Pinecone retrieval. Answers draw from the case's documents and pass a verbatim source-quote check before display.

![RAG-powered case question answering](docs/assets/screenshots/03-rag-case-qa.jpg)

</details>

<details>
<summary><strong>Claim review dashboard</strong></summary>

Inspect document and event counts, processing status, and run costs. Filter the timeline by type, source, flags, or confidence and record reviewer decisions.

![Claim review dashboard](docs/assets/screenshots/04-claim-review-dashboard.jpg)

</details>

<details>
<summary><strong>Case workspace</strong></summary>

Create a claim or reopen a saved run from a searchable workspace showing source counts, extracted events, and review indicators.

![Case management workspace](docs/assets/screenshots/05-case-workspace.jpg)

</details>

## Architecture

### Technology stack and deployment

![Technology stack and Azure deployment](docs/assets/01-technology-deployment.png)

### Claim processing and retrieval

![Claim processing and retrieval](docs/assets/02-application-flow.png)

The normal extraction path reads each document. Retrieval is used when indexing/search, RAG mode, Q&A, or optional verification is requested; uploading a file does not imply it has already been indexed. The diagrams describe the team's deployed proof of concept. Azure deployment in this public copy is opt-in and requires your own resources and identity configuration.

## Run locally

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). Docker Desktop is optional.

```powershell
uv sync --frozen
Copy-Item .env.example .env
```

Fill in `OPENROUTER_API_KEY` and `TIMELINE_EXTRACTION_MODEL` for extraction. Pinecone retrieval/Q&A additionally needs `PINECONE_API_KEY`. OCR needs `AZURE_DOCINTEL_ENDPOINT`, `AZURE_DOCINTEL_KEY`, and OCR enabled before uploading images. Use a model identifier available to your OpenRouter account.

```powershell
docker compose up -d --build
```

Open the UI at **http://localhost:8502** and API docs at **http://localhost:8001/docs**. Processing documents and asking questions can incur provider charges. Keys are supplied locally and are not included in this repository.

Without Docker, use two terminals:

```powershell
# API
uv run --env-file .env uvicorn backend.api:app --reload
# UI, in another terminal
uv run --env-file .env streamlit run frontend/frontend.py
```

Enable `TIMELINE_OCR=1` in the API environment before uploading images if OCR credentials are configured. See the [running guide](docs/RUNNING.md) for configuration, CLI commands, and warnings.

## Tests and evaluation

```powershell
uv run python -m unittest discover tests
```

The offline tests use scripted clients and do not call OpenRouter, Pinecone, or Azure. Evaluation tools support timeline precision/recall/F1, date/type/evidence accuracy, and saved-answer Q&A scoring. [Evaluation commands and repository map](docs/ORIGINAL_README.md) describe the existing harness and test packets.

## Limits

- A matching source excerpt establishes traceability, not semantic correctness.
- Ambiguous references, repeated occurrences, conflicts, and poor OCR can affect results.
- Confidence scores are rule-based review aids, not calibrated probabilities.
- Some Level 5/6 checks are report-only or still need model-output benchmarking.
- Benchmark results depend on answer-key granularity and labeling; this README makes no blanket accuracy or zero-hallucination claim.

## Deployment

The container deployment targets Azure Container Apps, Azure Container Registry, Azure Files, and optional Document Intelligence. [Deployment setup](docs/AUTO_DEPLOY.md) explains the required repository variables and OIDC trust. Public-copy deployments are disabled until explicitly enabled; the team's production resources are not configured here.

## Team and provenance

Developed collaboratively by MSU AI Club members for the Auto-Owners project. See [CREDITS.md](CREDITS.md). This repository starts from a clean source snapshot rather than copying the private repository's Git history. Team members retain credit for their contributions.

The upstream snapshot has no repository-wide license file. This copy does not add a new license or change ownership. Third-party names, logos, and assets remain the property of their respective owners.
