# Demo script: three cases, no model calls

*Draft, 2026-11-29, for issue #27. Each case opens a saved run, so the demo costs nothing and works without the OpenRouter key. Plan about 2 minutes per case.*

| # | Case | Level | What it shows | Score |
|---|---|---|---|---|
| 1 | Auto Claim 7 | 1 | A real-looking claim in 5 formats, with a photo read by OCR. One click shows the exact lines behind a payment | Recall 100% |
| 2 | Level 2 Claim Packet 27 | 2 | 15 documents, 5 of them images read by OCR, become 6 events. The loss is told by 5 documents and appears once | F1 100% |
| 3 | Level 4 Claim Packet 25 | 4 | Dates that only another document gives: "on the same day as that inspection", "3 calendar days after the start date" | F1 97% |

## Set up

The three saved runs are in `runs/demo/showcase/`. `runs/` is not in git, so rebuild the folder on another computer with the commands at the end.

Start the API in one terminal and the UI in another (`docs/RUNNING.md`, section 2). Start the UI with the demo folder:

```powershell
$env:DEMO_RUNS_DIR = "C:\path\to\claims-timeline-generator\runs\demo\showcase"
uv run --env-file .env streamlit run frontend/frontend.py
```

To open a case, click **Add a case from this computer**, stay on **Open saved run (no model call)**, pick the case and click **Open saved run**.

## 1. Auto Claim 7: every event shows its source

1. Open `1_auto_claim_7_level_1`. Point at the sidebar: a PDF, a Word file, a text transcript, a spreadsheet and a photo. The photo is labelled as read by OCR.
2. Scroll the timeline. Each event has its date, type and confidence. Undated events stay apart at the end, so nothing is guessed.
3. In **Search**, type `repair payment`. Click **Evidence · 2 passages**.
4. Say: "Two documents mention this payment, and each one opens with the exact lines highlighted."

## 2. Packet 27: 15 documents, one clean timeline

1. Open `2_packet_27_level_2`. Point at the 15 sources, 5 of them images.
2. The timeline has 6 events, and AO's answer key has the same 6.
3. Open the evidence of the loss on July 11, 2026. It lists 5 documents.
4. Say: "Five documents tell the same collision. The pipeline merges them into one event and keeps every source."

## 3. Packet 25: dates from another document

1. Open `3_packet_25_level_4`.
2. Find "Temporary protective measures were installed on the same day as inspection INSP-025-A." Its document gives no date. The pipeline found the inspection in another document and dated both July 27, 2026.
3. Find "Work for WO-025-B was completed 3 calendar days after the start date." The work order started on July 29, so the pipeline dates the completion August 1, 2026.
4. Say: "The model never does the date math. It reports the words, and code works out the date, so every date can be traced."
5. If someone asks about mistakes: "Site photographs were cataloged" shows as `other`. AO's key calls it an inspection (`docs/FAILURE_MODES.md`, failure mode 2).

## Backup video

Record the three cases in this order with the screen recorder. Keep the browser at 100% zoom and the window at 1500 x 1000 or larger.

## Rebuild the demo folder

Run each case again from the saved answers in `.cache/`. The fake key makes sure that nothing is paid for: a cache miss stops with an error instead of a model call. Use PowerShell, and run one command per case:

```powershell
$env:TIMELINE_OCR = "1"; $env:TIMELINE_PROMPT_VERSION = "extract_v3"; $env:OPENROUTER_API_KEY = "not-a-real-key"; $env:TIMELINE_EXTRACTION_MODEL = "openai/gpt-6.1-sol"
uv run python -m timeline_pipeline run "data/v1/level_1/Auto Claim 7" --batch-key level_1 --has-header --out runs/demo/showcase/1_auto_claim_7_level_1
uv run python -m timeline_pipeline run "data/v1/level_2_packet_e/Level 2 Claim Packet 27" --batch-key level_2_packet_e --has-header --out runs/demo/showcase/2_packet_27_level_2
uv run python -m timeline_pipeline run "data/v1/level_4_packet_d/Level 4 Claim Packet 25" --batch-key level_4_packet_d --has-header --out runs/demo/showcase/3_packet_25_level_4
```

Close that terminal afterwards, so the fake key isn't used for a real run. The cache must hold these documents. That is true on the computer that ran the evaluation, and Docker shares the same `.cache/`.
