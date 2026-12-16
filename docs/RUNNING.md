# Running the app on your computer

A step-by-step guide for Windows (PowerShell, or the terminal inside VS Code). It covers starting
the app, opening a saved run for free, uploading a claim, reading images with OCR, and what each
warning means. The README has the short version; this is the one to follow the first time.

## What costs money

| Action | Cost |
|---|---|
| Starting the app, opening a saved run, searching, viewing evidence | Free |
| Uploading documents | Free (with OCR on: free Azure tier, 500 pages a month shared by the team) |
| **Generate timeline** | About $0.01 per document **not seen before**. Answers are saved in `.cache/`, so documents the pipeline already read cost nothing |
| **Also verify doubtful events…** box when generating | About $0.005 per doubtful event, on top of the above |

## Before you start

- **git**, and a copy of the project: `git clone https://github.com/SrikarC6/claims-timeline-generator.git`.
- **uv**, which installs Python and every package for you:
  [install uv](https://docs.astral.sh/uv/getting-started/installation/). The project needs Python 3.12 or newer;
  `uv sync` gets it if your computer doesn't have it.
- **Docker Desktop**, only if you want to use Docker instead of two terminals (section 2).
- The keys you need depend on what you want to do:

| To do this | Put these in `.env` |
|---|---|
| Start the app, open saved runs, upload documents | Nothing |
| **Generate timeline** | `OPENROUTER_API_KEY` and `TIMELINE_EXTRACTION_MODEL` (an OpenRouter model name). Without a model, generating fails with `no extraction model: set TIMELINE_EXTRACTION_MODEL` |
| **Also verify doubtful events** and **Ask a question** | `PINECONE_API_KEY` too |
| Read images with OCR | `AZURE_DOCINTEL_ENDPOINT` and `AZURE_DOCINTEL_KEY`. Create them with `powershell -ExecutionPolicy Bypass -File scripts\setup_azure_ocr.ps1`. No Azure keys: leave OCR off |

Ask the team for the keys. Never commit `.env`.

## 1. One-time setup

Open a terminal in the project folder. In VS Code press **Ctrl + `**; in PowerShell run
`cd C:\path\to\claims-timeline-generator`. Then:

```powershell
uv sync                                     # install everything (again after pulling new code)
Copy-Item .env.example .env                 # only if you have no .env yet; then fill in the keys
uv run python -m unittest discover tests    # optional check, about 2-3 minutes, no paid calls
```

The test run ends with `OK`. Lines saying `missing ScriptRunContext! This warning can be ignored`
are normal: some tests load the UI code without a browser.

## 2. Start the app: two terminals, both left running

The app is two programs: the **API** (the backend, which stores cases and runs the pipeline) and
the **UI** (the web page). Each needs its own terminal, because a running server keeps its
terminal busy. In VS Code, click **+** in the terminal panel to open a second one.

**Terminal 1, the API.** With OCR on (recommended, so images get read; it needs the Azure keys,
see "Before you start"; without them, leave out `$env:TIMELINE_OCR = "1";`):

```powershell
$env:TIMELINE_OCR = "1"; uv run --env-file .env uvicorn backend.api:app --reload
```

Wait for `Uvicorn running on http://127.0.0.1:8000`.

**Terminal 2, the UI:**

```powershell
uv run --env-file .env streamlit run frontend/frontend.py
```

Wait for `Local URL: http://localhost:8501`, then open **http://localhost:8501** in the browser.
The very first time Streamlit runs on a computer, it asks for an email address and waits. Press
**Enter** to skip it (or add `--server.headless true` to the command).

To stop the app, press **Ctrl + C** in each terminal.

Notes:
- `http://127.0.0.1:8000` is the API, not a web page; opening it shows `{"detail":"Not Found"}`,
  which is normal. Use http://127.0.0.1:8000/health to check it is up, or http://127.0.0.1:8000/docs
  to see its endpoints.
- To have OCR on every time without typing `$env:TIMELINE_OCR = "1"`, set `TIMELINE_OCR=1` in
  `.env`. A value set in the terminal wins over the one in `.env`.
- Other ports (if 8000 or 8501 is taken): start the API with `--port 8100` at the end, start the UI
  with `--server.port 8601` at the end, and before starting the UI run
  `$env:API_URL = "http://127.0.0.1:8100"` in Terminal 2, so the UI finds the API.
- Docker instead of two terminals: `docker compose up -d --build` (UI on http://127.0.0.1:8502,
  API on http://127.0.0.1:8001). Start Docker Desktop first. OCR is on, the containers reuse the
  answers saved in `.cache/` (cached documents cost nothing), and the saved runs in
  `runs\output\level_1\ocr_on` appear in the **Saved runs** list. To list another run folder, run
  `$env:CLAIMS_DEMO_RUNS = "./runs/output/level_2_packet_a/ocr_on"` before `docker compose up`.
  In a fresh clone that folder doesn't exist, so the list is empty (see section 3).
  `$env:CLAIMS_API_PORT` and `$env:CLAIMS_UI_PORT` change the two ports.

## 3. Open a saved run (free, the best way to demo)

A saved run is a folder that holds `case.json` and `timeline.json`. Every
`python -m timeline_pipeline run` or `batch` writes one, under `runs/output/<batch>/<case>/`.

1. On the home page, click the **Add a case from this computer (developer tool)** bar (not the blue
   **New case** button). It shows only on a local UI. The deployed app (with `APP_PASSWORD`) hides it;
   `UI_DEV_TOOLS=1` shows it anyway, and `UI_DEV_TOOLS=0` hides it locally.
2. Stay on the **Open saved run (no model call)** tab.
3. Paste a run folder into **Or a saved run folder path**, for example
   `C:\path\to\claims-timeline-generator\runs\output\level_1\ocr_on\Auto Claim 7`.
4. Click **Open saved run**. Opening the same run again replaces the earlier copy.

To get a list to pick from instead of pasting a path, start the UI with the runs folder set:

```powershell
$env:DEMO_RUNS_DIR = "C:\path\to\claims-timeline-generator\runs\output\level_1\ocr_on"
uv run --env-file .env streamlit run frontend/frontend.py
```

`runs/` is not in git, so a fresh clone has no saved runs until someone runs the pipeline. Ask the
team for a zip of a run folder (issue #27 lists the demo runs), unzip it anywhere, and paste that path.

**A good thing to show:** open **Auto Claim 5**, type `repair payment` in the timeline's **Search**
box, then click **Evidence · 2 passages** on the payment. Both documents that mention the payment open, with the
exact lines highlighted. The **Evidence** tab shows one event next to its whole document.

## 4. Upload a claim and generate its timeline

1. Click **New case**, type a **Case name**, and add the documents (files, a `.zip`, or a whole
   folder). Click **Create case**. You can add more later in the left sidebar.
   Leave **First row of a CSV is column names** ticked unless a spreadsheet has no header row.
   **Leave out README files** stays ticked for test packets.
   Documents are read **when they are uploaded**, so OCR has to be on in Terminal 1 *before*
   uploading images (see section 2). A document already in the case (same bytes) is not added again.
2. Open the **Generate** tab. It shows how many documents go to the model and the estimated cost.
3. Leave **Advanced: model and verification → Also verify doubtful events…** unticked unless you want
   the double-check (it costs extra). The same section holds the model: a searchable list whose first
   choice, **Backend default (…)**, is the model set in `.env`.
4. Click **Generate the timeline**. A bar above the tabs shows which document is being read.
   **Cancel run** stops before the next document and keeps the saved timeline. You can leave the page;
   the run goes on in the backend.

## 4b. Review the events

1. Type your name in **Reviewer** above the timeline.
2. On a card, open **Review**: **Confirm**, **Reject**, or change the date, type or summary and click
   **Save edit**. Each decision is saved with your name and the time. The model's own values stay
   (shown as "The model said: ...").
3. Rejected events are hidden. Pick **Rejected** in **Decision** to see them; **Undo the decision**
   removes a decision.
4. **What the tags mean** explains every tag. The **Data** tab downloads CSV, Markdown, a printable
   page (open it, then print or save as PDF), and the decisions.

## 4c. Change the look (optional)

The app has three looks. The default is dark. The other two need a second env file, which also sets
Streamlit's own colours:

```powershell
uv run --env-file .env --env-file .env.editorial streamlit run frontend/frontend.py --server.port 8607
uv run --env-file .env --env-file .env.autoowners streamlit run frontend/frontend.py --server.port 8608
```

With Docker, add the same `--env-file` to `docker compose up -d --build`.

Started with either light env file, a **Look** dropdown in the page header switches between
**Editorial** and **Auto Owners** without restarting. The choice is saved by the backend, so it
survives a restart, and it wins over `UI_THEME` on the next start. To change the default again,
reset `theme` in `storage/settings.json` (or pick in the dropdown). It is one setting for every
reviewer.

**Auto Owners** has a **Dark mode** switch in the page header; **Monochrome Editorial** is light
only, and the switch disappears when it is selected. Streamlit reads its own widget palette when the
server starts, so the two light files are still the way to start; on a dark start-up the dropdown is
hidden (the light stylesheets would be unreadable over the dark palette). On the Azure deployment,
`deploy_azure.ps1 -Theme autoowners` (or `editorial`) does the same.

## 5. Messages you may see, and what to do

| Message | What it means | What to do |
|---|---|---|
| `Can't reach the backend at http://127.0.0.1:8000` | The UI is running but the API isn't | Start Terminal 1 (section 2), then click **Try again** |
| Browser: `ERR_CONNECTION_REFUSED` at `localhost:8501` | The UI isn't running | Start Terminal 2 (section 2), then refresh |
| `{"detail":"Not Found"}` at `127.0.0.1:8000` | You opened the API, not the UI. It's working | Open http://localhost:8501 instead |
| `<image>.jpg: needs OCR` | The API was started without OCR, so the image wasn't read | Stop Terminal 1, start it again with `$env:TIMELINE_OCR = "1"; ...`, then click **Remove** → **Yes, remove it** on the image and upload it again |
| `<file>.csv: Header setting not specified; all rows were preserved without header labels` | The CSV was uploaded without the header setting (before the **First row of a CSV is column names** box existed), so columns are labelled `column 1`, `column 2`, … Nothing is lost | Click **Remove** → **Yes, remove it** on the CSV and upload it again with the box ticked |
| **Status: Partial** with "1 ingestion warning" | A run is marked partial whenever an upload had a warning, such as the CSV one above | Open **This run is partial** to read the note; if it's only the CSV header warning, the timeline is complete |
| `address already in use` / port in use | An old copy of the API or UI is still running, or another program uses the port | Press **Ctrl + C** in the terminal running it (or close that terminal), then start it again. Or use other ports (section 2, Notes) |
| **Unverified** on every event | The optional double-check wasn't run | Nothing; tick **Also verify doubtful events…** when generating if you want it |
| **Undated** section with low confidence | Events the documents give no clear date for are kept apart rather than guessed | Nothing; this is intended |
