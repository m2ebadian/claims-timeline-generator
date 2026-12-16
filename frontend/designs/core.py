"""Shared logic for every design in frontend/designs/.

Each design file (paper_timeline.py, editorial.py, ...) is a complete Streamlit app with
its own layout and look. Everything that talks to the backend, and every
feature from frontend/frontend.py, lives here so the designs only differ in
how things look and where they sit on the page:

- cases: list, create, rename, delete (``backend.client.ApiClient`` only)
- sources: upload, paste text, include/exclude, remove, failed uploads,
  ingestion notes, preview
- runs: Generate / Regenerate timeline with a model, last-run caption, stale
  warning, partial-run notes
- events: evidence with the excerpt highlighted in its source (PDF pages only),
  flags, conflicts, low confidence, undated events last
- the "Add a real case" developer tool

Extra quality-of-life helpers used by the designs: search + filters,
"needs review" detection, case stats, a plain-English story, exports
(CSV / Markdown / JSON / JSONL), and appearance settings saved in the URL.
"""

from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import urllib.request
import zipfile
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import streamlit as st

try:  # inside the project: the real backend client
    from backend.client import ApiClient, ApiError
    DEMO_MODE = False
except ImportError:  # outside the project: built-in demo cases (demo_backend.py), no server needed
    from demo_backend import ApiClient, ApiError
    DEMO_MODE = True

# file types the backend's ingestion loaders accept (images become needs_ocr placeholders)
ALLOWED_EXTENSIONS = ["txt", "pdf", "docx", "csv", "jpg", "jpeg", "png", "tif", "tiff", "bmp"]
LOW_CONFIDENCE = 0.5

EVENT_TYPES = ["loss", "contact", "inspection", "estimate", "repair", "payment", "decision", "other"]
TYPE_ICONS = {
    "loss": "💥", "contact": "📞", "inspection": "🔍", "estimate": "🧾",
    "repair": "🔧", "payment": "💵", "decision": "✅", "other": "📌",
}
TYPE_LABELS = {t: t.capitalize() for t in EVENT_TYPES}
MONEY_RE = re.compile(r"\$\s?\d[\d,]*(?:\.\d{1,2})?")
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

esc = html.escape


# ---------------------------------------------------------------------------
# Backend access (same calls as frontend.py)
# ---------------------------------------------------------------------------
@st.cache_resource
def api() -> ApiClient:
    return ApiClient()


def call(action, *args, **kwargs):
    """Run an API call; show the backend's message and return None if it fails."""
    try:
        return action(*args, **kwargs)
    except ApiError as error:
        st.error(str(error))
        return None


def open_case(case_id: str) -> None:
    st.session_state["timeline_id"] = case_id
    st.session_state["view"] = "case"
    st.rerun()


def go(view: str, case_id: str | None = None) -> None:
    """on_click-safe version of open_case / go home (no st.rerun inside callbacks)."""
    st.session_state["view"] = view
    if case_id:
        st.session_state["timeline_id"] = case_id


def password_gate() -> None:
    """APP_PASSWORD set: ask for it before anything else (issue #12), as frontend.py does.

    gate.py sits in frontend/, which Streamlit doesn't put on sys.path for a design app, so it is
    loaded by path. If it is missing (a copy of this folder outside the project) and a password is
    set, the app refuses to open rather than open without one."""
    import importlib.util
    path = Path(__file__).resolve().parent.parent / "gate.py"
    if path.is_file():
        spec = importlib.util.spec_from_file_location("claims_gate", path)
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        if not gate.render_gate(st):
            st.stop()
    elif os.getenv("APP_PASSWORD"):
        st.error("APP_PASSWORD is set, but frontend/gate.py is missing, so the app can't check it.")
        st.stop()


def health_gate(title: str = "Can't reach the backend") -> None:
    if api().health():
        return
    st.html(
        f'<div class="tlx-card tlx-pad" style="max-width:720px;margin:6vh auto">'
        f"<h2 style='margin-top:0'>{esc(title)}</h2>"
        f"<p>The app couldn't reach the backend at <code>{esc(api().base_url)}</code>.</p>"
        "<p>Start it in another Terminal tab, then reload this page:</p>"
        "<pre class='tlx-pre'>uv run --env-file .env uvicorn backend.api:app</pre>"
        "<p style='opacity:.7'>Or point the app at another backend with the <code>API_URL</code> setting.</p></div>"
    )
    st.stop()


# ---------------------------------------------------------------------------
# Dates + text helpers
# ---------------------------------------------------------------------------
def format_date(iso: str | None) -> str:
    try:
        y, m, d = iso[:10].split("-")
        return f"{MONTHS[int(m) - 1]} {int(d)}, {y}"
    except (ValueError, TypeError, IndexError, AttributeError):
        return iso or "—"


def today_iso() -> str:
    return date.today().isoformat()


def parse_date(iso: str | None) -> date | None:
    try:
        return date.fromisoformat(iso[:10])
    except (TypeError, ValueError):
        return None


def short_date(iso: str | None) -> str:
    d = parse_date(iso)
    return f"{MONTHS[d.month - 1]} {d.day}" if d else "Undated"


def highlight_money(text: str) -> str:
    return MONEY_RE.sub(lambda m: f'<b class="tlx-money">{m.group(0)}</b>', esc(text or ""))


def pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:.0f}%"


# ---------------------------------------------------------------------------
# Case view model — backend record + saved run → what the page shows
# (identical to frontend.py's build_view)
# ---------------------------------------------------------------------------
def build_view(record: dict, run: dict | None) -> dict:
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
            message = "needs OCR — no text was read" if gap["needs_ocr"] else (
                f"text is {gap['text_coverage']}; pages without text: {gap['pages_without_text']}")
            notes_by_id.setdefault(gap["artifact_id"], []).append(message)
        for item in report["failed"]:
            if item.get("artifact_id") in upload_ids and item.get("artifact_id") not in loaded_ids:
                failed.append(item)

    sources = [
        {
            "artifact_id": a["artifact_id"],
            "name": a.get("source_key") or a["filename"],
            "filename": a["filename"],
            "text": a["text"],
            "included": a["artifact_id"] not in excluded,
            "notes": notes_by_id.get(a["artifact_id"], []),
        }
        for a in case["artifacts"]
    ]

    included_ids = {s["artifact_id"] for s in sources if s["included"]}
    report = (run or {}).get("run_report") or {}
    return {
        "id": case["case_id"],
        "title": record.get("title", "Untitled case"),
        "created": record.get("created_at"),
        "sources": sources,
        "failed": failed,
        "events": run["timeline"]["events"] if run else [],
        "has_run": run is not None,
        "run": run,
        "notes": report.get("partial_reasons", []),
        "stale": run is not None and bool(run.get("artifact_ids"))
                 and set(run["artifact_ids"]) != included_ids,
    }


def load_view(case_id: str) -> dict | None:
    """Fetch a case + its latest run; show a back button if it fails."""
    try:
        record = api().get_case(case_id)
        run = api().get_run(case_id)
    except ApiError as error:
        st.error(str(error))
        st.button("Back to timelines", on_click=go, args=("home",))
        return None
    return build_view(record, run)


def included_events(view: dict) -> list[dict]:
    """Events from checked sources, chronological; undated events go last."""
    included = {s["artifact_id"] for s in view["sources"] if s["included"]}
    events = [e for e in view["events"] if e.get("source") in included]
    return sorted(events, key=lambda e: (e.get("event_date") is None, e.get("event_date") or ""))


def source_name(event: dict, sources_by_id: dict) -> str:
    src = sources_by_id.get(event.get("source"))
    return src["name"] if src else (event.get("source") or "—")


# ---------------------------------------------------------------------------
# Review + stats helpers
# ---------------------------------------------------------------------------
def review_reasons(event: dict) -> list[str]:
    reasons = []
    if not event.get("event_date"):
        reasons.append("no date")
    elif event.get("date_basis", "explicit") != "explicit":
        reasons.append(f"date {event.get('date_basis')}")
    if float(event.get("confidence", 0) or 0) < LOW_CONFIDENCE:
        reasons.append("low confidence")
    if event.get("flags"):
        reasons.append(f"{len(event['flags'])} flag" + ("s" if len(event["flags"]) > 1 else ""))
    if event.get("conflicts"):
        reasons.append("conflict")
    return reasons


def needs_review(event: dict) -> bool:
    return bool(review_reasons(event))


def has_located_evidence(event: dict, sources_by_id: dict) -> bool:
    for item in event.get("evidence", []):
        src = sources_by_id.get(item.get("artifact_id"))
        s, e = item.get("char_start"), item.get("char_end")
        if src and s is not None and e is not None and 0 <= s < e <= len(src["text"]):
            return True
    return False


def case_stats(events: list[dict], sources_by_id: dict) -> dict:
    dates = sorted(d for d in (parse_date(e.get("event_date")) for e in events) if d)
    paid, found = 0.0, False
    for e in events:
        if e.get("event_type") == "payment":
            m = MONEY_RE.search(e.get("summary", ""))
            if m:
                paid += float(m.group(0).replace("$", "").replace(",", "").strip())
                found = True
    confs = [float(e.get("confidence", 0) or 0) for e in events]
    n = len(events)
    return {
        "count": n,
        "first": dates[0] if dates else None,
        "last": dates[-1] if dates else None,
        "days": (dates[-1] - dates[0]).days + 1 if dates else 0,
        "paid": paid if found else None,
        "avg_conf": sum(confs) / n if n else None,
        "review": sum(needs_review(e) for e in events),
        "undated": sum(1 for e in events if not e.get("event_date")),
        "stated": (sum(1 for e in events if e.get("date_basis", "explicit") == "explicit" and e.get("event_date")) / n) if n else None,
        "located": (sum(has_located_evidence(e, sources_by_id) for e in events) / n) if n else None,
        "by_type": {t: sum(1 for e in events if e.get("event_type") == t) for t in EVENT_TYPES},
    }


def date_range_text(stats: dict) -> str:
    if not stats["first"]:
        return "No dated events"
    a, b = format_date(stats["first"].isoformat()), format_date(stats["last"].isoformat())
    return a if a == b else f"{a.rsplit(',', 1)[0]} → {b}"


def story_text(events: list[dict]) -> list[str]:
    """Plain-English retelling built only from the event summaries (nothing added)."""
    lines, last = [], None
    for e in events:
        d = e.get("event_date")
        summary = (e.get("summary") or "").rstrip(".")
        if not d:
            lead = "Date unknown"
        elif d == last:
            lead = "Same day"
        else:
            lead = f"On {format_date(d)}"
        lines.append(f"{lead}: {summary}.")
        last = d
    return lines


# ---------------------------------------------------------------------------
# Evidence (same rules as frontend.py)
# ---------------------------------------------------------------------------
def evidence_context(text: str, start: int, end: int, margin: int = 200) -> str:
    before = text[max(0, start - margin):start]
    after = text[end:end + margin]
    return (
        f"{'…' if start > margin else ''}{esc(before)}"
        f"<mark>{esc(text[start:end])}</mark>"
        f"{esc(after)}{'…' if end + margin < len(text) else ''}"
    )


def evidence_items_html(event: dict, sources_by_id: dict) -> str:
    evidence = event.get("evidence", [])
    if not evidence:
        return f'<div class="tlx-quote">{esc(event.get("source_excerpt") or "—")}</div>'
    out = []
    for item in evidence:
        cited = sources_by_id.get(item.get("artifact_id"))
        name = cited["name"] if cited else item.get("artifact_id", "—")
        page = (
            f" · page {item['page']}"
            if item.get("page") and cited and cited["filename"].lower().endswith(".pdf")
            else ""
        )
        start, end = item.get("char_start"), item.get("char_end")
        if cited and start is not None and end is not None and end <= len(cited["text"]):
            body = evidence_context(cited["text"], start, end)
        else:
            body = esc(item.get("excerpt", ""))
        out.append(f'<div class="tlx-quote"><span class="tlx-from">📄 {esc(name)}{page}</span>{body}</div>')
    return "".join(out)


def evidence_details_html(event: dict, sources_by_id: dict, label: str | None = None, open_: bool = False) -> str:
    n = len(event.get("evidence", []))
    label = label or (f"Evidence ({n})" if n else "Source excerpt")
    return (
        f'<details class="tlx-evidence"{" open" if open_ else ""}><summary>{esc(label)}</summary>'
        f"{evidence_items_html(event, sources_by_id)}</details>"
    )


def warnings_html(event: dict) -> str:
    out = [f'<div class="tlx-flag">⚠ {esc(f)}</div>' for f in event.get("flags", [])]
    out += [
        f'<div class="tlx-flag tlx-flag--conflict">⇄ Conflicting {esc(c["attribute"])}: '
        f'{esc(", ".join(c["values"]))}</div>'
        for c in event.get("conflicts", [])
    ]
    return "".join(out)


def basis_badge(event: dict) -> str:
    if not event.get("event_date"):
        return '<span class="tlx-badge tlx-badge--warn">? no date</span>'
    basis = event.get("date_basis", "explicit")
    if basis == "explicit":
        return '<span class="tlx-badge tlx-badge--ok">✓ date stated</span>'
    hint = f' title="{esc(event["date_text"])}"' if event.get("date_text") else ""
    return f'<span class="tlx-badge tlx-badge--warn"{hint}>~ date {esc(basis)}</span>'


def conf_badge(event: dict) -> str:
    c = float(event.get("confidence", 0) or 0)
    cls = "tlx-badge--bad" if c < LOW_CONFIDENCE else ""
    low = " · low" if c < LOW_CONFIDENCE else ""
    return f'<span class="tlx-badge {cls}">{c * 100:.0f}% sure{low}</span>'


def type_pill(t: str) -> str:
    t = t or "other"
    return f'<span class="tlx-pill" style="--c:var(--t-{t}, var(--t-other))">{TYPE_ICONS.get(t, "")} {esc(TYPE_LABELS.get(t, t))}</span>'


# ---------------------------------------------------------------------------
# Search + filters (returns the visible events)
# ---------------------------------------------------------------------------
def filter_events(events: list[dict], sources_by_id: dict, case_id: str, *, layout: str = "row") -> list[dict]:
    types = [t for t in EVENT_TYPES if any(e.get("event_type") == t for e in events)]
    src_ids = sorted({e.get("source") for e in events}, key=lambda s: source_name({"source": s}, sources_by_id))
    with st.container(key=f"tlx-filters-{layout}"):
        if layout == "stack":
            q = st.text_input("Search", placeholder="Search events…", key=f"q-{case_id}", icon=":material/search:")
            review_only = st.toggle("Needs review only", key=f"rev-{case_id}")
        else:
            c1, c2 = st.columns([3, 1.3], vertical_alignment="center")
            with c1:
                q = st.text_input("Search", placeholder="Search events — try “payment”, “$”, a name…",
                                  key=f"q-{case_id}", icon=":material/search:", label_visibility="collapsed")
            with c2:
                review_only = st.toggle("Needs review only", key=f"rev-{case_id}")
        with st.expander("More filters", icon=":material/tune:"):
            type_filter = st.pills(
                "Event types", types, selection_mode="multi", default=types,
                format_func=lambda t: f"{TYPE_ICONS.get(t, '')} {TYPE_LABELS.get(t, t)}", key=f"types-{case_id}",
            )
            source_filter = st.selectbox(
                "Source", ["All"] + src_ids,
                format_func=lambda s: "All sources" if s == "All" else source_name({"source": s}, sources_by_id),
                key=f"src-filter-{case_id}",
            )
            min_conf = st.slider("Minimum confidence", 0.0, 1.0, 0.0, 0.05, key=f"conf-{case_id}")
    q = (q or "").strip().lower()
    return [
        e for e in events
        if (not type_filter or e.get("event_type") in type_filter)
        and (source_filter == "All" or e.get("source") == source_filter)
        and float(e.get("confidence", 0) or 0) >= min_conf
        and (not review_only or needs_review(e))
        and (not q or q in json.dumps(e).lower() or q in source_name(e, sources_by_id).lower())
    ]


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------
def events_csv(events: list[dict], sources_by_id: dict) -> str:
    buf = io.StringIO()
    cols = ["event_date", "event_type", "summary", "confidence", "date_basis", "artifact_date",
            "source_name", "source_excerpt", "flags", "conflicts"]
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for e in events:
        w.writerow({
            **e,
            "source_name": source_name(e, sources_by_id),
            "flags": "; ".join(e.get("flags", [])),
            "conflicts": "; ".join(f"{c['attribute']}: {', '.join(c['values'])}" for c in e.get("conflicts", [])),
        })
    return buf.getvalue()


def events_markdown(title: str, events: list[dict], sources_by_id: dict) -> str:
    lines = [f"# {title}", ""]
    for e in events:
        lines.append(
            f"- **{format_date(e.get('event_date')) if e.get('event_date') else 'Undated'}** · "
            f"{TYPE_LABELS.get(e.get('event_type'), e.get('event_type'))} — {e.get('summary', '')}  \n"
            f"  _Source: {source_name(e, sources_by_id)} · confidence {float(e.get('confidence', 0) or 0):.0%}_"
        )
        for f in e.get("flags", []):
            lines.append(f"  - ⚠ {f}")
        for c in e.get("conflicts", []):
            lines.append(f"  - ⇄ Conflicting {c['attribute']}: {', '.join(c['values'])}")
    return "\n".join(lines) + "\n"


def export_menu(view: dict, events: list[dict], sources_by_id: dict, label: str = "Export", key: str = "") -> None:
    """``key`` tells two export menus on one page apart."""
    cid = view["id"]
    with st.popover(label, icon=":material/download:", width="stretch"):
        st.caption(f"{len(events)} events (current filters)")
        st.download_button("Spreadsheet (.csv)", events_csv(events, sources_by_id), f"{cid}.csv", "text/csv",
                           icon=":material/table_view:", width="stretch", key=f"dl-csv-{cid}{key}")
        st.download_button("Readable summary (.md)", events_markdown(view["title"], events, sources_by_id),
                           f"{cid}.md", "text/markdown", icon=":material/article:", width="stretch", key=f"dl-md-{cid}{key}")
        st.download_button("JSON", json.dumps(events, indent=2), f"{cid}.json", "application/json",
                           icon=":material/data_object:", width="stretch", key=f"dl-json-{cid}{key}")
        st.download_button("JSONL", "\n".join(json.dumps(e) for e in events), f"{cid}.jsonl", "application/jsonl",
                           icon=":material/data_array:", width="stretch", key=f"dl-jsonl-{cid}{key}")


def raw_data_view(events: list[dict], mode: str) -> None:
    if mode == "JSON":
        st.code(json.dumps(events, indent=2) if events else "[]", language="json", height=520, wrap_lines=True)
    else:
        st.code("\n".join(json.dumps(e) for e in events) or "(no events)", language="json", height=520, wrap_lines=True)


def help_popover(label: str = "") -> None:
    with st.popover(label, icon=":material/help:", width="stretch"):
        st.markdown(
            "**How to read a timeline**\n\n"
            "- **Confidence** — how strongly the documents support the event. "
            f"Under {LOW_CONFIDENCE:.0%} is marked *low*.\n"
            "- **✓ date stated** — the date is written in the document. "
            "**~ date …** — worked out from context (e.g. *“two days later”*).\n"
            "- **⚠ Flags** and **⇄ conflicts** — gaps or disagreements to double-check.\n"
            "- **Evidence** — the exact text the event came from, highlighted inside its source.\n"
            "- **Needs review** — no date, inferred date, low confidence, a flag or a conflict.\n"
            "- Undated events always go last; their date is never guessed."
        )


# ---------------------------------------------------------------------------
# Dialogs + home-card menu
# ---------------------------------------------------------------------------
@st.dialog("New claim timeline", width="medium")
def new_timeline_dialog() -> None:
    title = st.text_input("Case name", placeholder="e.g. Auto Claim 13 (blank = the zip or folder name)", key="new_title")
    how = st.segmented_control("Add documents now (optional)", ["Files or .zip", "A whole folder", "Later"],
                               default="Files or .zip", key="new_how")
    files = []
    if how == "Files or .zip":
        files = files_uploader("new_files") or []
    elif how == "A whole folder":
        files = files_uploader("new_folder", folder=True) or []
    skip_readme = st.checkbox("Skip README files", value=True, key="new_skip_readme",
                              help="Test packets often include a README with the answers.")
    if st.button("Create timeline", key="create_timeline", type="primary", width="stretch", icon=":material/add:"):
        guess = ""
        if files:
            first = files[0].name
            guess = first[:-4] if first.lower().endswith(".zip") else ""
            if not guess and "/" in first:
                guess = first.split("/")[0]
        case_id = call(api().create_case, title.strip() or guess.replace("_", " ") or "Untitled case")
        if case_id:
            if files:
                upload_any(case_id, [(u.name, u.getvalue()) for u in files], skip_readme)
            open_case(case_id)


def case_menu(timeline: dict, label: str = "") -> None:
    cid = timeline["case_id"]
    with st.popover(label, icon=":material/more_horiz:", width="stretch"):
        new_name = st.text_input("Rename", value=timeline["title"], key=f"rename-{cid}")
        if st.button("Save name", key=f"save-name-{cid}", width="stretch"):
            if call(api().rename_case, cid, new_name.strip() or timeline["title"]):
                st.rerun()
        sure = st.checkbox("Yes, delete this case", key=f"sure-{cid}")
        if st.button("Delete", key=f"delete-{cid}", icon=":material/delete:", width="stretch", disabled=not sure):
            call(api().delete_case, cid)
            st.toast("Case deleted.", icon=":material/delete:")
            st.rerun()


def list_cases(sort: str = "Newest first", query: str = "") -> list[dict] | None:
    cases = call(api().list_cases)
    if cases is None:
        return None
    q = query.strip().lower()
    if q:
        cases = [c for c in cases if q in c["title"].lower()]
    if sort == "Newest first":
        cases = sorted(cases, key=lambda c: c.get("created_at") or "", reverse=True)
    elif sort == "Oldest first":
        cases = sorted(cases, key=lambda c: c.get("created_at") or "")
    else:
        cases = sorted(cases, key=lambda c: c["title"].lower())
    return cases


@st.cache_data(ttl=20, show_spinner=False)
def case_summaries(ids: tuple) -> dict:
    """Per-case review count, event dates and average confidence (first 24 cases).

    Uses get_run for each case, so it is cached for 20 seconds."""
    out = {}
    for cid in ids[:24]:
        try:
            run = api().get_run(cid)
        except ApiError:
            run = None
        evs = run["timeline"]["events"] if run else []
        out[cid] = {
            "review": sum(needs_review(e) for e in evs),
            "dates": sorted(e["event_date"] for e in evs if e.get("event_date")),
            "conf": (sum(float(e.get("confidence", 0) or 0) for e in evs) / len(evs)) if evs else None,
            "types": [e.get("event_type", "other") for e in evs],
            "samples": [(e.get("event_type", "other"), e.get("summary", "")) for e in evs[:30]],
        }
    return out


def events_label(timeline: dict) -> str:
    return f"{timeline['events']} events" if timeline.get("events") is not None else "not generated yet"


# ---------------------------------------------------------------------------
# "Add a real case" — local developer tool (same as frontend.py)
# ---------------------------------------------------------------------------
def render_real_case_panel(label: str = "Developer: add a real case from this computer") -> None:
    with st.expander(label, icon=":material/terminal:"):
        if DEMO_MODE:
            st.caption("This developer tool needs the full project (the timeline pipeline). It is turned off in demo mode.")
            return
        path_text = st.text_input("Path on this computer", placeholder="Case folder or .zip, or a saved run folder",
                                  key="real_path").strip().strip('"')
        model = model_picker("real_model", "Model (only for processing)", "visible")
        exclude = st.text_input("File to leave out (optional)", placeholder="e.g. README_Level_1_Explicit.txt",
                                key="real_exclude").strip()
        has_header = st.checkbox("First CSV row is a header", key="real_has_header")
        c1, c2 = st.columns(2)
        process = c1.button("Process case (calls the model)", key="real_process", width="stretch")
        open_saved = c2.button("Open saved run (no model call)", key="real_open_saved", width="stretch")
        if not (process or open_saved):
            return
        if not path_text:
            st.error("Enter a path first.")
            return
        from timeline_pipeline.run_case import START_ERRORS, case_name, process_case
        from timeline_pipeline.ui_store import load_saved_run
        try:
            if open_saved:
                title, case, timeline, run_report = load_saved_run(path_text)
            else:
                with st.spinner("Processing the case, this can take a few minutes..."):
                    run = process_case(path_text, model=model or None,
                                       has_header=True if has_header else None,
                                       exclude=[exclude] if exclude else [])
                title, case, timeline, run_report = case_name(Path(path_text)), run.case, run.timeline, run.run_report
        except START_ERRORS as error:
            st.error(str(error))
            return
        case_id = call(api().import_run, title, case, timeline, run_report)
        if case_id:
            open_case(case_id)



# ---------------------------------------------------------------------------
# Model picker — live OpenRouter list (no API key needed), with a fallback
# ---------------------------------------------------------------------------
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
RECOMMENDED_MODELS = ["anthropic/claude-opus-5.5", "openai/gpt-6.2-sol", "google/gemini-4-neon"]
FALLBACK_MODELS = RECOMMENDED_MODELS + [
    "anthropic/claude-fable-5.2", "anthropic/claude-sonnet-5.5", "anthropic/claude-haiku-5.5",
    "openai/gpt-6.2-sol-pro", "openai/gpt-6.2-astra", "openai/gpt-6.2-astra-pro", "openai/gpt-6.1-terra",
    "openai/gpt-6.1-terra-pro", "google/gemini-4-hydrogen", "google/gemini-4-carbon", "google/gemini-omni-1.2-flash",
    "deepseek/deepseek-v4.1-flash-1017", "qwen/qwen4-max", "z-ai/glm-5.4", "stepfun/step-5", "amazon/ergo-1.0",
    "mistralai/pixtral-large-2502", "tencent/hy4-flash", "thinkingmachines/inkling-2-mini", "meta/muse-ember",
]


@st.cache_data(ttl=3600, show_spinner=False)
def openrouter_models() -> tuple[list[str], bool]:
    """All model slugs on OpenRouter, newest first. Returns (slugs, live?)."""
    try:
        req = urllib.request.Request(OPENROUTER_MODELS_URL, headers={"User-Agent": "claims-timeline-ui"})
        with urllib.request.urlopen(req, timeout=4) as r:
            data = json.load(r)["data"]
        data = [m for m in data if ":" not in m["id"] and not m["id"].startswith("~")]  # skip :free variants + aliases
        data.sort(key=lambda m: m.get("created") or 0, reverse=True)
        return [m["id"] for m in data], True
    except Exception:  # offline, blocked, or the API changed: use the built-in list
        return list(FALLBACK_MODELS), False


def model_picker(key: str, label: str = "Model", label_visibility: str = "collapsed") -> str | None:
    """Type-to-search model box. The 3 suggestions come first; typing narrows the list
    letter by letter. Blank = the backend's TIMELINE_EXTRACTION_MODEL. You can also type
    any slug that isn't listed. Returns the slug or None."""
    live, _ = openrouter_models()
    env = os.getenv("TIMELINE_EXTRACTION_MODEL", "")
    top = [m for m in RECOMMENDED_MODELS if m in live] or live[:3]
    options = [""] + ([env] if env and env not in top else []) + top + [m for m in live if m not in top and m != env]

    def fmt(m: str) -> str:
        if not m:
            return f"Default model ({env})" if env else "Default model (backend setting)"
        return f"★ {m}" if m in top else m

    choice = st.selectbox(label, options, index=0, format_func=fmt, key=key, accept_new_options=True,
                          filter_mode="contains", label_visibility=label_visibility,
                          help="★ = suggested. Start typing to narrow the list (e.g. 'opus', 'gemini'). "
                               "List from openrouter.ai/api/v1/models, refreshed every hour.")
    return (choice or "").strip() or None


# ---------------------------------------------------------------------------
# Zip files + folders → individual files for the backend
# ---------------------------------------------------------------------------
def _skip_name(name: str, skip_readme: bool) -> bool:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return (not base or base.startswith(".") or base.startswith("._") or "__MACOSX/" in name
            or (skip_readme and base.upper().startswith("README")))


def expand_uploads(files: list[tuple[str, bytes]], skip_readme: bool = False) -> tuple[list[tuple[str, bytes]], list[str]]:
    """Unpack .zip files and keep only types the backend reads. Returns (files, skipped names)."""
    out: list[tuple[str, bytes]] = []
    skipped: list[str] = []

    def add(name: str, raw: bytes) -> None:
        base = name.replace("\\", "/").rsplit("/", 1)[-1]
        if _skip_name(name, skip_readme):
            if base and not base.startswith("."):
                skipped.append(base)
            return
        ext = base.rsplit(".", 1)[-1].lower() if "." in base else ""
        if ext not in ALLOWED_EXTENSIONS:
            skipped.append(base)
            return
        taken = {n for n, _ in out}
        final, k = base, 2
        while final in taken:  # same file name in two sub-folders
            stem, dot, e = base.rpartition(".")
            final = f"{stem} ({k}).{e}" if dot else f"{base} ({k})"
            k += 1
        out.append((final, raw))

    for name, raw in files:
        if name.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    for info in z.infolist():
                        if not info.is_dir():
                            add(info.filename, z.read(info))
            except zipfile.BadZipFile:
                skipped.append(f"{name} (not a valid zip)")
        else:
            add(name, raw)
    return out, skipped


def _send(case_id: str, files: list[tuple[str, bytes]]):
    """Upload through the API. The real backend also gets the CSV header setting
    (saved with each upload, so reprocessing gives the same text)."""
    if DEMO_MODE:
        return call(api().upload, case_id, files)
    return call(api().upload, case_id, files, has_header=st.session_state.get("tlx_has_header", True))


def upload_any(case_id: str, files: list[tuple[str, bytes]], skip_readme: bool = False) -> None:
    """Upload plain files, files from a folder, or the contents of .zip files."""
    expanded, skipped = expand_uploads(files, skip_readme)
    report_lines: list[tuple[str, str]] = []
    if expanded:
        report = _send(case_id, expanded)
        if report is not None:
            report_lines = _upload_summary(report)
    else:
        report_lines.append(("warning", "No readable files found (PDF, DOCX, CSV, TXT or images)."))
    if skipped:
        shown = ", ".join(skipped[:6]) + (f" and {len(skipped) - 6} more" if len(skipped) > 6 else "")
        report_lines.append(("info", f"Skipped {len(skipped)}: {shown}"))
    st.session_state[f"upload-report-{case_id}"] = report_lines


def files_uploader(key: str, folder: bool = False, label: str | None = None):
    """A dropzone for files + .zip, or (folder=True) for a whole folder."""
    if folder:
        return st.file_uploader(label or "Pick a whole folder", type=ALLOWED_EXTENSIONS, accept_multiple_files="directory", key=key)
    return st.file_uploader(label or "Drop PDF, DOCX, CSV, TXT, images or a .zip", type=ALLOWED_EXTENSIONS + ["zip"],
                            accept_multiple_files=True, key=key)


# ---------------------------------------------------------------------------
# Pretty JSON / JSONL (wrapped, colored with the theme, no sideways scroll)
# ---------------------------------------------------------------------------
_JSON_TOKEN = re.compile(r'("(?:\\.|[^"\\])*")(\s*:)?|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|\b(true|false|null)\b|([{}\[\],])')


def _color_json_line(line: str) -> str:
    out, pos = [], 0
    for m in _JSON_TOKEN.finditer(line):
        out.append(esc(line[pos:m.start()]))
        if m.group(1):
            cls = "jk" if m.group(2) else "js"
            out.append(f'<span class="{cls}">{esc(m.group(1))}</span>' + (esc(m.group(2)) if m.group(2) else ""))
        elif m.group(3):
            out.append(f'<span class="jn">{m.group(3)}</span>')
        elif m.group(4):
            out.append(f'<span class="jb">{m.group(4)}</span>')
        else:
            out.append(f'<span class="jp">{esc(m.group(5))}</span>')
        pos = m.end()
    out.append(esc(line[pos:]))
    return "".join(out)


def pretty_json_html(events: list[dict], mode: str, pretty_lines: bool = False) -> str:
    """JSON: one numbered, wrapped line per row. JSONL: one banded block per record."""
    if mode == "JSON":
        lines = (json.dumps(events, indent=2, ensure_ascii=False) if events else "[]").split("\n")
        rows = "".join(f'<div class="jl"><code style="padding-left:{len(ln) - len(ln.lstrip())}ch">{_color_json_line(ln.lstrip()) or "&nbsp;"}</code></div>'
                       for ln in lines)  # indent as padding, so wrapped lines line up
        return f'<div class="tlx-json">{rows}</div>'
    if not events:
        return '<div class="tlx-json"><div class="jl"><code>(no events)</code></div></div>'
    recs = []
    for e in events:
        text = json.dumps(e, indent=2 if pretty_lines else None, ensure_ascii=False)
        body = "<br>".join(_color_json_line(ln).replace("  ", "&nbsp; ") for ln in text.split("\n"))
        recs.append(f'<div class="jr"><code>{body}</code></div>')
    return f'<div class="tlx-json tlx-jsonl">{"".join(recs)}</div>'

# ---------------------------------------------------------------------------
# Sources sidebar (same behaviour as frontend.py + show/hide all)
# ---------------------------------------------------------------------------
def _upload_summary(report: dict) -> list[tuple[str, str]]:
    lines = []
    if report["loaded"]:
        lines.append(("success", f"Loaded {len(report['loaded'])} file(s)."))
    for item in report["failed"]:
        lines.append(("error", f"{item['filename']}: {item['reason']}"))
    for item in report["warnings"]:
        lines.append(("warning", f"{item['filename']}: {item['message']}"))
    for gap in report["incomplete_coverage"]:
        what = "needs OCR" if gap["needs_ocr"] else f"text {gap['text_coverage']}"
        lines.append(("warning", f"{gap['filename']}: {what}"))
    return lines


def _upload_files(case_id: str, files: list[tuple[str, bytes]]) -> None:
    report = _send(case_id, files)
    if report is not None:
        st.session_state[f"upload-report-{case_id}"] = _upload_summary(report)


def _set_all(view: dict, include: bool) -> None:
    excluded = [] if include else [s["artifact_id"] for s in view["sources"]]
    try:
        api().set_excluded(view["id"], excluded)
    except ApiError as error:
        st.session_state["tlx-error"] = str(error)
    for s in view["sources"]:
        st.session_state.pop(f"include-{s['artifact_id']}", None)


def render_sources_sidebar(view: dict, heading: str = "Sources",
                           blurb: str = "The documents behind this timeline. Untick one to leave it out of the next run.",
                           tile_label=None) -> None:
    case_id = view["id"]
    used: dict[str, int] = {}
    for e in view["events"]:
        used[e.get("source")] = used.get(e.get("source"), 0) + 1
    with st.sidebar:
        st.html(f'<div class="tlx-sidehead">{esc(heading)}</div><p class="tlx-sidesub">{esc(blurb)}</p>')
        if "uploader_key" not in st.session_state:
            st.session_state["uploader_key"] = 0
        uk = st.session_state["uploader_key"]
        quick = files_uploader(f"quick_upload_{uk}")
        with st.expander("Add a whole folder", icon=":material/folder_open:"):
            folder = files_uploader(f"folder_upload_{uk}", folder=True, label="Pick a folder (sub-folders too)")
        skip_readme = st.checkbox("Skip README files inside zips/folders", value=True, key="skip_readme",
                                  help="Test packets often include a README with the answers — leave it out so the model can't peek.")
        st.checkbox("First row of a CSV is column names", value=True, key="tlx_has_header",
                    help="Saved with each upload. Off: rows are kept with 'column N' labels and the run is marked partial.")
        picked = list(quick or []) + list(folder or [])
        if picked:
            upload_any(case_id, [(u.name, u.getvalue()) for u in picked], skip_readme)
            st.session_state["uploader_key"] += 1  # reset the dropzones so files aren't re-added
            st.rerun()
        with st.expander("Paste text instead", icon=":material/content_paste:"):
            qn = st.text_input("Name", placeholder="note.txt", key="quick_name")
            qt = st.text_area("Text", placeholder="Paste artifact text...", key="quick_text")
            if st.button("Add", key="quick_add", width="stretch", type="primary"):
                if not qt.strip():
                    st.error("Paste some text first.")
                else:
                    name = qn.strip() or "pasted-text.txt"
                    if not name.lower().endswith(".txt"):
                        name += ".txt"
                    _upload_files(case_id, [(name, qt.encode("utf-8"))])
                    st.rerun()
        for level, message in st.session_state.pop(f"upload-report-{case_id}", []):
            getattr(st, level)(message)
        if "tlx-error" in st.session_state:
            st.error(st.session_state.pop("tlx-error"))
        st.divider()

        for item in view["failed"]:
            with st.container(key=f"srcfail-{item['artifact_id']}"):
                c1, c2 = st.columns([5, 1], vertical_alignment="center")
                c1.html(f'<span class="tlx-failed">{esc(item["filename"])}</span>')
                if c2.button("", icon=":material/close:", key=f"del-failed-{item['artifact_id']}", type="tertiary"):
                    call(api().remove_source, case_id, item["artifact_id"])
                    st.rerun()
                st.caption(f"Couldn't load: {item['reason']}")

        if not view["sources"]:
            st.caption("No sources yet — add the first one above.")
            return

        c1, c2 = st.columns(2)
        c1.button("Include all", key="src-all", width="stretch", type="tertiary",
                  icon=":material/visibility:", on_click=_set_all, args=(view, True))
        c2.button("Exclude all", key="src-none", width="stretch", type="tertiary",
                  icon=":material/visibility_off:", on_click=_set_all, args=(view, False))

        for source in view["sources"]:
            with st.container(key=f"srctile-{source['artifact_id']}"):
                c1, c2 = st.columns([5, 1], vertical_alignment="center")
                with c1:
                    checked = st.checkbox(
                        tile_label(source) if tile_label else source["name"], value=source["included"],
                        key=f"include-{source['artifact_id']}",
                        help="Unchecked sources are left out of the next timeline run.",
                    )
                    if checked != source["included"]:
                        excluded = [
                            s["artifact_id"] for s in view["sources"]
                            if not (checked if s["artifact_id"] == source["artifact_id"] else s["included"])
                        ]
                        call(api().set_excluded, case_id, excluded)
                        st.rerun()
                with c2:
                    with st.popover("", icon=":material/close:"):
                        st.caption(f"Remove **{source['name']}** from this case?")
                        if st.button("Remove", key=f"del-src-{source['artifact_id']}", type="primary"):
                            call(api().remove_source, case_id, source["artifact_id"])
                            st.rerun()
                n = used.get(source["artifact_id"], 0)
                words = len(source["text"].split())
                st.html(f'<p class="tlx-srcmeta">{words} words · {n} event{"s" if n != 1 else ""}</p>')
                for note in source["notes"]:
                    st.html(f'<p class="tlx-srcnote">⚠ {esc(note)}</p>')
                with st.expander("Preview"):
                    preview = source["text"]
                    st.text(preview[:1000] + ("…" if len(preview) > 1000 else "") if preview else "(no text)")


# ---------------------------------------------------------------------------
# Run panel (Generate / Regenerate)
# ---------------------------------------------------------------------------
def render_run_panel(view: dict, compact: bool = False) -> None:
    c_run, c_model = st.columns([1, 2] if not compact else [1, 1.4], vertical_alignment="center")
    with c_model:
        model = model_picker(f"run-model-{view['id']}")
    with c_run:
        label = "Regenerate timeline" if view["has_run"] else "Generate timeline"
        clicked = st.button(label, type="primary", width="stretch", key=f"run-{view['id']}",
                            icon=":material/auto_awesome:",
                            disabled=not any(s["included"] for s in view["sources"]))
    if clicked:
        with st.spinner("Generating the timeline (one model call per document)..."):
            result = call(api().run, view["id"], model)
        if result is not None:
            st.rerun()
    if view["has_run"]:
        report = view["run"].get("run_report") or {}
        tl = view["run"]["timeline"]
        cost = report.get("cost_usd")
        st.caption(f"Last run {format_date(tl['generated_at'])} · model {tl['model']}"
                   + (f" · ${cost:.4f}" if cost is not None else ""))


def status_banners(view: dict) -> None:
    """Stale-run + partial-run notices (shown by every design)."""
    if view["stale"]:
        st.html('<div class="tlx-banner tlx-banner--info">↻ Sources changed since the last run. '
                "Regenerate to update the timeline.</div>")
    for note in view["notes"]:
        st.html(f'<div class="tlx-banner tlx-banner--warn">⚠ Partial run: {esc(note)}</div>')


# ---------------------------------------------------------------------------
# Logo + navigation
# ---------------------------------------------------------------------------
def home_href() -> str:
    return "?" + urlencode({"nav": "home", **link_params()})


def logo_html(size: int = 48, mono: str = "TL") -> str:
    return (f'<a class="tlx-logo" href="{home_href()}" target="_self" title="All timelines" '
            f'style="width:{size}px;height:{size}px"><span>{esc(mono)}</span></a>')


NAV_EXTRAS = ("page", "src", "day", "from")


def handle_logo_nav() -> None:
    """``?nav=home`` (logo) and ``?open=<case_id>`` (clickable HTML cards) links.

    Case links can also carry ``page``, ``src`` (a source to show), ``day`` (a date to
    select) and ``from`` (the page the link was clicked on, for the Back button). They are
    handed to the design in ``st.session_state["nav_extra"]``."""
    if st.query_params.get("nav") == "home":
        st.session_state["view"] = "home"
        del st.query_params["nav"]
        st.rerun()
    if st.query_params.get("open"):
        st.session_state["timeline_id"] = st.query_params["open"]
        st.session_state["view"] = "case"
        st.session_state["nav_extra"] = {k: st.query_params.get(k) for k in NAV_EXTRAS if st.query_params.get(k)}
        for k in ("open",) + NAV_EXTRAS:
            if k in st.query_params:
                del st.query_params[k]
        st.rerun()


def link_params() -> dict:
    """Query params every link keeps: look settings + anything a design adds (e.g. profile)."""
    return {**{k: setting(k) for k in SETTING_DEFAULTS}, **st.session_state.get("keep_params", {})}


def case_href(case_id: str, **extra) -> str:
    """Link that opens a case (keeps the current look settings)."""
    return "?" + urlencode({"open": case_id, **{k: v for k, v in extra.items() if v}, **link_params()})


def source_reader_html(source: dict, events: list[dict]) -> str:
    """A whole source document with every event excerpt from it highlighted."""
    text = source["text"] or ""
    spans = []
    for e in events:
        for item in e.get("evidence", []):
            s, t = item.get("char_start"), item.get("char_end")
            if item.get("artifact_id") == source["artifact_id"] and s is not None and t is not None and 0 <= s < t <= len(text):
                spans.append((s, t, e))
    spans.sort(key=lambda x: x[0])
    out, pos = [], 0
    for s, t, e in spans:
        if s < pos:
            continue
        out.append(esc(text[pos:s]))
        tip = f"{short_date(e.get('event_date'))} · {TYPE_LABELS.get(e.get('event_type'), '')}: {e.get('summary', '')}"
        out.append(f'<mark title="{esc(tip)}" style="--c:var(--t-{e.get("event_type", "other")})">{esc(text[s:t])}</mark>')
        pos = t
    out.append(esc(text[pos:]))
    note = "" if spans else '<div class="tlx-reader-note">No event excerpt could be located word-for-word in this source.</div>'
    body = "".join(out) if text else "(this source has no text — it may need OCR)"
    return f'{note}<div class="tlx-reader">{body}</div>'


# ---------------------------------------------------------------------------
# Appearance settings — saved in session + URL (?v=1&size=L ...)
# ---------------------------------------------------------------------------
SETTING_CHOICES = {"v": [str(i) for i in range(12)], "size": ["S", "M", "L"], "density": ["cozy", "compact"], "motion": ["on", "off"]}
SETTING_DEFAULTS = {"v": "0", "size": "M", "density": "cozy", "motion": "on"}


def init_settings() -> None:
    for k, d in SETTING_DEFAULTS.items():
        if f"ui_{k}" not in st.session_state:
            v = st.query_params.get(k, d)
            st.session_state[f"ui_{k}"] = v if v in SETTING_CHOICES[k] else d


def setting(k: str) -> str:
    return st.session_state.get(f"ui_{k}", SETTING_DEFAULTS[k])


def _sync(k: str, wkey: str) -> None:
    v = st.session_state.get(wkey)
    if isinstance(v, bool):
        v = "on" if v else "off"
    if v in SETTING_CHOICES[k]:
        st.session_state[f"ui_{k}"] = v
        st.query_params[k] = v


def settings_menu(design: dict, label: str = "Look") -> None:
    with st.popover(label, icon=":material/palette:", width="stretch"):
        st.markdown(f"**{design['name']}**  \n<span style='opacity:.7'>{design['tagline']}</span>",
                    unsafe_allow_html=True)
        st.segmented_control("Color variation", [str(i) for i in range(len(design["variants"]))],
                             format_func=lambda i: design["variants"][int(i)][0], default=setting("v"),
                             key="w_v", on_change=_sync, args=("v", "w_v"))
        c1, c2 = st.columns(2)
        c1.segmented_control("Text size", SETTING_CHOICES["size"], format_func={"S": "A−", "M": "A", "L": "A+"}.get,
                             default=setting("size"), key="w_size", on_change=_sync, args=("size", "w_size"))
        c2.segmented_control("Spacing", SETTING_CHOICES["density"],
                             format_func={"cozy": "Comfortable", "compact": "Compact"}.get,
                             default=setting("density"), key="w_density", on_change=_sync, args=("density", "w_density"))
        st.toggle("Animations", value=setting("motion") == "on", key="w_motion", on_change=_sync, args=("motion", "w_motion"))
        st.caption("Saved in the page link — copy the URL to share this exact look.")


# ---------------------------------------------------------------------------
# CSS
# ---------------------------------------------------------------------------
TYPE_COLORS_DARK = {"loss": "#ff7a85", "contact": "#6cb8ff", "inspection": "#ffb45e", "estimate": "#c99bff",
                    "repair": "#3fd6c0", "payment": "#7fe08a", "decision": "#ffd85e", "other": "#a3b1c2"}
TYPE_COLORS_LIGHT = {"loss": "#d9364b", "contact": "#2470d8", "inspection": "#c4730c", "estimate": "#8445db",
                     "repair": "#0f9483", "payment": "#2b9446", "decision": "#a67c00", "other": "#5f6e80"}


def ink_for(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return "#111114" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.55 else "#ffffff"


def apply_design(design: dict) -> None:
    """Inject fonts, tokens, shared widget CSS and the design's own CSS."""
    v = int(setting("v"))
    _, accent, accent2 = design["variants"][v if v < len(design["variants"]) else 0]
    scale = {"S": 0.93, "M": 1.0, "L": 1.1}[setting("size")]
    pad, gap = ("0.8rem", "0.55rem") if setting("density") == "compact" else ("1.15rem", "0.9rem")
    tokens = dict(design["tokens"])
    tokens.update({"--accent": accent, "--accent-2": accent2, "--ink": ink_for(accent),
                   "--scale": str(scale), "--pad": pad, "--gap": gap})
    for t, c in design.get("types", TYPE_COLORS_DARK).items():
        tokens[f"--t-{t}"] = c
    fams = "&".join(f"family={f}" for f in design["fonts"])
    css = [f"@import url('https://fonts.googleapis.com/css2?{fams}&display=swap');",
           ":root{" + "".join(f"{k}:{val};" for k, val in tokens.items()) + "}",
           WIDGET_CSS, COMMON_CSS, design["css"]]
    if setting("motion") == "off":
        css.append("*,*::before,*::after{animation:none!important;transition:none!important}")
    st.html("<style>" + "\n".join(css) + "</style>")


def page_setup(design: dict) -> None:
    st.set_page_config(page_title=f"Claims timeline · {design['name']}",
                       page_icon=design.get("icon", "🗂️"),
                       layout="wide")
    init_settings()
    handle_logo_nav()
    apply_design(design)
    password_gate()
    health_gate()
    if DEMO_MODE:
        st.html('<div class="tlx-demo" title="Running without the project backend: sample cases only, '
                'changes are saved in demo_cases.json next to this file. Generate timeline re-uses the saved events.">'
                "DEMO · sample cases</div>")
    if "view" not in st.session_state:
        st.session_state["view"] = "home"


def route(render_home, render_case) -> None:
    if st.session_state["view"] == "case" and st.session_state.get("timeline_id"):
        render_case(st.session_state["timeline_id"])
    else:
        st.session_state["view"] = "home"
        render_home()


# Streamlit widgets themed from the CSS variables. Written for Streamlit 1.67
# (react-aria widgets) with fallbacks for older BaseWeb selectors. These hook
# into Streamlit's internal markup: re-check after upgrading Streamlit.
WIDGET_CSS = r"""
html { font-size: calc(16px * var(--scale)); }
.stApp { background: var(--bg) !important; background-size: var(--bg-size, auto) !important; background-attachment: fixed !important;
  color: var(--text); font-family: var(--font-body); color-scheme: var(--scheme, dark); }
[data-testid="stHeader"] { background: transparent !important; }
[data-testid="stAppDeployButton"], [data-testid="stMainMenu"] { display: none !important; }
/* the (transparent) header must not block clicks on the first row of the page */
[data-testid="stHeader"], [data-testid="stHeader"] [data-testid="stToolbar"] { pointer-events: none !important; }
[data-testid="stHeader"] button, [data-testid="stHeader"] a { pointer-events: auto !important; }
[data-testid="stMainBlockContainer"] { max-width: var(--maxw, 1300px); padding-top: 1.6rem; }
::selection { background: var(--accent); color: var(--ink); }
* { scrollbar-width: thin; scrollbar-color: color-mix(in srgb, var(--accent) 45%, transparent) transparent; }
[data-testid="stIconMaterial"] { font-family: "Material Symbols Rounded" !important; font-weight: normal !important; font-style: normal !important; letter-spacing: normal !important; text-transform: none !important; }
p, li, label, input, textarea, [data-testid="stMarkdownContainer"] { font-family: var(--font-body); }
[data-testid="stMarkdownContainer"], [data-testid="stMarkdownContainer"] p, [data-testid="stMarkdownContainer"] li { color: var(--text); }
.stApp h1, .stApp h2, .stApp h3 { font-family: var(--font-head) !important; color: var(--text) !important; }
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p { color: var(--muted) !important; }
[data-testid="stWidgetLabel"] p { color: var(--muted) !important; font-weight: 600; font-size: .8rem; }
hr { border-color: var(--border) !important; }
code { font-family: var(--font-mono); }
[data-testid="stSidebar"] { background: var(--sidebar) !important; border-right: 1px solid var(--border); }
[data-testid="stSidebar"] > div { background: transparent !important; }
[data-testid="stSidebarCollapseButton"] button, [data-testid="stExpandSidebarButton"] { color: var(--text) !important; }

/* buttons */
button[data-testid^="stBaseButton"], [data-testid="stPopoverButton"] { font-family: var(--font-body) !important; border-radius: var(--btn-radius) !important;
  transition: transform .15s ease, box-shadow .2s ease, border-color .2s ease, background .2s ease; }
button[data-testid="stBaseButton-secondary"], [data-testid="stPopoverButton"], [data-testid="stFileUploaderDropzone"] button {
  background: var(--surface-2) !important; color: var(--text) !important; border: 1px solid var(--border) !important; }
button[data-testid="stBaseButton-secondary"]:hover, [data-testid="stPopoverButton"]:hover { border-color: var(--accent) !important; color: var(--accent) !important; transform: translateY(-1px); }
button [data-testid="stMarkdownContainer"], button [data-testid="stMarkdownContainer"] p { color: inherit !important; }
button[data-testid="stBaseButton-primary"] { background: var(--btn, linear-gradient(120deg, var(--accent), var(--accent-2))) !important; border: none !important; font-weight: 600 !important; box-shadow: var(--btn-shadow, 0 10px 26px -14px var(--accent)) !important; }
button[data-testid="stBaseButton-primary"], button[data-testid="stBaseButton-primary"] * { color: var(--btn-ink, var(--ink)) !important; }
button[data-testid="stBaseButton-primary"]:hover { transform: translateY(-1px); filter: brightness(1.06); }
button[data-testid="stBaseButton-tertiary"] { color: var(--muted) !important; }
button[data-testid="stBaseButton-tertiary"]:hover { color: var(--accent) !important; }
button:disabled { opacity: .45; }

/* text inputs + selects */
[data-testid="stTextInputRootElement"], [data-testid="stSelectbox"] [role="group"], [data-baseweb="input"], [data-baseweb="select"] > div {
  background: var(--field) !important; border-color: var(--border) !important; border-radius: var(--field-radius, var(--radius-sm)) !important; }
[data-testid="stTextAreaRootElement"], [data-baseweb="textarea"] { background: var(--field) !important; border-color: var(--border) !important; border-radius: min(var(--radius-sm), 14px) !important; }
[data-testid="stTextInputRootElement"]:focus-within, [data-testid="stTextAreaRootElement"]:focus-within, [data-testid="stSelectbox"] [role="group"]:focus-within {
  border-color: var(--accent) !important; box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 22%, transparent) !important; }
input, textarea { color: var(--text) !important; -webkit-text-fill-color: var(--text) !important; caret-color: var(--accent); background: transparent !important; }
input::placeholder, textarea::placeholder { color: var(--muted) !important; -webkit-text-fill-color: var(--muted) !important; opacity: .75; }
[data-testid="stSelectbox"] button svg, [data-testid="stTextInputIcon"] { color: var(--muted) !important; }
[data-testid="stSelectboxVirtualDropdown"], [role="listbox"], [data-baseweb="menu"] { background: var(--surface-solid) !important; border: 1px solid var(--border) !important; border-radius: 12px !important; color: var(--text) !important; }
[role="listbox"] [role="option"], [role="listbox"] [role="option"] * { color: var(--text) !important; background: transparent; }
[role="listbox"] [role="option"][data-focused="true"], [role="listbox"] [role="option"][data-selected="true"], [role="option"][aria-selected="true"] { background: color-mix(in srgb, var(--accent) 16%, transparent) !important; }

/* pills + segmented control */
[data-testid="stButtonGroup"] button { background: var(--surface-2) !important; color: var(--muted) !important; border: 1px solid var(--border) !important; font-family: var(--font-body) !important; }
[data-testid="stButtonGroup"] button:hover { color: var(--accent) !important; border-color: var(--accent) !important; }
[data-testid="stButtonGroup"] button p, [data-testid="stButtonGroup"] button span { color: inherit !important; }
[data-testid="stButtonGroup"] button[aria-checked="true"], [data-testid="stButtonGroup"] button[aria-pressed="true"], [data-testid="stButtonGroup"] button[data-selected="true"], [data-testid="stButtonGroup"] button[kind$="Active"] {
  background: var(--accent) !important; color: var(--ink) !important; border-color: var(--accent) !important; }
[data-testid="stButtonGroup"] button[aria-checked="true"] *, [data-testid="stButtonGroup"] button[aria-pressed="true"] *, [data-testid="stButtonGroup"] button[data-selected="true"] * { color: var(--ink) !important; }

/* checkbox + toggle */
[data-testid="stCheckbox"]:not(:has([role="switch"])) label > div:first-of-type { background: var(--field) !important; border-color: var(--muted) !important; }
[data-testid="stCheckbox"][data-selected="true"]:not(:has([role="switch"])) label > div:first-of-type { background: var(--accent) !important; border-color: var(--accent) !important; }
[data-testid="stCheckbox"] label > div:first-of-type polyline { stroke: var(--ink) !important; }
[data-testid="stCheckbox"]:has([role="switch"]) label > div:first-of-type { background: color-mix(in srgb, var(--muted) 40%, transparent) !important; }
[data-testid="stCheckbox"][data-selected="true"]:has([role="switch"]) label > div:first-of-type { background: var(--accent) !important; }
[data-testid="stCheckbox"]:has([role="switch"]) label > div:first-of-type > div { background: #fff !important; }
[data-testid="stCheckbox"] [data-testid="stWidgetLabel"] p { color: var(--text) !important; }
[data-testid="stSlider"] div[style*="translate(-50%, -50%)"] { background: var(--accent) !important; border-color: var(--accent) !important; }
[data-testid="stSliderThumbValue"] { color: var(--accent) !important; }

/* containers */
[data-testid="stExpander"] details { background: var(--surface) !important; border: 1px solid var(--border) !important; border-radius: min(var(--radius-sm), 16px) !important; }
[data-testid="stExpander"] summary { color: var(--text) !important; background: transparent !important; }
[data-testid="stExpander"] summary:hover { color: var(--accent) !important; }
[data-testid="stExpander"] summary p { color: inherit !important; font-weight: 600; }
[data-testid="stPopoverBody"] { background: var(--surface-solid) !important; color: var(--text) !important; border: 1px solid var(--border) !important; border-radius: min(var(--radius), 18px) !important; }
[data-testid="stDialog"] > div { background: var(--surface-solid) !important; color: var(--text) !important; border: 1px solid var(--border) !important; border-radius: min(var(--radius), 22px) !important; }
[data-testid="stDialog"] h2 { font-family: var(--font-head) !important; color: var(--text) !important; }
[data-testid="stToast"] { background: var(--surface-solid) !important; border: 1px solid var(--border); }
[data-testid="stToast"] * { color: var(--text) !important; }
[data-testid="stCode"] pre, [data-testid="stCode"] > div { background: var(--code-bg) !important; border-radius: 12px !important; }
[data-testid="stAlert"] > div { border-radius: 12px; }
[data-testid="stFileUploaderDropzone"] { min-height: 170px; background: color-mix(in srgb, var(--accent) 7%, transparent) !important;
  border: 2px dashed color-mix(in srgb, var(--accent) 55%, transparent) !important; border-radius: var(--drop-radius, var(--radius)) !important; }
[data-testid="stFileUploaderDropzoneInstructions"] * { color: var(--muted) !important; }
[data-testid="stFileUploaderFile"] * { color: var(--text) !important; }
[class*="st-key-srctile-"], [class*="st-key-srcfail-"] { background: var(--surface); border: 1px solid var(--border); border-radius: var(--tile-radius, 14px);
  padding: .65rem .75rem; gap: .25rem !important; }
[class*="st-key-srcfail-"] { border-style: dashed; opacity: .85; }
"""

# Shared component classes every design can restyle.
COMMON_CSS = r"""
.tlx-card { position: relative; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
  box-shadow: var(--shadow); backdrop-filter: blur(var(--blur)); -webkit-backdrop-filter: blur(var(--blur)); }
.tlx-pad { padding: var(--pad); }
.tlx-pre { background: var(--code-bg); color: #e8e8ee; padding: .8rem 1rem; border-radius: 10px; font-family: var(--font-mono); font-size: .85rem; white-space: pre-wrap; }
.tlx-logo { display: grid; place-items: center; overflow: hidden; border-radius: var(--logo-radius, 14px); text-decoration: none !important;
  background: linear-gradient(135deg, var(--accent), var(--accent-2)); color: var(--ink) !important; font-family: var(--font-head); font-weight: 700; }
.tlx-money { color: var(--accent); font-weight: 700; white-space: nowrap; }
.tlx-pill { display: inline-flex; align-items: center; gap: 6px; font-size: .74rem; font-weight: 700; letter-spacing: .04em; text-transform: uppercase;
  padding: 4px 11px; border-radius: 999px; color: var(--c); background: color-mix(in srgb, var(--c) 15%, transparent); border: 1px solid color-mix(in srgb, var(--c) 45%, transparent); white-space: nowrap; }
.tlx-badge { display: inline-flex; align-items: center; font-family: var(--font-mono); font-size: .68rem; letter-spacing: .06em; text-transform: uppercase;
  padding: 3px 9px; border-radius: 999px; border: 1px solid var(--border); color: var(--muted); white-space: nowrap; }
.tlx-badge--ok { color: #2fbf71; border-color: color-mix(in srgb, #2fbf71 45%, transparent); }
.tlx-badge--warn { color: #e09a00; border-color: color-mix(in srgb, #e09a00 50%, transparent); }
.tlx-badge--bad { color: #e5484d; border-color: color-mix(in srgb, #e5484d 50%, transparent); }
.tlx-flag { margin-top: .5rem; padding: .45rem .7rem; border-radius: 10px; font-size: .86rem; color: var(--text);
  background: color-mix(in srgb, #f5a524 14%, transparent); border: 1px solid color-mix(in srgb, #f5a524 45%, transparent); }
.tlx-flag--conflict { background: color-mix(in srgb, #e5484d 12%, transparent); border-color: color-mix(in srgb, #e5484d 45%, transparent); }
.tlx-evidence { margin-top: .6rem; }
.tlx-evidence summary { cursor: pointer; font-size: .8rem; font-weight: 700; color: var(--accent); list-style: none; }
.tlx-evidence summary::-webkit-details-marker { display: none; }
.tlx-evidence summary::before { content: "▸ "; } .tlx-evidence[open] summary::before { content: "▾ "; }
.tlx-quote { margin: .5rem 0 0; padding: .65rem .85rem; border-left: 3px solid var(--accent); border-radius: 0 10px 10px 0;
  background: color-mix(in srgb, var(--accent) 7%, transparent); font-family: var(--font-mono); font-size: .78rem; line-height: 1.6; color: var(--text); white-space: pre-wrap; word-break: break-word; }
.tlx-quote mark { background: color-mix(in srgb, var(--accent) 38%, transparent); color: var(--text); padding: 0 2px; border-radius: 3px; }
.tlx-from { display: block; font-family: var(--font-body); font-weight: 700; font-size: .78rem; margin-bottom: .3rem; color: var(--text); }
.tlx-banner { padding: .6rem .9rem; border-radius: 12px; font-size: .9rem; margin: .3rem 0; color: var(--text); }
.tlx-banner--info { background: color-mix(in srgb, #3b82f6 14%, transparent); border: 1px solid color-mix(in srgb, #3b82f6 45%, transparent); }
.tlx-banner--warn { background: color-mix(in srgb, #f5a524 14%, transparent); border: 1px solid color-mix(in srgb, #f5a524 45%, transparent); }
.tlx-sidehead { font-family: var(--font-head); font-size: 1.4rem; font-weight: 700; color: var(--text); margin-top: .2rem; }
.tlx-sidesub { color: var(--muted); font-size: .84rem; line-height: 1.45; margin: .2rem 0 .6rem; }
.tlx-srcmeta { font-family: var(--font-mono); font-size: .72rem; color: var(--muted); margin: 0; }
.tlx-srcnote { font-size: .76rem; color: #e09a00; margin: 0; }
.tlx-failed { text-decoration: line-through; color: var(--muted); font-size: .9rem; }
.tlx-json { font-family: var(--font-mono); font-size: .8rem; line-height: 1.6; color: var(--text); counter-reset: jl; }
.tlx-json .jl { display: grid; grid-template-columns: 3.2em 1fr; counter-increment: jl; }
.tlx-json .jl::before { content: counter(jl); text-align: right; padding-right: .9em; color: var(--muted); opacity: .6; user-select: none; }
.tlx-json code { font-family: inherit; background: none !important; color: inherit; padding: 0; display: block; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; }
.tlx-json .jk { color: var(--accent); font-weight: 700; }
.tlx-json .js { color: color-mix(in srgb, var(--popdeep, var(--accent)) 55%, var(--text)); }
.tlx-json .jn { color: color-mix(in srgb, var(--accent) 70%, #b0662b); font-weight: 700; }
.tlx-json .jb { color: var(--accent); font-style: italic; }
.tlx-json .jp { color: var(--muted); }
.tlx-jsonl { counter-reset: jr; }
.tlx-jsonl .jr { counter-increment: jr; position: relative; padding: .55rem .8rem .55rem 3.4em; border-radius: 8px; }
.tlx-jsonl .jr:nth-child(odd) { background: color-mix(in srgb, var(--accent) 8%, transparent); }
.tlx-jsonl .jr::before { content: counter(jr); position: absolute; left: .4em; top: .55rem; width: 2.2em; text-align: right; color: var(--muted); opacity: .7; }
.tlx-reader { font-family: var(--font-mono); font-size: .82rem; line-height: 1.75; white-space: pre-wrap; word-break: break-word; color: var(--text);
  max-height: 520px; overflow: auto; padding: 1rem 1.1rem; border-radius: 12px; background: color-mix(in srgb, var(--text) 4%, transparent); border: 1px solid var(--border); }
.tlx-reader mark { background: color-mix(in srgb, var(--c) 30%, transparent); color: var(--text); border-bottom: 2px solid var(--c); padding: 0 2px; border-radius: 3px; cursor: help; }
.tlx-reader-note { font-size: .82rem; color: var(--muted); margin-bottom: .5rem; }
.tlx-demo { position: fixed; right: 14px; bottom: 12px; z-index: 70; font: 700 .68rem/1 var(--font-mono); letter-spacing: .1em; padding: 7px 11px;
  border-radius: 999px; background: var(--accent); color: var(--ink); opacity: .85; cursor: help; }
.tlx-empty { text-align: center; padding: 2.4rem 1rem; color: var(--muted); }
.tlx-empty b { display: block; color: var(--text); font-size: 1.15rem; margin: .4rem 0; font-family: var(--font-head); }
@keyframes tlx-rise { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: none; } }
@keyframes tlx-fade { from { opacity: 0; } to { opacity: 1; } }
"""


def empty_state(icon: str, title: str, text: str) -> str:
    return f'<div class="tlx-card tlx-empty"><div style="font-size:2.4rem">{icon}</div><b>{esc(title)}</b>{esc(text)}</div>'


def no_events_message(view: dict, events: list[dict]) -> str:
    if not view["has_run"]:
        return empty_state("🧩", "No timeline yet", "Add sources in the sidebar, then click Generate timeline.")
    if not events:
        return empty_state("🫙", "No events", "The last run found no events in the included sources.")
    return empty_state("🔍", "Nothing matches", "No events match the current filters.")
