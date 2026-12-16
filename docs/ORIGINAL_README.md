# claims-timeline-generator
MSU AI Club X Auto-Owners Client Project FS26

Builds an evidence-grounded timeline from a claim's documents.

## Repo map

```
backend/            FastAPI app (api.py), case storage (storage.py), the UI's HTTP client (client.py)
frontend/           Streamlit UI; frontend.py is the entry point
  assets/           styles.css and the logo
timeline_pipeline/  the pipeline: schema.py (shared contracts), ingest/, extraction/,
                    assembly/, retrieval/ (Pinecone search), and the CLIs
eval/               AO ground-truth import and scoring scripts
prompts/            versioned extraction prompts
scripts/            one-off setup scripts (setup_azure_ocr.ps1 creates the free OCR resource)
tests/              unit and acceptance tests (code only); tests/fixtures/ holds their small inputs
docs/               ARCHITECTURE.md (architecture and stack decisions, for AO), PROJECT.md, sub_goals.md / .pdf, diagrams
data/samples/       developer examples (Auto Claim 1 fixture, demo timelines), not AO ground truth
data/v1/            AO packets extracted to case folders, one ground_truth.json per case
                    (level_5_dev/, level_6_dev/: developer-made cases, see data/generated/TRAPS.md)
data/generated/     build_level5_6.py, which makes those Level 5/6 cases
reference/test_data/  AO's original files, kept byte for byte (all test data lives here):
  level_1/          Auto Claim N/, Property Claim N/; answer_keys/, test_cases/ and results/ from the data team
  level_2/ … level_4/  Packet X/Packets/*.zip + Packet X/Ground Truth/*.csv
                    (some batches also have AO's packet index or master ground truth CSV)
```

Not tracked: `storage/` (backend cases), `runs/` (CLI and eval output), `.cache/` (model, embedding
and OCR caches, saved demo runs), `.env`.

## Setup

Needs [uv](https://docs.astral.sh/uv/). Copy `.env.example` to `.env` and fill in the keys.

```
uv sync
uv run python -m unittest discover tests
```

The tests make no model, Pinecone or Azure calls. GitHub Actions runs them on every push and pull
request (`.github/workflows/tests.yml`).

## Run the app

With Docker (UI on http://127.0.0.1:8502, API on http://127.0.0.1:8001):

```
docker compose up -d --build
```

Start Docker Desktop first. Saved runs in `runs/output/level_1/ocr_on/` show up under **Add a case from
this computer → Open saved run** (set `CLAIMS_DEMO_RUNS` to list another run folder). Opening one makes no
model calls. The containers share the local `.cache/` (model, OCR and embedding answers), so documents
already read cost nothing, and the API reads uploaded images with OCR (`CLAIMS_OCR=0` turns it off).

Without Docker, start the API and the UI in **two separate terminals** and leave both running
(PowerShell; drop `$env:TIMELINE_OCR = "1";` to keep OCR off):

```
# terminal 1: the API
$env:TIMELINE_OCR = "1"; uv run --env-file .env uvicorn backend.api:app --reload
# terminal 2: the UI, then open http://localhost:8501
uv run --env-file .env streamlit run frontend/frontend.py
```

Uploads are read when they are uploaded, so OCR has to be on in the API before you upload images.
API docs are at http://127.0.0.1:8000/docs. Optional demo cases: `uv run python frontend/seed_demo.py`.
Step-by-step guide, costs, and what each warning means: [docs/RUNNING.md](docs/RUNNING.md).

## Run the pipeline

```
uv run --env-file .env python -m timeline_pipeline run "reference/test_data/level_1/Auto Claim 1" --has-header --model <slug>
uv run --env-file .env python -m timeline_pipeline batch data/v1/level_2_packet_a --has-header --model <slug>
uv run python -m timeline_pipeline.replay_case <saved-run> --links <reviewed-links.json> --out <folder>
uv run python -m timeline_pipeline.assembly.demo --out <folder>
```

`run` and `batch` call the model and write to `runs/output/` unless `--out` is given. `replay_case`
and the assembly demo make no model calls. `batch --run-id <name>` keeps a run apart
(`runs/output/<batch>/<name>/`) so runs can be compared.

Options for `run`, `batch` and `run-stored` (all off by default):

| Option | What it does | Cost |
|---|---|---|
| `--via-pinecone` | store the case in Pinecone, read it back, extract from the database copy | embeddings only |
| `--rag [--top-k N]` | the model reads only passages Pinecone searches return | as a normal run |
| `--verify` (or `TIMELINE_VERIFY=1`) | SG-5: check low-confidence or contradictory events against passages searched in Pinecone | one model call per doubtful event |
| `TIMELINE_OCR=1` | read images and scanned PDF pages with Azure Document Intelligence (free F0 tier; set it up with `scripts/setup_azure_ocr.ps1`) | free tier: 500 pages a month |

Responses are cached (`.cache/extraction`, `.cache/ocr`), so re-running a case only pays for
documents whose text, prompt or model changed. Assembly steps that pipeline runs turn on, each with
an env var to turn it off, are listed in `AGENTS.md`.

Retrieval (Pinecone, needs `PINECONE_API_KEY` and `OPENROUTER_API_KEY`):

```
uv run --env-file .env python -m timeline_pipeline.retrieval index "reference/test_data/level_1/Auto Claim 1" --batch-key level_1 --has-header --exclude README_Level_1_Explicit.txt
uv run --env-file .env python -m timeline_pipeline.retrieval search "reference/test_data/level_1/Auto Claim 1" "When was the vehicle inspected?" --batch-key level_1 --has-header --exclude README_Level_1_Explicit.txt
```

## Evaluate

```
uv run python -m eval.import_ao_packets            # every AO batch in reference/test_data -> data/v1
uv run python -m eval.import_mint_keys             # the data team's answer keys -> data/v1/level_1, mint_test_cases
uv run python -m eval.score <answer_key.json> <model_reply.json>
uv run python -m eval.compare_runs <run_id> [<run_id> ...]
uv run python -m eval.failure_log <run_id>
uv run --with pdfplumber python -m eval.make_cases_csv
uv run python -m eval.make_report
```

`import_ao_packets` unzips each packet into `data/v1/<batch>/<packet>/` with its `ground_truth.json`
(add `--repair-l3-dates` to rebuild Level 3's dates). The scoring scripts write to
`runs/eval/`; put model replies in `runs/eval/results/raw/<prompt>/<model>/<case>.json`.

- `compare_runs` scores `batch --run-id` runs side by side against every answer key in `data/v1`: by level,
  by line of business, with the prompt version and model each run used. Matching is one-to-one and
  maximises the total score; columns include recall, precision, F1, date, type, evidence, extra events,
  and contradictions / gaps caught (Levels 5-6).
- `failure_log` counts one run's failures by category and level (missed, wrong date, wrong type, extra,
  broken evidence, ungrounded, possible bad merge, missed contradiction / gap), with examples.
- Level 3's AO answer key gives every event the same date; see `AGENTS.md` before trusting Level 3 scores.
The old `python3 make_report.py`-style commands in `reference/test_data/scripts/` still work.

See `AGENTS.md` for the data contracts and `docs/PROJECT.md` for scope and decisions.
