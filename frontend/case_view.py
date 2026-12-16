# Claim review screen: sources sidebar, case header, run status, and the tabs
# (Timeline, Evidence, Picture, Ask a question, Generate, Data).

import html
import json

import streamlit as st

from backend.client import ApiError
from review import (
    apply_reviews,
    document_pages,
    document_spans_html,
    estimate_run,
    events_csv,
    events_jsonl,
    events_markdown,
    events_print_html,
    failure_reasons,
    format_date,
    ocr_note,
    plural,
    run_status,
    sort_events,
    verification_by_event,
)
from shared import ALLOWED_EXTENSIONS, api, call, explain, go_home, model_picker, read, render_logo_link, \
    render_mode_toggle, send_uploads, show_flash
from picture import render_picture
from timeline_view import event_card_html, render_timeline

PREVIEW_CHARS = 600


def build_view(record: dict, run: dict | None, reviews: dict | None = None) -> dict:
    case = record["case"]
    excluded = set(record.get("excluded", []))

    notes_by_id: dict[str, list[str]] = {}
    failed = []
    loaded_ids = {a["artifact_id"] for a in case["artifacts"]}
    upload_ids = {u["artifact_id"] for u in record.get("uploads", [])}
    for report in record.get("reports", []):
        for warning in report["warnings"]:
            notes_by_id.setdefault(warning.get("artifact_id"), []).append(warning["message"])
        for gap in report["incomplete_coverage"]:
            message = "needs OCR: no text was read" if gap["needs_ocr"] else (
                f"text is {gap['text_coverage']}; pages without text: {gap['pages_without_text']}")
            notes_by_id.setdefault(gap["artifact_id"], []).append(message)
        for item in report["failed"]:
            # failed uploads stay in storage so they can be removed (or retried later)
            if item.get("artifact_id") in upload_ids and item.get("artifact_id") not in loaded_ids:
                failed.append(item)

    sources = []
    for a in case["artifacts"]:
        notes = list(dict.fromkeys(notes_by_id.get(a["artifact_id"], [])))
        if not a["text"].strip() and not a.get("needs_ocr") and not any("no text" in n for n in notes):
            notes.append("no text was read from this file, so it adds nothing to the timeline")  # issue #41
        sources.append({
            "artifact_id": a["artifact_id"],
            "name": a.get("source_key") or a["filename"],  # two notes.txt stay distinct
            "filename": a["filename"],
            "mime_type": a.get("mime_type"),
            "text": a["text"],
            "pages": a.get("pages", []),
            "needs_ocr": a.get("needs_ocr", False),
            "ocr": (a.get("metadata") or {}).get("ocr"),
            "handwritten": float((a.get("metadata") or {}).get("ocr_handwritten") or 0.0),
            "included": a["artifact_id"] not in excluded,
            "notes": notes,
        })

    included_ids = {s["artifact_id"] for s in sources if s["included"]}
    report = (run or {}).get("run_report") or {}
    events = run["timeline"]["events"] if run else []
    return {
        "id": case["case_id"],
        "title": record.get("title", "Untitled case"),
        "created": record.get("created_at"),
        "sources": sources,
        "failed": failed,
        "events": events,  # the model's events, unchanged
        "reviewed_events": apply_reviews(events, reviews or {}),  # as the reviewer left them (#49)
        "reviews": reviews or {},
        "reviewable": run is not None,
        "has_run": run is not None,
        "run": run,
        "report": report,
        "verification": verification_by_event(report),
        "verified_run": bool(report.get("verification")),
        "notes": report.get("partial_reasons", []),
        # the saved timeline was made from a different set of sources than are included now
        "stale": run is not None and bool(run.get("artifact_ids"))
                 and set(run["artifact_ids"]) != included_ids,
    }


def set_all_included(case_id: str, artifact_ids: list[str], include: bool) -> None:
    # a button callback: runs before the page is drawn, so the checkboxes show the new state
    excluded = [] if include else list(artifact_ids)
    try:
        api().set_excluded(case_id, excluded)
    except ApiError as error:
        st.session_state["flash"] = explain(error, "update the included sources")
        return
    for artifact_id in artifact_ids:
        st.session_state.pop(f"include-{artifact_id}", None)


@st.dialog("Document", width="large")
def document_dialog(source: dict) -> None:
    """Issue #46: read a whole source; PDFs show where each page starts."""
    st.html(f"<b>{html.escape(source['name'])}</b>")
    if not source["text"].strip():
        st.info("No text was read from this file." + (" It needs OCR." if source["needs_ocr"] else ""))
        return
    pages = document_pages(source)
    st.caption(f"{len(source['text'].split()):,} words" + (f" · {plural(len(pages), 'page')}" if pages[0][0] else ""))
    parts = []
    for number, text in pages:
        if number is not None:
            parts.append(f'<div class="page-break">Page {number}</div>')
        parts.append(html.escape(text))
    st.html(f'<div class="evidence-text source-reader">{"".join(parts)}</div>')


def render_sidebar(view: dict) -> None:
    case_id = view["id"]
    included = sum(s["included"] for s in view["sources"])
    with st.sidebar:
        st.header("Sources")
        st.caption(f"{included} of {plural(len(view['sources']), 'source')} included in the next run. "
                   "Unticked sources are hidden from the timeline.")

        k = st.session_state.setdefault("uploader_key", 0)
        quick_uploads = st.file_uploader(
            "Add documents (PDF, DOCX, CSV, TXT, images, or a .zip of them)",
            type=ALLOWED_EXTENSIONS, accept_multiple_files=True, key=f"quick_upload_{k}",
        ) or []
        with st.expander("Add a whole folder"):
            folder = st.file_uploader("Folder (sub-folders too)", type=ALLOWED_EXTENSIONS[:-1],
                                      accept_multiple_files="directory", key=f"folder_upload_{k}") or []
        csv_header = st.checkbox("First row of a CSV is column names", value=True, key=f"csv_header_{case_id}",
                                 help="Untick for spreadsheets with no header row. Applies to the next upload.")
        skip_readme = st.checkbox("Leave out README files", value=True, key=f"skip_readme_{case_id}",
                                  help="Test packets include a README with the packet rules. It isn't claim "
                                       "evidence, so it's left out (also inside zips and folders).")
        if quick_uploads or folder:
            with st.spinner("Uploading and reading the documents..."):
                send_uploads(case_id, [(u.name, u.getvalue()) for u in quick_uploads],
                             [(f.name, f.getvalue()) for f in folder], csv_header, skip_readme)
            # a new key empties the dropzones, so the same files aren't uploaded again on rerun
            st.session_state["uploader_key"] = k + 1
            st.rerun()

        with st.expander("Paste text instead"):
            quick_name = st.text_input("Name", placeholder="note.txt", key="quick_name")
            quick_text = st.text_area("Text", placeholder="Paste the document's text...", key="quick_text")
            if st.button("Add", key="quick_add", width="stretch"):
                if not quick_text.strip():
                    st.error("Paste some text first.")
                else:
                    name = quick_name.strip() or "pasted-text.txt"
                    if not name.lower().endswith(".txt"):
                        name += ".txt"
                    send_uploads(case_id, [(name, quick_text.encode("utf-8"))], skip_readme=False)
                    st.rerun()

        for level, message in st.session_state.pop(f"upload-report-{case_id}", []):
            getattr(st, level)(message)

        st.divider()

        for item in view["failed"]:
            with st.container(border=True):
                row_name, row_del = st.columns([5, 1])
                row_name.markdown(f"~~{item['filename']}~~")
                if row_del.button(":material/close:", key=f"del-failed-{item['artifact_id']}",
                                  help="Remove this file"):
                    call("remove the file", api().remove_source, case_id, item["artifact_id"])
                    st.rerun()
                st.caption(f"Couldn't load: {item['reason']}")

        if not view["sources"]:
            st.info("No sources yet. Add the claim's documents above.")
            return

        ids = [s["artifact_id"] for s in view["sources"]]
        all_col, none_col = st.columns(2)
        all_col.button("Include all", key="src-all", width="stretch", disabled=included == len(ids),
                       on_click=set_all_included, args=(case_id, ids, True))
        none_col.button("Exclude all", key="src-none", width="stretch", disabled=included == 0,
                        on_click=set_all_included, args=(case_id, ids, False))

        for source in view["sources"]:
            with st.container(border=True):
                checked = st.checkbox(source["name"], value=source["included"], key=f"include-{source['artifact_id']}")
                if checked != source["included"]:
                    def included_now(s):
                        return checked if s["artifact_id"] == source["artifact_id"] else s["included"]

                    excluded = [s["artifact_id"] for s in view["sources"] if not included_now(s)]
                    call("update the included sources", api().set_excluded, case_id, excluded)
                    st.rerun()
                words = len(source["text"].split())
                used = sum(e.get("source") == source["artifact_id"] for e in view["events"])
                caption = f"{words:,} words" + (f" · {plural(used, 'event')}" if view["has_run"] else "")
                st.caption(caption)
                ocr = ocr_note(source)
                if ocr:
                    st.caption(f"OCR: {ocr}")
                for note in source["notes"]:
                    st.caption(f"Warning: {note}")
                read_col, remove_col = st.columns(2)
                if read_col.button("Read", key=f"read-{source['artifact_id']}", icon=":material/description:",
                                   width="stretch", help="Open the whole document"):
                    document_dialog(source)
                with remove_col.popover("Remove", icon=":material/delete:", width="stretch"):
                    st.caption(f"Remove {source['name']} from the case? Its file is deleted.")
                    if st.button("Yes, remove it", key=f"del-src-{source['artifact_id']}", type="primary"):
                        call("remove the source", api().remove_source, case_id, source["artifact_id"])
                        st.rerun()


def stat_tile(label: str, value: str, sub: str = "", tone: str = "") -> str:
    tone_class = f" tone-{tone}" if tone else ""
    return (f'<div class="stat"><div class="stat-label">{html.escape(label)}</div>'
            f'<div class="stat-value{tone_class}">{html.escape(value)}</div>'
            f'<div class="stat-sub" title="{html.escape(sub)}">{html.escape(sub) or "&nbsp;"}</div></div>')


def render_case_header(view: dict) -> None:
    logo_col, nav_col, mode_col = st.columns([0.5, 6.4, 1.6], vertical_alignment="center")
    with logo_col:
        render_logo_link(width=40)
    with nav_col:
        if st.button("← All cases", key="back-home"):
            go_home()
    with mode_col:
        render_mode_toggle()
    show_flash()

    status = run_status(view["run"])
    included = sum(s["included"] for s in view["sources"])
    if view["has_run"]:
        timeline = view["run"]["timeline"]
        reviewed = len([e for e in view["events"] if e.get("event_id") in view["reviews"]])
        events_tile = stat_tile("Events", str(len(view["events"])),
                                f"{reviewed} reviewed" if reviewed else "in the saved run")
        cost = view["report"].get("cost_usd")
        sub = timeline["model"] + (f" · ${cost:.4f}" if cost is not None else "")
        run_tile = stat_tile("Last run", format_date(timeline["generated_at"]), sub)
    else:
        events_tile = stat_tile("Events", "—", "no timeline yet", tone="muted")
        run_tile = stat_tile("Last run", "Never", "generate a timeline to start", tone="muted")

    st.html(
        '<div class="eyebrow">Claim review</div>'
        f'<div class="page-title">{html.escape(view["title"])}</div>'
        '<div class="stats">'
        + stat_tile("Sources", str(len(view["sources"])), f"{included} included in the next run")
        + events_tile + run_tile
        + stat_tile("Status", status["label"], status["detail"], tone=status["tone"])
        + "</div>"
    )


@st.fragment(run_every=2)
def run_progress(case_id: str) -> None:
    """Issue #39: documents done / total while a background run goes, with Cancel. Polls every 2 s;
    when the run ends, the whole page reloads to show the result."""
    status = read("check the run", api().run_status, case_id) or {}
    if status.get("state") != "running":
        st.rerun()
    done, total = status.get("done", 0), status.get("total", 0)
    if status.get("cancel_requested"):
        text = "Stopping after the current document..."
    elif status.get("stage") in ("assembling", "saving"):
        text = "All documents read. Building the timeline..."
    elif total:
        text = f"Reading document {min(done + 1, total)} of {total}: {status.get('current', '')}"
    else:
        text = "Starting the run..."
    bar_col, cancel_col = st.columns([5, 1], vertical_alignment="center")
    bar_col.progress(done / total if total else 0.0, text=text)
    if cancel_col.button("Cancel run", key=f"cancel-{case_id}", disabled=status.get("cancel_requested", False),
                         help="Stops before the next model call. The saved timeline stays as it is."):
        call("cancel the run", api().cancel_run, case_id)
        st.rerun()


def render_run_status(view: dict, job: dict) -> None:
    case_id = view["id"]
    watch_key = f"job-watch-{case_id}"
    if job.get("state") == "running":
        st.session_state[watch_key] = True
        run_progress(case_id)
    elif st.session_state.pop(watch_key, False):  # a run this page watched just ended
        if job.get("state") == "failed":
            st.error(f"The run failed, so the saved timeline is unchanged: {job.get('error')}")
        elif job.get("state") == "cancelled":
            st.info("The run was cancelled. The saved timeline is unchanged. Documents already read are cached, "
                    "so running again doesn't pay for them twice.")
        elif job.get("state") == "done":
            st.toast("The new timeline is ready.")

    if view["has_run"]:
        st.html('<span class="mode"><b>Viewing the saved run</b> · read-only, nothing here calls the model</span>')

    report = view["report"]
    if run_status(view["run"])["label"] == "Failed":
        reasons = "\n".join(f"- {reason}" for reason in failure_reasons(report))
        st.error("**The last run failed: no document could be extracted, so the timeline is empty.**\n\n"
                 f"{reasons}\n\nFix the cause (often the API key or the model name) and generate the timeline again.")
    elif view["notes"] or report.get("files_not_processed"):
        with st.expander(f"⚠ This run is partial — {plural(len(view['notes']), 'note')}", expanded=False):
            for note in view["notes"]:
                st.markdown(f"- {note}")
            for item in report.get("files_not_processed", []):
                st.markdown(f"- **{item['filename']}**: {item['status']} at {item['stage']}"
                            + (f" ({item['reason']})" if item.get("reason") else ""))
    if view["stale"]:
        st.info("The included sources changed since this run, so the timeline may be out of date. "
                "Generate a new timeline in the Generate tab to update it.")


def render_generate_tab(view: dict, job: dict) -> None:
    case_id = view["id"]
    documents = sum(s["included"] for s in view["sources"])
    running = job.get("state") == "running"
    if not documents:
        st.info("**Add or include at least one source first** (Sources panel on the left).")
    estimate = estimate_run(documents, view["report"])
    minutes = f" · about {max(1, round(estimate['seconds'] / 60))} min" if estimate["seconds"] else ""
    st.markdown(f"**{plural(documents, 'document')}** will be sent to the extraction model, one call each.")
    st.caption(f"Estimated cost: at most ${estimate['cost']:.3f} ({estimate['basis']}; documents read before are "
               f"cached and cost nothing){minutes}. The new run replaces the saved timeline; a cancelled or failed "
               "run keeps it.")
    with st.expander("Advanced: model and verification"):
        model = model_picker(f"run-model-{case_id}")
        verify = st.checkbox(
            "Also verify doubtful events against the case's documents (one extra model call each)",
            key=f"run-verify-{case_id}",
            help="SG-5: low-confidence or contradictory events are checked against passages searched in "
                 "Pinecone. Needs the backend's PINECONE_API_KEY.",
        )
    label = "Generate a new timeline" if view["has_run"] else "Generate the timeline"
    if st.button(label, type="primary", key=f"run-{case_id}", disabled=not documents or running,
                 icon=":material/play_arrow:"):
        started = call("generate the timeline", api().start_run, case_id, model, verify)
        if started is not None:
            st.session_state[f"job-watch-{case_id}"] = True
        st.rerun()
    if running:
        st.caption("A run is going now; its progress shows above the tabs.")


def render_question_tab(view: dict) -> None:
    # issue #16: one model call per question (about $0.005); the answer shows only with a checked quote
    case_id = view["id"]
    if not any(s["included"] and s["text"].strip() for s in view["sources"]):
        st.info("Add documents with text first: answers come only from the case's own documents.")
        return
    st.caption("Answers come only from this case's documents, with a quote that is checked word for word. "
               "One model call per question (about $0.005).")
    with st.form(f"ask-{case_id}", clear_on_submit=False):
        question = st.text_input("Question", placeholder="When was the vehicle inspected?", max_chars=500)
        asked = st.form_submit_button("Ask", type="primary")
    if asked and question.strip():
        with st.spinner("Searching the documents..."):
            result = call("answer the question", api().ask, case_id, question.strip())
        if result is not None:
            st.session_state[f"answer-{case_id}"] = result
    result = st.session_state.get(f"answer-{case_id}")
    if result:
        with st.container(border=True):
            st.html(f"<b>{html.escape(result['question'])}</b><p>{html.escape(result['answer'])}</p>")
            if result["answered"] and result.get("evidence"):
                st.caption(f"From {result.get('filename') or 'source'}, quoted word for word:")
                st.html(f'<div class="evidence-quote">{html.escape(result["evidence"]["excerpt"])}</div>')
            elif result.get("model_said_answered"):
                st.caption("The model gave an answer, but its quote wasn't found in the documents, so it isn't shown.")
    # a read on page load: call() would rerun the page forever if this endpoint fails
    earlier = read("load the earlier questions", api().questions, case_id) or []
    if earlier:
        known = [q["cost_usd"] for q in earlier if q.get("cost_usd") is not None]
        st.caption(f"{plural(len(earlier), 'question')} asked about this case so far, "
                   f"${sum(known):.4f} in model calls. Newest first:")
        for q in reversed(earlier[-10:]):
            mark = "Answered" if q["answered"] else "Not answered"
            st.html(f'<div class="qa-row"><b>{html.escape(q["question"])}</b><br>'
                    f'{mark}: {html.escape(q["answer"])}</div>')


def render_evidence_tab(view: dict, events: list[dict], sources_by_id: dict) -> None:
    """One event next to its source documents, with every passage it cites highlighted."""
    case_id = view["id"]
    if not events:
        st.info("No events to show. Include the sources in the Sources panel, or generate the timeline.")
        return
    labels = {i: f"{format_date(e.get('event_date')) if e.get('event_date') else 'Undated'} · "
                 f"{(e.get('event_type') or 'other').capitalize()} · {e.get('summary', '')[:90]}"
              for i, e in enumerate(events)}
    pick = st.selectbox("Event", list(labels), format_func=labels.get, key=f"spot-{case_id}")
    event = events[pick]
    evidence = event.get("evidence") or []
    left, right = st.columns([1, 1.4])
    with left:
        with st.container(border=True):
            st.html(event_card_html(event, sources_by_id, view["verification"].get(event.get("event_id")),
                                    view["verified_run"], case_id=view["id"], summary_class="spot-summary"))
        for item in evidence:
            source = sources_by_id.get(item["artifact_id"])
            name = source["name"] if source else item["artifact_id"]
            st.html(f'<div class="evidence-source"><b>{html.escape(name)}</b></div>'
                    f'<div class="evidence-quote">{html.escape((item.get("excerpt") or "").strip())}</div>')
        if not evidence and event.get("source_excerpt"):
            st.html(f'<div class="evidence-quote">{html.escape(event["source_excerpt"])}</div>')
    with right:
        cited = list(dict.fromkeys([e["artifact_id"] for e in evidence] or [event.get("source")]))
        cited = [c for c in cited if c in sources_by_id]
        if not cited:
            st.info("The cited document isn't in this case anymore.")
            return
        doc_id = st.selectbox("Document", cited, format_func=lambda c: sources_by_id[c]["name"],
                              key=f"spot-src-{case_id}-{pick}")
        source = sources_by_id[doc_id]
        spans = [(e["char_start"], e["char_end"]) for e in evidence
                 if e["artifact_id"] == doc_id and e.get("char_start") is not None and e.get("char_end") is not None]
        st.caption(f"{plural(len(spans), 'passage')} highlighted. Scroll to read the whole document.")
        st.html(document_spans_html(source["text"], spans))


def render_data_tab(view: dict, events: list[dict], reviewed: list[dict], names: dict) -> None:
    case_id = view["id"]
    st.caption("JSON and JSONL hold the model's events unchanged. CSV, Markdown and the printable page show the "
               "timeline as reviewed (edited values, with the model's values kept), and rejected events are marked.")
    mode = st.segmented_control("Format", ["JSON", "JSONL"], default="JSON", key=f"view-mode-{case_id}")
    cols = st.columns(6)
    cols[0].download_button("JSON", data=json.dumps(events, indent=2), file_name=f"{case_id}.json",
                            mime="application/json", key=f"dl-json-{case_id}", icon=":material/download:")
    cols[1].download_button("JSONL", data=events_jsonl(events), file_name=f"{case_id}.jsonl",
                            mime="application/jsonl", key=f"dl-jsonl-{case_id}", icon=":material/download:")
    cols[2].download_button("CSV", data=events_csv(reviewed, names), file_name=f"{case_id}.csv",
                            mime="text/csv", key=f"dl-csv-{case_id}", icon=":material/download:")
    cols[3].download_button("Markdown", data=events_markdown(view["title"], reviewed, names),
                            file_name=f"{case_id}.md", mime="text/markdown", key=f"dl-md-{case_id}",
                            icon=":material/download:")
    generated = format_date(view["run"]["timeline"]["generated_at"]) if view["has_run"] else ""
    cols[4].download_button("Printable page", data=events_print_html(view["title"], reviewed, names,
                                                                    f"generated {generated}" if generated else ""),
                            file_name=f"{case_id}.html", mime="text/html", key=f"dl-html-{case_id}",
                            icon=":material/print:", help="Open it in a browser, then print or save as PDF.")
    cols[5].download_button("Decisions", data=json.dumps(view["reviews"], indent=2),
                            file_name=f"{case_id}-reviews.json", mime="application/json",
                            key=f"dl-reviews-{case_id}", icon=":material/download:",
                            help="Every reviewer decision with who made it and when.")
    if mode == "JSONL":
        st.code(events_jsonl(events) or "(no events)", language="json")
    else:
        st.json(events)


def render_case(case_id: str) -> None:
    try:
        record = api().get_case(case_id)
        run = api().get_run(case_id)
    except ApiError as error:
        st.error(explain(error, "open this case"))
        if st.button("← Back to all cases"):
            go_home()
        return
    reviews = (read("load the reviewer decisions", api().reviews, case_id) or {}) if run else {}
    job = read("check for a running timeline", api().run_status, case_id) or {}

    view = build_view(record, run, reviews)
    sources_by_id = {s["artifact_id"]: s for s in view["sources"]}
    names = {s["artifact_id"]: s["name"] for s in view["sources"]}

    render_sidebar(view)
    render_case_header(view)
    render_run_status(view, job)

    if not view["has_run"]:
        if not view["sources"]:
            st.info("**Start by adding the claim's documents** in the Sources panel on the left. "
                    "Then generate the timeline in the Generate tab.")
        generate_tab, ask_tab = st.tabs(["Generate", "Ask a question"])
        with generate_tab:
            render_generate_tab(view, job)
        with ask_tab:
            render_question_tab(view)
        return

    # events from unticked sources are hidden right away; a new run drops them for good
    included = {s["artifact_id"] for s in view["sources"] if s["included"]}
    events = sort_events([e for e in view["events"] if e.get("source") in included])
    reviewed = sort_events([e for e in view["reviewed_events"] if e.get("source") in included])
    hidden = len(view["events"]) - len(events)

    tabs = st.tabs(["Timeline", "Evidence", "Picture", "Ask a question", "Generate", "Data"])
    with tabs[0]:
        render_timeline(view, reviewed, sources_by_id, hidden)
    with tabs[1]:
        render_evidence_tab(view, reviewed, sources_by_id)
    with tabs[2]:
        render_picture([e for e in reviewed if (e.get("review") or {}).get("decision") != "rejected"],
                       names, view["verification"], view["id"])
    with tabs[3]:
        render_question_tab(view)
    with tabs[4]:
        render_generate_tab(view, job)
    with tabs[5]:
        render_data_tab(view, events, reviewed, names)


def render_document_page(case_id: str, artifact_id: str, spans: list[tuple[int, int]]) -> None:
    """One whole document in its own browser tab, opened from a document name in the Timeline or
    Picture tab: the cited passages highlighted and, for PDFs, where each page starts."""
    from review import document_reader_html
    from shared import render_logo_link, render_mode_toggle

    logo_col, _, mode_col = st.columns([0.5, 6.4, 1.6], vertical_alignment="center")
    with logo_col:
        render_logo_link(width=40)
    with mode_col:
        render_mode_toggle()
    record = read("open the document", api().get_case, case_id)
    if record is None:
        return
    source = next((s for s in build_view(record, None)["sources"] if s["artifact_id"] == artifact_id), None)
    if source is None:
        st.error("This document isn't in the case anymore. It may have been removed.")
        return
    pages = document_pages(source)
    facts = [f"{len(source['text'].split()):,} words"]
    if pages[0][0] is not None:
        facts.append(plural(len(pages), "page"))
    shown = [s for s in spans if 0 <= s[0] < s[1] <= len(source["text"])]
    if shown:
        facts.append(f"{plural(len(shown), 'passage')} highlighted")
    st.html(f'<div class="eyebrow">{html.escape(record.get("title", "Case"))} · document</div>'
            f'<div class="page-title">{html.escape(source["name"])}</div>'
            f'<div class="result-count">{" · ".join(facts)}. Close this browser tab to go back to the case.</div>')
    ocr = ocr_note(source)
    if ocr:
        st.caption(f"OCR: {ocr}")
    for note in source["notes"]:
        st.caption(f"Warning: {note}")
    if not source["text"].strip():
        st.info("No text was read from this file." + (" It needs OCR." if source["needs_ocr"] else ""))
        return
    st.html(document_reader_html(source, spans))
