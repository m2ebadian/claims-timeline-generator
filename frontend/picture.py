# "Timeline as a picture": a horizontal timeline of a case's events, in a dropdown under the
# question box. One line runs left to right through the dates, with a card for each event under its
# date. Hover a type for its meaning. Click a card to open it: it shows everything about the event
# (dates, how the date was found, amounts, flags, conflicts, every source passage, issues). Events
# with an issue are red. Undated events sit at the right end.
#
# Plain HTML through st.html: <details> opens and closes a card without any script, and the box grows
# with its content instead of sitting in a fixed-height frame.

import html

from review import (
    FLAG_INFO,
    document_href,
    evidence_spans,
    flag_description,
    format_date,
    sort_events,
    thread_items,
    type_colors,
    type_description,
)
from shared import current_theme

EXCERPT_CHARS = 600


def esc(text) -> str:
    return html.escape(str(text), quote=True)


def doc_link(case_id: str | None, artifact_id: str, label: str, spans: list) -> str:
    """The document name as a link that opens the whole document in a new browser tab."""
    if not case_id:
        return f"<b>{esc(label)}</b>"
    return (f'<a class="doc-link" href="{esc(document_href(case_id, artifact_id, spans))}" target="_blank" '
            f'title="Open the whole document in a new tab"><b>{esc(label)}</b></a>')


def card_details(event: dict, item: dict, names: dict, case_id: str | None = None) -> str:
    """Everything about one event, shown when its card is open."""
    rows = []

    def row(label: str, value: str) -> None:
        rows.append(f'<div class="pic-row"><span class="pic-key">{esc(label)}</span>{value}</div>')

    when = format_date(event.get("event_date")) if event.get("event_date") else "No date given"
    basis = (event.get("date_basis") or "unknown").replace("_", " ")
    wording = f' · "{esc(event["date_text"])}"' if event.get("date_text") else ""
    row("Event date", f"{esc(when)} · {esc(basis)}{wording}")
    if event.get("artifact_date"):
        row("Document date", esc(format_date(event["artifact_date"])))
    row("How we know", esc(item["explanation"]))
    if event.get("amounts"):
        row("Amounts", esc(", ".join(event["amounts"])))
    if event.get("flags"):
        chips = "".join(
            f'<span class="chip{" warn" if FLAG_INFO.get(f, ("", "info"))[1] == "warn" else ""}"'
            f' title="{esc(flag_description(f))}">'
            f'{esc(FLAG_INFO.get(f, (f.replace("_", " ").capitalize(),))[0])}</span>'
            for f in event["flags"])
        row("Flags", f'<span class="pic-chips">{chips}</span>')
    for conflict in event.get("conflicts") or []:
        row("Conflict", esc(f"{conflict['attribute']}: {', '.join(conflict['values'])}"))
    if item["issues"]:
        issues = "".join(f"<li>{esc(i)}</li>" for i in item["issues"])
        row("Issues", f'<ul class="pic-issues">{issues}</ul>')
    passages = event.get("evidence") or []
    if passages:
        quotes = []
        for p in passages:
            excerpt = (p.get("excerpt") or "").strip()
            if len(excerpt) > EXCERPT_CHARS:
                excerpt = excerpt[:EXCERPT_CHARS - 3] + "..."
            page = f" · page {p['page']}" if p.get("page") else ""
            name = names.get(p["artifact_id"], p["artifact_id"])
            link = doc_link(case_id, p["artifact_id"], name, evidence_spans(event, p["artifact_id"]))
            quotes.append(f'<div class="pic-quote">{link}'
                          f"{esc(page)}<div>{esc(excerpt) or '(no excerpt stored)'}</div></div>")
        row(f"Evidence ({len(passages)})", "".join(quotes))
    elif event.get("source_excerpt"):
        row("Evidence", f'<div class="pic-quote"><div>{esc(event["source_excerpt"])}</div></div>')
    row("Event id", f'<code>{esc(event.get("event_id", ""))}</code>')
    return "".join(rows)


def timeline_days(events: list[dict], names: dict, verification: dict, case_id: str | None = None) -> list[dict]:
    """The events grouped by date, oldest first, undated last, each with its card's content."""
    colors = type_colors(current_theme())
    days: list[dict] = []
    for event in sort_events(events):
        item = thread_items([event], names, verification)[0]
        key = item["iso"] or "undated"
        if not days or days[-1]["key"] != key:
            days.append({"key": key, "label": item["date"], "undated": item["iso"] is None, "events": []})
        days[-1]["events"].append({
            "type": item["type"],
            "color": colors.get(item["type"], colors["other"]),
            "typeTip": type_description(item["type"]),
            "summary": item["summary"],
            "issues": item["issues"],
            "problem": item["problem"],
            "details": card_details(event, item, names, case_id),
        })
    for day in days:
        count = len(day["events"])
        day["problem"] = any(e["problem"] for e in day["events"])
        day["sub"] = f"{count} event{'s' if count != 1 else ''}" + (" · no date given" if day["undated"] else "")
        del day["key"]
    return days


def picture_html(days: list[dict]) -> str:
    if not days:
        return '<div class="pic-empty">This run found no events.</div>'
    problems = sum(e["problem"] for d in days for e in d["events"])
    note = f' <b class="pic-red">{problems} red</b> = an issue to check.' if problems else ""
    columns = []
    for day in days:
        cards = "".join(
            f'<details class="pic-card{" problem" if e["problem"] else ""}"><summary>'
            + ('<span class="pic-warn">! issue</span>' if e["problem"] else "")
            + f'<span class="pill" style="--c:{e["color"]}" title="{esc(e["typeTip"])}">{esc(e["type"])}</span>'
            f'<div class="pic-summary">{esc(e["summary"])}</div></summary>'
            f'<div class="pic-more">{e["details"]}</div></details>'
            for e in day["events"])
        classes = "pic-day" + (" problem" if day["problem"] else "") + (" undated" if day["undated"] else "")
        columns.append(f'<div class="{classes}"><div class="pic-label">{esc(day["label"])}'
                       f'<small>{esc(day["sub"])}</small></div><div class="pic-dot"></div>{cards}</div>')
    return (f'<p class="pic-hint">Scroll sideways through the dates. Click a card to see everything about the '
            f"event; click it again to close it. Hover a type to see what it means.{note}</p>"
            f'<div class="pic-scroller"><div class="pic-track">{"".join(columns)}</div></div>')


def render_picture(events: list[dict], names: dict, verification: dict, case_id: str | None = None) -> None:
    """The "Picture" tab: the timeline drawn left to right."""
    import streamlit as st

    days = timeline_days(events, names, verification, case_id)
    st.html(picture_html(days))
