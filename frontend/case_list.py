# Home screen: the case list, plus opening a saved CLI run or processing a case on this computer.

import html
import os
from pathlib import Path

import streamlit as st

from backend.models import MAX_TITLE_CHARS
from review import format_date, plural
from shared import (ALLOWED_EXTENSIONS, api, call, case_list, dev_tools_enabled, forget_case_list, model_picker,
                    open_case, render_logo_link, render_mode_toggle, send_uploads, show_flash)
from timeline_pipeline.run_case import CASE_FILE, START_ERRORS, TIMELINE_FILE, case_name, process_case
from timeline_pipeline.ui_store import load_saved_run

# compose.yaml mounts .cache/sg4-real here
DEMO_RUNS_DIR = Path(os.getenv("DEMO_RUNS_DIR", "/demo-runs"))


SORTS = ["Newest first", "Oldest first", "Name A–Z", "Most to review"]


@st.dialog("New case")
def new_case_dialog() -> None:
    title = st.text_input("Case name", placeholder="e.g. Auto Claim 13 (blank: the zip or folder name)", key="new_title",
                          max_chars=MAX_TITLE_CHARS)
    files = st.file_uploader("Documents (optional): PDF, DOCX, CSV, TXT, images, or a .zip of them",
                             type=ALLOWED_EXTENSIONS, accept_multiple_files=True, key="new_files") or []
    folder = st.file_uploader("Or a whole folder (sub-folders too)", type=ALLOWED_EXTENSIONS[:-1],
                              accept_multiple_files="directory", key="new_folder") or []
    has_header = st.checkbox("First row of a CSV is column names", value=True, key="new_has_header")
    skip_readme = st.checkbox("Leave out README files", value=True, key="new_skip_readme",
                              help="Test packets include a README with the packet rules and sometimes the answers. "
                                   "It isn't claim evidence, so it's left out (also inside zips and folders).")
    st.caption("You can add more documents later in the Sources panel.")
    if st.button("Create case", key="create_timeline", type="primary", width="stretch"):
        guess = ""
        if files and files[0].name.lower().endswith(".zip"):
            guess = files[0].name[:-4]
        elif folder:
            guess = folder[0].name.replace("\\", "/").split("/")[0] if "/" in folder[0].name.replace("\\", "/") else ""
        case_id = call("create the case", api().create_case, title.strip() or guess.replace("_", " ")[:MAX_TITLE_CHARS] or "Untitled case")
        forget_case_list()
        if case_id:
            if files or folder:
                with st.spinner("Uploading and reading the documents..."):
                    send_uploads(case_id, [(f.name, f.getvalue()) for f in files],
                                 [(f.name, f.getvalue()) for f in folder], has_header, skip_readme)
            open_case(case_id)


def saved_run_choices() -> list[Path]:
    try:
        folders = sorted(p for p in DEMO_RUNS_DIR.iterdir() if p.is_dir())
    except OSError:
        return []
    return [p for p in folders if (p / CASE_FILE).is_file() and (p / TIMELINE_FILE).is_file()]


def import_and_open(title, case, timeline, run_report) -> None:
    case_id = call("save the run as a case", api().import_run, title, case, timeline, run_report)
    forget_case_list()
    if case_id:
        open_case(case_id)


def render_saved_run_tab() -> None:
    st.caption("Shows a timeline the pipeline already produced. **No model calls.** "
               "Opening the same run again replaces the earlier copy.")
    choices = saved_run_choices()
    picked = None
    if choices:
        picked = st.selectbox(
            f"Saved runs in {DEMO_RUNS_DIR}", choices, format_func=lambda p: p.name, key="saved_pick",
        )
    path_text = st.text_input(
        "Or a saved run folder path", placeholder="/demo-runs/auto_claim_1", key="real_path",
    ).strip().strip('"')

    if st.button("Open saved run", type="primary", key="real_open_saved"):
        folder = path_text or (str(picked) if picked else "")
        if not folder:
            st.error("Pick a saved run or enter the path of a run folder (it holds case.json and timeline.json).")
            return
        try:
            title, case, timeline, run_report = load_saved_run(folder)
        except FileNotFoundError:
            st.error(f"No saved run in {folder}: it needs case.json and timeline.json from "
                     "`python -m timeline_pipeline run`.")
            return
        except START_ERRORS as error:
            st.error(f"Couldn't read the saved run in {folder}: {error}")
            return
        import_and_open(title, case, timeline, run_report)


def render_process_tab() -> None:
    st.caption("Runs ingestion and extraction on a case folder or .zip. "
               "**Calls the model once per document**; this can take minutes and costs money.")
    path_text = st.text_input(
        "Case folder or .zip on this computer", key="process_path",
        placeholder="reference/test_data/level_1/Auto Claim 1",
    ).strip().strip('"')
    with st.expander("Advanced: model"):
        model = model_picker("real_model")
    exclude = st.text_input(
        "File to leave out (optional)", placeholder="README_Level_1_Explicit.txt", key="real_exclude",
    ).strip()
    has_header = st.checkbox("First CSV row is a header", key="real_has_header")

    if st.button("Process case (calls the model)", key="real_process"):
        if not path_text:
            st.error("Enter the path of a case folder or .zip first.")
            return
        try:
            with st.spinner("Processing the case, this can take a few minutes..."):
                run = process_case(
                    path_text, model=model or None, has_header=True if has_header else None,
                    exclude=[exclude] if exclude else [],
                )
        except START_ERRORS as error:
            st.error(f"The case wasn't processed: {error}")
            return
        except Exception as error:  # a failed model call must not crash the page
            st.error(f"The run failed: {type(error).__name__}: {error}. Nothing was saved.")
            return
        import_and_open(case_name(Path(path_text)), run.case, run.timeline, run.run_report)


def render_case_card(summary: dict) -> None:
    case_id = summary["case_id"]
    to_review = summary.get("to_review")
    with st.container(border=True):
        title_col, menu_col = st.columns([5, 1])
        with title_col:
            st.html(f'<div class="card-title">{html.escape(summary["title"])}</div>')
        with menu_col:
            with st.popover("⋮", help="Rename or delete"):
                new_name = st.text_input("Rename", value=summary["title"], key=f"rename-{case_id}",
                                         max_chars=MAX_TITLE_CHARS)
                if st.button("Save name", key=f"save-name-{case_id}", width="stretch"):
                    if call("rename the case", api().rename_case, case_id, new_name.strip() or summary["title"]):
                        forget_case_list()
                        st.rerun()
                st.divider()
                sure = st.checkbox("Yes, delete this case and its documents", key=f"sure-{case_id}")
                if st.button("Delete case", key=f"delete-{case_id}", width="stretch", type="primary",
                             icon=":material/delete:", disabled=not sure):
                    call("delete the case", api().delete_case, case_id)
                    forget_case_list()
                    st.toast(f"Deleted {summary['title']}.")
                    st.rerun()

        events = (plural(summary["events"], "event") if summary["events"] is not None else "no timeline yet")
        last_run = (f"Last run {format_date(summary['last_run_at'])}" if summary.get("last_run_at")
                    else "Timeline not generated")
        review = ""
        if to_review:
            review = f' · <span class="tone-warn">{plural(to_review, "event")} to review</span>'
        elif to_review == 0:
            review = ' · <span class="tone-ok">nothing to review</span>'
        if summary.get("reviewed"):
            review += f' · {summary["reviewed"]} reviewed'
        st.html(
            f'<div class="card-meta">{plural(summary["sources"], "source")} · {events}{review}<br>'
            f'{last_run} · created {format_date(summary.get("created_at"))}</div>'
        )
        if st.button("Open case", key=f"card-open-{case_id}", width="stretch"):
            open_case(case_id)


def render_home() -> None:
    logo_col, title_col, mode_col, button_col = st.columns([0.6, 4.2, 1.8, 1.6], vertical_alignment="center")
    with logo_col:
        render_logo_link(width=48)
    with title_col:
        st.html('<div class="eyebrow">Claims timeline generator</div>'
                '<div class="page-title" style="margin:0">Claim cases</div>')
    with mode_col:
        render_mode_toggle()
    with button_col:
        if st.button("New case", type="primary", width="stretch"):
            new_case_dialog()

    show_flash()

    if dev_tools_enabled():  # issue #37: reads server paths, so the deployed app hides it
        with st.expander("Add a case from this computer (developer tool)", expanded=False):
            saved_tab, process_tab = st.tabs(["Open saved run (no model call)", "Process a case (calls the model)"])
            with saved_tab:
                render_saved_run_tab()
            with process_tab:
                render_process_tab()

    cases = case_list()  # kept for a few seconds, so search and sort don't reload it (#38)
    if cases is None:
        if st.button("Try again"):
            forget_case_list()
            st.rerun()
        return

    if not cases:
        with st.container(border=True):
            st.markdown("**No cases yet.**")
            tips = "- **New case** creates an empty case. Upload documents, then generate its timeline."
            if dev_tools_enabled():
                tips += ("\n- **Add a case from this computer → Open saved run** shows a run the pipeline already "
                         f"made, for example `{DEMO_RUNS_DIR / 'auto_claim_1'}`. No model calls.")
            st.markdown(tips)
        return

    search_col, sort_col = st.columns([4, 1.3], vertical_alignment="bottom")
    query = search_col.text_input(
        "Search cases", placeholder="Search cases by name", label_visibility="collapsed",
        key="home_search", type="search", live=True,
    ).strip().lower()
    sort = sort_col.selectbox("Sort", SORTS, key="home_sort", label_visibility="collapsed")
    shown = [c for c in cases if query in c["title"].lower()] if query else list(cases)
    if sort == "Name A–Z":
        shown.sort(key=lambda c: c["title"].lower())
    elif sort == "Most to review":
        shown.sort(key=lambda c: -1 if c.get("to_review") is None else c["to_review"], reverse=True)
    else:
        shown.sort(key=lambda c: str(c.get("created_at") or ""), reverse=sort == "Newest first")
    st.caption(f"{len(shown)} of {plural(len(cases), 'case')}")
    if not shown:
        st.info("No case name matches that search.")
        return

    cols = st.columns(3)
    for i, summary in enumerate(shown):
        with cols[i % 3]:
            render_case_card(summary)
