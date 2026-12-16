# What the claim review screen shows, worked out from the backend's JSON.
# No Streamlit here, so it can be tested offline (tests/test_review.py).

import csv
import html
import io
import json
import zipfile
from datetime import date
from pathlib import PurePosixPath

# taxonomy order, so the type filter reads like the schema
EVENT_TYPES = ["loss", "contact", "inspection", "estimate", "repair", "payment", "decision", "other"]

# muted tones: the pill gets a faint tint of the color and the color as text
DARK_TYPE_COLORS = {
    "loss": "#e0787a",
    "contact": "#7aaee8",
    "inspection": "#e3a65c",
    "estimate": "#b48ad6",
    "repair": "#5fbcae",
    "payment": "#8cc47a",
    "decision": "#d9c062",
    "other": "#98a6b3",
}
# deeper tones for the light themes (UI_THEME=editorial or autoowners)
EDITORIAL_TYPE_COLORS = {
    "loss": "#b8324a",
    "contact": "#2f5fa8",
    "inspection": "#a8641c",
    "estimate": "#6f45b5",
    "repair": "#16806f",
    "payment": "#2d7d43",
    "decision": "#8a6d00",
    "other": "#5c6470",
}
LIGHT_THEMES = ("editorial", "autoowners")


def type_colors(theme: str | None) -> dict:
    """Deeper tones on the light looks; the muted ones on the default dark look."""
    return EDITORIAL_TYPE_COLORS if theme in LIGHT_THEMES else DARK_TYPE_COLORS

# "warn" flags need a reviewer's attention, "info" flags just describe the event
FLAG_INFO = {
    "contradiction": ("Contradiction", "warn"),
    "gap": ("Gap", "warn"),
    "ungrounded": ("Ungrounded", "warn"),
    "undated": ("Undated", "warn"),
    "unverified": ("Unverified", "info"),
    "missing_artifact_date": ("No document date", "info"),
    "merged_duplicate": ("Merged duplicate", "info"),
}

LOW_CONFIDENCE = 0.5

# reviewer decisions (issue #49)
DECISION_LABELS = {"confirmed": "Confirmed", "edited": "Edited", "rejected": "Rejected"}
DECISION_FILTERS = ["All but rejected", "Not reviewed yet", "Confirmed", "Edited", "Rejected", "All"]
DEFAULT_DECISION_FILTER = "All but rejected"
EDITABLE_FIELDS = ("event_date", "event_type", "summary")
CONTEXT_CHARS = 280

# What each tag on an event card means, shown when the reviewer hovers over it. The same text for
# every case. Event types come from the schema's taxonomy, so the UI and the prompt never disagree.
FLAG_DESCRIPTIONS = {
    "contradiction": "Contradiction: the documents disagree about this event (its date, amount or type). "
                     "Both values are kept and listed under the summary. Check which one is right.",
    "gap": "Gap: something this event needs is missing, for example a payment with no estimate, "
           "or a document that is mentioned but isn't in the case.",
    "ungrounded": "Ungrounded: the quote for this event wasn't found in its document, so the evidence "
                  "can't be highlighted. Treat the event with care.",
    "undated": "Undated: no document gives a date for this event, so it is listed apart at the end "
               "instead of being guessed into the order.",
    "unverified": "Unverified: no second check has compared this event with the documents. Tick "
                  "\"Also verify doubtful events\" when you generate the timeline to check the doubtful ones.",
    "missing_artifact_date": "No document date: the source document doesn't say when it was written. "
                             "So a relative date in it, such as \"two days ago\", can't be turned into a date.",
    "merged_duplicate": "Merged duplicate: more than one document tells this same event, so they were "
                        "joined into one card. Open Evidence to see each document's passage.",
}
LOW_CONFIDENCE_TIP = ("Low confidence: the pipeline's confidence is below 0.5. The date may be inferred, "
                      "the quote may be weak, or documents may disagree. Check the evidence.")
CONFLICT_TIP = "Conflict: the documents give different values for this event. The values are listed under the summary."
VERDICT_DESCRIPTIONS = {
    "supported": "Verified by retrieval: a second model call found a passage that states this event, "
                 "and code checked that its quote is in the document.",
    "corrected": "Corrected by verifier: a passage gives a different date, amount or type. The new value "
                 "is used, and the old one is kept as a conflict.",
    "unsupported": "Not confirmed by retrieval: no passage found by the second check states this event.",
}


def type_description(event_type: str) -> str:
    from timeline_pipeline.schema import EVENT_TYPE_TAXONOMY, EventType
    try:
        definition, example = EVENT_TYPE_TAXONOMY[EventType(event_type)]
    except (ValueError, KeyError):
        return event_type.capitalize()
    return f"{event_type.capitalize()}: {definition} Example: {example}"


def flag_description(flag: str) -> str:
    return FLAG_DESCRIPTIONS.get(flag, flag.replace("_", " ").capitalize())


def event_issues(event: dict, verification: dict | None = None) -> list[str]:
    """Problems a reviewer should look at. Unverified, merged and undated events aren't problems
    by themselves, so they don't count."""
    issues = []
    flags = set(event.get("flags") or [])
    if "contradiction" in flags or event.get("conflicts"):
        values = "; ".join(f"{c['attribute']}: {', '.join(c['values'])}" for c in event.get("conflicts") or [])
        issues.append("Documents disagree" + (f" ({values})" if values else ""))
    if "gap" in flags:
        issues.append("Something this event needs is missing")
    if "ungrounded" in flags:
        issues.append("Its quote wasn't found in the document")
    if (event.get("confidence") or 0.0) < LOW_CONFIDENCE:
        issues.append(f"Low confidence ({pct(event.get('confidence'))})")
    if verification and verification.get("verdict") in ("corrected", "unsupported"):
        issues.append(VERDICT_DESCRIPTIONS[verification["verdict"]].split(":")[0])
    return issues


def thread_items(events: list[dict], names: dict[str, str], verification: dict | None = None) -> list[dict]:
    """The events in order, each with a plain explanation, for the thread view."""
    verification = verification or {}
    items = []
    for event in sort_events(events):
        documents = {e["artifact_id"] for e in event.get("evidence") or []} or {event.get("source")}
        source = names.get(event.get("source"), event.get("source") or "unknown document")
        basis = event.get("date_basis") or "unknown"
        if not event.get("event_date"):
            when = "No document gives a date for it."
        elif basis == "explicit":
            when = "The date is written in the document."
        elif basis in ("relative", "cross_artifact"):
            phrase = f" (\"{event['date_text']}\")" if event.get("date_text") else ""
            when = f"The date was worked out from other dates{phrase}."
        else:
            when = f"The date is {basis.replace('_', ' ')}."
        told = f"Told by {len(documents)} documents, shown here from {source}." if len(documents) > 1 \
            else f"From {source}."
        issues = event_issues(event, verification.get(event.get("event_id")))
        items.append({
            "iso": (event.get("event_date") or "")[:10] or None,
            "source": source,
            "documents": len(documents),
            "confidence": round(event.get("confidence") or 0.0, 2),
            "date": format_date(event.get("event_date")) if event.get("event_date") else "Undated",
            "type": event.get("event_type") or "other",
            "summary": event.get("summary", ""),
            "explanation": f"{when} {told} Confidence {pct(event.get('confidence'))}.",
            "issues": issues,
            "problem": bool(issues),
        })
    return items


def plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


def pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.0f}%"


def needs_review(event: dict, verification: dict | None = None) -> bool:
    """An event a reviewer should check: a real issue (event_issues), no date, or a date that was
    worked out instead of written in the document."""
    if event_issues(event, verification):
        return True
    return not event.get("event_date") or (event.get("date_basis") or "explicit") != "explicit"


def format_date(iso: str | None) -> str:
    try:
        day = date.fromisoformat(iso[:10])
    except (ValueError, TypeError):
        return iso or "—"
    return f"{day:%b} {day.day}, {day.year}"


def format_day_heading(iso: str | None) -> str:
    if not iso:
        return "Undated"
    try:
        day = date.fromisoformat(iso[:10])
    except ValueError:
        return iso
    return f"{day:%A}, {day:%B} {day.day}, {day.year}"


def run_status(run: dict | None) -> dict:
    # label + tone for the header, from the saved run's report (never guessed)
    if run is None:
        return {"label": "Not generated", "tone": "muted", "detail": "No timeline has been generated for this case."}

    report = run.get("run_report")
    if report is None:
        return {"label": "No run report", "tone": "muted",
                "detail": "This run was imported without a run report, so skipped documents can't be listed."}

    if report.get("status") == "complete":
        return {"label": "Complete", "tone": "ok",
                "detail": f"All {report.get('documents_loaded', 0)} loaded documents were processed."}

    processed = (report.get("documents_extracted") or 0) + (report.get("documents_cached") or 0)
    if processed == 0 and (report.get("documents_loaded") or 0) > 0:
        return {"label": "Failed", "tone": "bad", "detail": "No document could be extracted in this run."}

    reasons = report.get("partial_reasons") or []
    return {"label": "Partial", "tone": "warn",
            "detail": reasons[0] if reasons else "Some documents were not processed."}


def failure_reasons(report: dict) -> list[str]:
    # each distinct error once, with the files it hit
    files_by_reason: dict[str, list[str]] = {}
    for item in report.get("files_not_processed") or []:
        if item.get("status") == "failed":
            files_by_reason.setdefault(item.get("reason") or "no reason given", []).append(item["filename"])
    return [f"{reason} ({', '.join(files)})" for reason, files in files_by_reason.items()]


def source_name(source: dict | None, fallback: str) -> str:
    if source is None:
        return fallback
    return source.get("name") or source.get("filename") or fallback


def matches_search(event: dict, filename: str, query: str) -> bool:
    # every word has to appear in the summary or the source's filename
    haystack = f"{event.get('summary', '')} {filename}".lower()
    return all(word in haystack for word in query.lower().split())


NO_FLAGS = "No flags"


def flag_options(events: list[dict]) -> list[str]:
    # "All", every flag present in these events (in FLAG_INFO order), and "No flags" if some have none
    present = {flag for event in events for flag in event.get("flags", [])}
    options = ["All"] + [flag for flag in FLAG_INFO if flag in present]
    options += sorted(present - set(FLAG_INFO))
    if any(not event.get("flags") for event in events):
        options.append(NO_FLAGS)
    return options


def flag_label(option: str) -> str:
    if option in ("All", NO_FLAGS):
        return option
    return FLAG_INFO.get(option, (option.replace("_", " ").capitalize(), "info"))[0]


# SG-5 verification verdicts, shown on events of runs made with verify
VERDICT_INFO = {
    "supported": ("Verified by retrieval", "info"),
    "corrected": ("Corrected by verifier", "warn"),
    "unsupported": ("Not confirmed by retrieval", "warn"),
}


def verification_by_event(run_report: dict | None) -> dict[str, dict]:
    # event_id -> the verification entry; empty for runs made without verify
    verification = (run_report or {}).get("verification") or {}
    return {entry["event_id"]: entry for entry in verification.get("entries", []) if entry.get("status") == "checked"}


def ocr_note(source: dict) -> str | None:
    # OCR'd text can contain misreads, so the reviewer should know where it came from
    if not source.get("ocr"):
        return None
    note = "Text read by OCR (may contain misreads)"
    handwritten = source.get("handwritten") or 0.0
    if handwritten >= 0.3:
        note += f"; about {handwritten:.0%} handwritten"
    return note


def filter_events(events: list[dict], names: dict[str, str], query: str = "", event_type: str = "All",
                  source: str = "All", min_confidence: float = 0.0, flag: str = "All",
                  review_only: bool = False, verification: dict | None = None,
                  decision: str = DEFAULT_DECISION_FILTER) -> list[dict]:
    visible = []
    for event in events:
        decided = (event.get("review") or {}).get("decision")
        if review_only and (decided or not needs_review(event, (verification or {}).get(event.get("event_id")))):
            continue  # a reviewer already decided it
        if not decision_matches(decided, decision):
            continue
        if event_type != "All" and event.get("event_type") != event_type:
            continue
        flags = event.get("flags", [])
        if flag == NO_FLAGS and flags:
            continue
        if flag not in ("All", NO_FLAGS) and flag not in flags:
            continue
        if source != "All" and event.get("source") != source:
            continue
        if (event.get("confidence") or 0.0) < min_confidence:
            continue
        if query.strip() and not matches_search(event, names.get(event.get("source"), ""), query):
            continue
        visible.append(event)
    return visible


# ---------------------------------------------------------------------------
# Reviewer decisions (issue #49): confirmed / edited / rejected, saved in the backend
# ---------------------------------------------------------------------------


def decision_matches(decided: str | None, choice: str) -> bool:
    if choice == "All":
        return True
    if choice == "All but rejected":
        return decided != "rejected"
    if choice == "Not reviewed yet":
        return decided is None
    return decided == choice.lower()


def apply_reviews(events: list[dict], reviews: dict[str, dict]) -> list[dict]:
    """The events as the reviewer left them: an edited event shows its new values and keeps the
    model's values in "original"; every reviewed event carries its decision in "review".
    The input events are not changed."""
    out = []
    for event in events:
        review = reviews.get(event.get("event_id"))
        if not review:
            out.append(event)
            continue
        shown = {**event, "review": review}
        if review.get("decision") == "edited":
            edits = {k: v for k, v in (review.get("edits") or {}).items() if k in EDITABLE_FIELDS and v}
            shown["original"] = {k: event.get(k) for k in edits}
            shown.update(edits)
        out.append(shown)
    return out


def review_line(review: dict | None) -> str:
    """'Confirmed by Ana on Dec 3, 2026', or '' when nobody decided yet."""
    if not review:
        return ""
    when = format_date((review.get("at") or "")[:10]) if review.get("at") else ""
    line = f"{DECISION_LABELS.get(review.get('decision'), review.get('decision'))} by {review.get('by', '?')}"
    return line + (f" on {when}" if when else "")


def estimate_run(documents: int, last_report: dict | None) -> dict:
    """What a run will cost before the click (issue #39): the last run's cost per extracted document,
    else about $0.009 a document. Cached documents cost nothing, so this is an upper bound."""
    per_doc, basis = 0.009, "about $0.009 a document"
    report = last_report or {}
    extracted = report.get("documents_extracted") or 0
    if extracted and report.get("cost_usd") is not None:
        per_doc, basis = report["cost_usd"] / extracted, "the last run's cost per document"
    seconds = None
    total = (report.get("durations") or {}).get("total_seconds")
    if total and report.get("documents_loaded"):
        seconds = total / report["documents_loaded"] * documents
    return {"cost": per_doc * documents, "basis": basis, "seconds": seconds}


def document_pages(source: dict) -> list[tuple[int | None, str]]:
    """A source's text split into its pages, for the document viewer (issue #46). Only PDFs have
    real pages; other files are one block with no page number."""
    text = source.get("text") or ""
    pages = source.get("pages") or []
    if source.get("mime_type") != "application/pdf" or len(pages) < 2:
        return [(None, text)]
    return [(p["page_number"], text[p["char_start"]:p["char_end"]]) for p in pages]


def sort_events(events: list[dict]) -> list[dict]:
    # undated events go last, never guessed into the order; same-day events keep the run's order
    return sorted(events, key=lambda e: (e.get("event_date") is None, e.get("event_date") or ""))


def group_by_date(events: list[dict]) -> list[tuple[str | None, list[dict]]]:
    groups: list[tuple[str | None, list[dict]]] = []
    for event in sort_events(events):
        day = event.get("event_date")
        if groups and groups[-1][0] == day:
            groups[-1][1].append(event)
        else:
            groups.append((day, [event]))
    return groups


def evidence_page(item: dict, artifact: dict | None) -> int | None:
    # only PDF pages are real pages; TXT/DOCX/CSV are one logical page, so they get none
    if artifact is None or artifact.get("mime_type") != "application/pdf":
        return None
    if item.get("page"):
        return item["page"]
    start = item.get("char_start")
    if start is None:
        return None
    for page in artifact.get("pages", []):
        if page["char_start"] <= start < page["char_end"]:
            return page["page_number"]
    return None


def evidence_where(view: dict) -> str:
    """Where a passage came from, in a reviewer's words: a real PDF page when known.
    Character offsets stay in the data for grounding; they mean nothing in a claim review."""
    return f"page {view['page']}" if view.get("page") else ""


def context_bounds(text: str, start: int, end: int, margin: int = CONTEXT_CHARS) -> tuple[int, int]:
    # widen to whole lines, so the context doesn't start or stop mid-word
    left = max(0, start - margin)
    if left > 0:
        newline = text.find("\n", left, start)  # first line that starts inside the margin
        left = newline + 1 if newline != -1 else left
    right = min(len(text), end + margin)
    if right < len(text):
        newline = text.rfind("\n", end, right)  # last line that ends inside the margin
        right = newline if newline != -1 else right
    return left, right


def evidence_view(item: dict, artifact: dict | None, whole_document: bool = False) -> dict:
    """How to show one evidence item.

    kind is "highlight" (stored offsets point into the artifact text), "excerpt"
    (no usable offsets, only the stored excerpt) or "missing" (nothing stored).
    Offsets are used exactly as stored, never re-found by searching the text.
    """
    excerpt = (item.get("excerpt") or "").strip()
    start, end = item.get("char_start"), item.get("char_end")
    text = artifact.get("text") if artifact else None
    view = {"kind": "missing", "note": None, "excerpt": excerpt, "page": evidence_page(item, artifact)}

    if artifact is None:
        view["note"] = "The cited source isn't in this case anymore, so only the stored excerpt can be shown."
    elif start is None or end is None:
        view["note"] = "No character offsets were stored for this evidence, so it can't be shown in context."
    elif not (0 <= start < end <= len(text)):
        view["note"] = "The stored offsets fall outside the source text, so it can't be shown in context."
    else:
        left, right = (0, len(text)) if whole_document else context_bounds(text, start, end)
        view.update(kind="highlight", before=text[left:start], match=text[start:end], after=text[end:right],
                    cut_before=left > 0, cut_after=right < len(text))
        if excerpt and " ".join(text[start:end].split()) != " ".join(excerpt.split()):
            view["note"] = "The stored excerpt differs from the text at these offsets; the highlight shows the offsets."
        return view

    if excerpt:
        view["kind"] = "excerpt"
    elif view["note"] is None:
        view["note"] = "No excerpt was stored for this evidence."
    return view


def highlight_html(view: dict) -> str:
    before = ("…" if view["cut_before"] else "") + html.escape(view["before"])
    after = html.escape(view["after"]) + ("…" if view["cut_after"] else "")
    return (f'<div class="evidence-text">{before}<mark class="evidence-mark">{html.escape(view["match"])}</mark>'
            f"{after}</div>")


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------
CSV_COLUMNS = ["event_date", "event_type", "summary", "confidence", "date_basis", "date_text", "artifact_date",
               "source_file", "source_excerpt", "flags", "conflicts", "review_decision", "reviewed_by",
               "reviewed_at", "review_note", "model_values", "event_id"]


def events_csv(events: list[dict], names: dict[str, str]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for event in events:
        writer.writerow({
            **event,
            "source_file": names.get(event.get("source"), event.get("source")),
            "flags": "; ".join(event.get("flags") or []),
            "conflicts": "; ".join(f"{c['attribute']}: {', '.join(c['values'])}" for c in event.get("conflicts") or []),
            "review_decision": (event.get("review") or {}).get("decision", ""),
            "reviewed_by": (event.get("review") or {}).get("by", ""),
            "reviewed_at": (event.get("review") or {}).get("at", ""),
            "review_note": (event.get("review") or {}).get("note", ""),
            "model_values": "; ".join(f"{k}: {v}" for k, v in (event.get("original") or {}).items()),
        })
    return out.getvalue()


def events_markdown(title: str, events: list[dict], names: dict[str, str]) -> str:
    lines = [f"# {title}", ""]
    for day, day_events in group_by_date(events):
        lines += [f"## {format_day_heading(day)}", ""]
        for event in day_events:
            source = names.get(event.get("source"), event.get("source") or "unknown document")
            summary = event.get("summary", "")
            if (event.get("review") or {}).get("decision") == "rejected":
                summary = f"~~{summary}~~"
            lines.append(f"- **{(event.get('event_type') or 'other').capitalize()}**: {summary}  ")
            decided = review_line(event.get("review"))
            lines.append(f"  _{source} · confidence {pct(event.get('confidence'))}"
                         + (f" · {decided}" if decided else "") + "_")
            for c in event.get("conflicts") or []:
                lines.append(f"  - Conflicting {c['attribute']}: {', '.join(c['values'])}")
        lines.append("")
    return "\n".join(lines)


def events_jsonl(events: list[dict]) -> str:
    return "\n".join(json.dumps(e) for e in events)


PRINT_CSS = """
body { font: 11pt/1.45 Georgia, 'Times New Roman', serif; color: #111; margin: 2cm; }
h1 { font-size: 20pt; margin: 0 0 .2em; } .sub { color: #555; margin-bottom: 1.5em; }
h2 { font-size: 12pt; border-bottom: 1px solid #999; margin: 1.4em 0 .5em; padding-bottom: .15em; }
.ev { margin: 0 0 .8em; page-break-inside: avoid; }
.type { font: bold 8.5pt/1 Arial, sans-serif; text-transform: uppercase; letter-spacing: .06em; }
.meta { color: #444; font-size: 9pt; } .quote { border-left: 3px solid #bbb; padding-left: .6em; color: #333;
  font-size: 9.5pt; margin-top: .25em; }
.warn { color: #8a1c1c; font-size: 9pt; } .rejected .text { text-decoration: line-through; color: #777; }
@media print { body { margin: 0; } }
"""


def events_print_html(title: str, events: list[dict], names: dict[str, str], generated: str = "") -> str:
    """A light, printable page of the timeline (issue #48): open it in a browser and print or save as PDF."""
    esc = html.escape
    parts = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{esc(title)}</title>"
             f"<style>{PRINT_CSS}</style></head><body><h1>{esc(title)}</h1>"
             f"<div class='sub'>{plural(len(events), 'event')}" + (f" · {esc(generated)}" if generated else "")
             + "</div>"]
    for day, day_events in group_by_date(events):
        parts.append(f"<h2>{esc(format_day_heading(day))}</h2>")
        for event in day_events:
            review = event.get("review") or {}
            source = names.get(event.get("source"), event.get("source") or "unknown document")
            excerpt = (event.get("source_excerpt") or "").strip()
            issues = event_issues(event)
            decided = review_line(review)
            parts.append(
                f"<div class='ev{' rejected' if review.get('decision') == 'rejected' else ''}'>"
                f"<span class='type'>{esc(event.get('event_type') or 'other')}</span> "
                f"<span class='text'>{esc(event.get('summary', ''))}</span>"
                f"<div class='meta'>{esc(source)} · confidence {pct(event.get('confidence'))}"
                + (f" · {esc(decided)}" if decided else "") + "</div>"
                + "".join(f"<div class='warn'>{esc(i)}</div>" for i in issues)
                + (f"<div class='quote'>{esc(excerpt)}</div>" if excerpt else "") + "</div>")
    parts.append("</body></html>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# Uploads: README files and folders
# ---------------------------------------------------------------------------
def is_readme(name: str) -> bool:
    """Test packets carry a README with the packet rules (and sometimes the answers)."""
    return PurePosixPath(name.replace("\\", "/")).name.upper().startswith("README")


def drop_readmes(files: list[tuple[str, bytes]]) -> tuple[list[tuple[str, bytes]], list[str]]:
    """Leave README files out, also inside zips (the zip is rebuilt without them; every other
    entry keeps its path, so the backend unpacks it exactly as before). A zip that can't be
    read is passed on unchanged: the backend reports it."""
    kept, skipped = [], []
    for name, raw in files:
        if is_readme(name):
            skipped.append(name)
            continue
        if name.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as source:
                    readmes = [i for i in source.infolist() if not i.is_dir() and is_readme(i.filename)]
                    if readmes:
                        out = io.BytesIO()
                        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as rebuilt:
                            for info in source.infolist():
                                if info not in readmes:
                                    rebuilt.writestr(info, source.read(info))
                        raw = out.getvalue()
                        skipped += [f"{name}/{i.filename}" for i in readmes]
            except zipfile.BadZipFile:
                pass
        kept.append((name, raw))
    return kept, skipped


def folder_to_zip(files: list[tuple[str, bytes]]) -> tuple[str, bytes]:
    """The files of a picked folder as one .zip, so the backend unpacks them with the same checks as
    a zip upload and each document keeps its path in the folder as its source_key. The picked
    folder itself is the zip's name, not a path inside it."""
    paths = [PurePosixPath(name.replace("\\", "/")) for name, _ in files]
    roots = {p.parts[0] for p in paths if len(p.parts) > 1}
    root = roots.pop() if len(roots) == 1 and all(len(p.parts) > 1 for p in paths) else None
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path, (_, raw) in zip(paths, files):
            z.writestr(str(PurePosixPath(*path.parts[1:])) if root else str(path), raw)
    return f"{root or 'folder'}.zip", out.getvalue()


def document_spans_html(text: str, spans: list[tuple[int, int]]) -> str:
    """The whole document with every stored (char_start, char_end) span highlighted. Offsets are used
    exactly as stored; spans outside the text or overlapping an earlier one are left out."""
    out, pos = [], 0
    for start, end in sorted(set(spans)):
        if not (0 <= start < end <= len(text)) or start < pos:
            continue
        out.append(html.escape(text[pos:start]))
        out.append(f'<mark class="evidence-mark">{html.escape(text[start:end])}</mark>')
        pos = end
    out.append(html.escape(text[pos:]))
    return f'<div class="evidence-text source-reader">{"".join(out)}</div>'


# ---------------------------------------------------------------------------
# Document links: a document name opens the whole document in a new browser tab
# ---------------------------------------------------------------------------
def document_href(case_id: str, artifact_id: str, spans: list[tuple[int, int]] | None = None) -> str:
    """The address of the document page: ?case=...&doc=...&hl=start-end,start-end (passages to highlight)."""
    from urllib.parse import urlencode
    params = {"case": case_id, "doc": artifact_id}
    good = [(s, e) for s, e in spans or [] if s is not None and e is not None and 0 <= s < e]
    if good:
        params["hl"] = ",".join(f"{s}-{e}" for s, e in good)
    return "?" + urlencode(params)


def parse_spans(value: str | None) -> list[tuple[int, int]]:
    """'10-20,30-45' -> [(10, 20), (30, 45)]; anything malformed is left out."""
    spans = []
    for part in (value or "").split(","):
        start, _, end = part.partition("-")
        if start.isdigit() and end.isdigit() and int(start) < int(end):
            spans.append((int(start), int(end)))
    return spans


def evidence_spans(event: dict, artifact_id: str) -> list[tuple[int, int]]:
    """The stored offsets of an event's passages in one document."""
    return [(e["char_start"], e["char_end"]) for e in event.get("evidence") or []
            if e.get("artifact_id") == artifact_id and e.get("char_start") is not None and e.get("char_end") is not None]


def document_reader_html(source: dict, spans: list[tuple[int, int]]) -> str:
    """The whole document for the document page: the given passages highlighted (offsets used exactly as
    stored; spans outside the text or overlapping an earlier one are left out) and, for PDFs, a heading
    where each page starts."""
    text = source.get("text") or ""
    pages = source.get("pages") or []
    if source.get("mime_type") == "application/pdf" and len(pages) > 1:
        ranges = [(p["page_number"], p["char_start"], p["char_end"]) for p in pages]
    else:
        ranges = [(None, 0, len(text))]
    kept, last = [], 0
    for start, end in sorted(set(spans)):
        if 0 <= start < end <= len(text) and start >= last:
            kept.append((start, end))
            last = end
    out, first = [], True
    for number, start, end in ranges:
        if number is not None:
            out.append(f'<div class="page-break" id="page-{number}">Page {number}</div>')
        pos = start
        for s, e in kept:
            s, e = max(s, start), min(e, end)
            if s >= e or s < pos:
                continue
            anchor = ' id="first-passage"' if first else ""
            first = False
            out.append(html.escape(text[pos:s]))
            out.append(f'<mark class="evidence-mark"{anchor}>{html.escape(text[s:e])}</mark>')
            pos = e
        out.append(html.escape(text[pos:end]))
    return f'<div class="evidence-text document-page">{"".join(out)}</div>'
