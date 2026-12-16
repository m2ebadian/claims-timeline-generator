# The timeline on the review screen: filters, event cards grouped by date, and evidence.
# Document text and summaries go through st.html, never st.markdown: Markdown turns $…$ into
# LaTeX and changes the text, so highlights would no longer match the source.

import html

import streamlit as st

from review import (
    CONFLICT_TIP,
    DECISION_FILTERS,
    DEFAULT_DECISION_FILTER,
    EVENT_TYPES,
    FLAG_DESCRIPTIONS,
    FLAG_INFO,
    LOW_CONFIDENCE_TIP,
    VERDICT_DESCRIPTIONS,
    VERDICT_INFO,
    LOW_CONFIDENCE,
    evidence_spans,
    evidence_view,
    evidence_where,
    filter_events,
    flag_label,
    flag_options,
    format_date,
    format_day_heading,
    group_by_date,
    highlight_html,
    flag_description,
    pct,
    plural,
    review_line,
    source_name,
    type_colors,
    type_description,
)
from picture import doc_link
from shared import api, call, current_theme


def tip(text: str) -> str:
    # a title attribute: the browser shows it when the reviewer hovers over the tag
    return f' title="{html.escape(text, quote=True)}"'


def filter_keys(case_id: str) -> dict:
    return {
        "search": f"search-{case_id}",
        "type": f"type-filter-{case_id}",
        "source": f"source-filter-{case_id}",
        "confidence": f"conf-filter-{case_id}",
        "flag": f"flag-filter-{case_id}",
        "review": f"review-filter-{case_id}",
        "decision": f"decision-filter-{case_id}",
    }


def reset_filters(case_id: str) -> None:
    keys = filter_keys(case_id)
    st.session_state[keys["search"]] = ""
    st.session_state[keys["type"]] = "All"
    st.session_state[keys["source"]] = "All"
    st.session_state[keys["confidence"]] = 0.0
    st.session_state[keys["flag"]] = "All"
    st.session_state[keys["review"]] = False
    st.session_state[keys["decision"]] = DEFAULT_DECISION_FILTER


def render_legend() -> None:
    """Issue #44: every tag's meaning in text, reachable with the keyboard (an expander), not only
    in hover tooltips."""
    with st.expander("What the tags mean"):
        rows = ["<dl class=\"legend\">", "<dt>Event types</dt>"]
        rows += [f"<dd><b>{html.escape(t.capitalize())}</b>: "
                 f"{html.escape(type_description(t).split(': ', 1)[-1])}</dd>" for t in EVENT_TYPES]
        rows.append("<dt>Tags on a card</dt>")
        rows.append(f"<dd><b>Low confidence</b>: {html.escape(LOW_CONFIDENCE_TIP.split(': ', 1)[1])}</dd>")
        rows.append(f"<dd><b>Conflict</b>: {html.escape(CONFLICT_TIP.split(': ', 1)[1])}</dd>")
        for flag, text in FLAG_DESCRIPTIONS.items():
            label = FLAG_INFO.get(flag, (flag,))[0]
            rows.append(f"<dd><b>{html.escape(label)}</b>: {html.escape(text.split(': ', 1)[-1])}</dd>")
        rows.append("<dt>Verification verdicts</dt>")
        for verdict, text in VERDICT_DESCRIPTIONS.items():
            label = VERDICT_INFO.get(verdict, (verdict,))[0]
            rows.append(f"<dd><b>{html.escape(label)}</b>: {html.escape(text.split(': ', 1)[-1])}</dd>")
        rows.append("<dt>Reviewer decisions</dt>"
                    "<dd><b>Confirmed</b>: a reviewer checked the event and it is right.</dd>"
                    "<dd><b>Edited</b>: a reviewer fixed its date, type or summary. The model's values are kept "
                    "and shown under the card.</dd>"
                    "<dd><b>Rejected</b>: a reviewer said it isn't a real event. It is hidden unless the "
                    "Decision filter shows rejected events.</dd>")
        rows.append("</dl>")
        st.html("".join(rows))


def flag_chips(event: dict, verification: dict | None = None, verified_run: bool = True) -> str:
    chips = []
    if verification:  # SG-5 verdict, with the verifier's reason on hover
        verdict = verification.get("verdict")
        label, tone = VERDICT_INFO.get(verdict, (verdict, "info"))
        meaning = VERDICT_DESCRIPTIONS.get(verdict, str(label))
        reason = verification.get("reason")
        text = meaning + (f" The verifier said: {reason}" if reason else "")
        chips.append(f'<span class="chip {"warn" if tone == "warn" else ""}"{tip(text)}>{html.escape(label)}</span>')
    confidence = event.get("confidence") or 0.0
    if confidence < LOW_CONFIDENCE:
        chips.append(f'<span class="chip warn"{tip(LOW_CONFIDENCE_TIP)}>Low confidence {pct(confidence)}</span>')
    if event.get("conflicts"):
        chips.append(f'<span class="chip warn"{tip(CONFLICT_TIP)}>Conflict</span>')
    for flag in event.get("flags", []):
        if flag == "unverified":
            continue  # nearly every event has it; the note above the timeline says what was checked,
            # and a checked event shows its verdict instead
        label, tone = FLAG_INFO.get(flag, (flag.replace("_", " ").capitalize(), "info"))
        chips.append(f'<span class="chip {"warn" if tone == "warn" else ""}"{tip(flag_description(flag))}>'
                     f'{html.escape(label)}</span>')
    return "".join(chips)


def date_note(event: dict) -> str:
    basis = event.get("date_basis") or "unknown"
    phrase = f' (“{html.escape(event["date_text"])}”)' if event.get("date_text") else ""
    if basis == "explicit":
        return f"Date stated in the document{phrase}"
    return f"Date {basis.replace('_', ' ')}{phrase}"


def render_evidence(event: dict, sources_by_id: dict, position: int) -> None:
    evidence = event.get("evidence") or []
    cited = sources_by_id.get(evidence[0]["artifact_id"]) if evidence else None
    if len(evidence) == 1:
        location = evidence_where(evidence_view(evidence[0], cited))
        label = f"Evidence · {source_name(cited, evidence[0]['artifact_id'])}" + (f" · {location}" if location else "")
    else:
        label = f"Evidence · {len(evidence)} passages" if evidence else "Evidence · stored excerpt"

    with st.expander(label):
        if not evidence:
            excerpt = (event.get("source_excerpt") or "").strip()
            if excerpt:
                st.caption("This event has no evidence offsets; showing its stored excerpt.")
                st.html(f'<div class="evidence-quote">{html.escape(excerpt)}</div>')
            else:
                st.caption("No excerpt was stored for this event.")
            return

        for i, item in enumerate(evidence):
            artifact = sources_by_id.get(item["artifact_id"])
            # position keeps the key unique even if two events share an event_id
            whole_key = f"whole-{position}-{event.get('event_id')}-{i}"
            view = evidence_view(item, artifact, whole_document=st.session_state.get(whole_key, False))
            location = evidence_where(view)
            st.html(
                f'<div class="evidence-source"><b>{html.escape(source_name(artifact, item["artifact_id"]))}</b>'
                f'<span>{(" · " + location) if location else ""}</span></div>'
            )
            if view["note"]:
                st.caption(view["note"])
            if view["kind"] == "highlight":
                st.html(highlight_html(view))
                st.toggle("Show the whole document", key=whole_key)
            elif view["kind"] == "excerpt":
                st.html(f'<div class="evidence-quote">{html.escape(view["excerpt"])}</div>')
            if view["kind"] == "highlight" and view["note"] and view["excerpt"]:
                st.html(f'<div class="evidence-quote">Stored excerpt: {html.escape(view["excerpt"])}</div>')


def event_card_html(event: dict, sources_by_id: dict, verification: dict | None = None, verified_run: bool = True,
                    case_id: str | None = None,
                    summary_class: str = "event-summary") -> str:
    event_type = event.get("event_type") or "other"
    colors = type_colors(current_theme())
    color = colors.get(event_type, colors["other"])
    source = sources_by_id.get(event.get("source"))
    artifact_date = (f" · Document dated <b>{format_date(event['artifact_date'])}</b>"
                     if event.get("artifact_date") else "")
    conflicts = "".join(
        f'<div class="conflict">Conflicting {html.escape(c["attribute"])}: '
        f'{html.escape(", ".join(c["values"]))}</div>'
        for c in event.get("conflicts", [])
    )
    review = event.get("review") or {}
    decision = review.get("decision")
    decided = (f'<span class="chip decision decision-{html.escape(decision)}">{html.escape(review_line(review))}</span>'
               if decision else "")
    original = event.get("original") or {}
    model_said = ""
    if original:
        said = "; ".join(f"{k.replace('_', ' ')}: {v if v is not None else '(none)'}" for k, v in original.items())
        model_said = f'<div class="model-said">The model said: {html.escape(said)}</div>'
    note = f'<div class="model-said">Reviewer note: {html.escape(review["note"])}</div>' if review.get("note") else ""
    summary = html.escape(event.get("summary", ""))
    if decision == "rejected":  # struck through; <s> also tells a screen reader
        summary = f'<s class="rejected-text">{summary}</s>'
    return (
        f'<div class="event-head"><span class="pill" style="--c:{color}"{tip(type_description(event_type))}>'
        f'{html.escape(event_type)}</span>'
        f"{flag_chips(event, verification, verified_run)}{decided}</div>"
        f'<div class="{summary_class}">{summary}</div>'
        f'<div class="event-meta">Source: {doc_link(case_id, event.get("source", ""), source_name(source, event.get("source", "—")), evidence_spans(event, event.get("source", "")))}'
        f' · Confidence {pct(event.get("confidence") or 0.0)} · {date_note(event)}{artifact_date}</div>'
        f"{conflicts}{model_said}{note}"
    )


def render_review_controls(case_id: str, event: dict, position: int) -> None:
    """Issue #49: confirm, edit or reject the event. Saved in the backend with the reviewer's name and
    the time; the model's event is kept unchanged."""
    event_id = event.get("event_id")
    review = event.get("review") or {}
    reviewer = (st.session_state.get("reviewer-name") or "").strip()
    label = "Review" if not review else f"Review · {review.get('decision', '').capitalize()}"
    with st.popover(label, icon=":material/rate_review:"):
        if not reviewer:
            st.caption("Type your name in **Reviewer** above the timeline first; each decision is saved "
                       "with it.")
        note = st.text_input("Note (optional)", key=f"rv-note-{position}-{event_id}", max_chars=1000)
        confirm_col, reject_col = st.columns(2)
        if confirm_col.button("Confirm", key=f"rv-ok-{position}-{event_id}", icon=":material/check:",
                              disabled=not reviewer, width="stretch"):
            call("save the decision", api().save_review, case_id, event_id, "confirmed", reviewer, note=note)
            st.rerun()
        if reject_col.button("Reject", key=f"rv-no-{position}-{event_id}", icon=":material/block:",
                             disabled=not reviewer, width="stretch"):
            call("save the decision", api().save_review, case_id, event_id, "rejected", reviewer, note=note)
            st.rerun()
        with st.form(f"rv-edit-{position}-{event_id}", border=False):
            st.caption("Or fix it (the model's values are kept):")
            date_text = st.text_input("Date (YYYY-MM-DD)", value=(event.get("event_date") or "")[:10])
            event_type = st.selectbox("Type", EVENT_TYPES,
                                      index=EVENT_TYPES.index(event.get("event_type") or "other"))
            summary = st.text_area("Summary", value=event.get("summary", ""), max_chars=1000)
            if st.form_submit_button("Save edit", disabled=not reviewer):
                base = event.get("original") or {}
                before = {k: base.get(k, event.get(k)) for k in ("event_date", "event_type", "summary")}
                edits = {}
                if date_text.strip() and date_text.strip() != (before["event_date"] or "")[:10]:
                    edits["event_date"] = date_text.strip()
                if event_type != before["event_type"]:
                    edits["event_type"] = event_type
                if summary.strip() and summary.strip() != before["summary"]:
                    edits["summary"] = summary.strip()
                if not edits:
                    st.warning("Nothing changed. Change the date, type or summary, or use Confirm.")
                else:
                    call("save the edit", api().save_review, case_id, event_id, "edited", reviewer, edits, note)
                    st.rerun()
        if review:
            st.caption(review_line(review))
            if st.button("Undo the decision", key=f"rv-undo-{position}-{event_id}", icon=":material/undo:"):
                call("undo the decision", api().undo_review, case_id, event_id)
                st.rerun()


def render_event(event: dict, sources_by_id: dict, position: int, verification: dict | None = None,
                 verified_run: bool = True, case_id: str | None = None) -> None:
    with st.container(border=True):
        st.html(event_card_html(event, sources_by_id, verification, verified_run, case_id=case_id))
        render_evidence(event, sources_by_id, position)
        if case_id and event.get("event_id"):
            render_review_controls(case_id, event, position)


def render_timeline(view: dict, events: list[dict], sources_by_id: dict, hidden: int) -> None:
    case_id = view["id"]
    keys = filter_keys(case_id)
    names = {s["artifact_id"]: s["name"] for s in view["sources"]}

    search_col, type_col, source_col, flag_col, conf_col = st.columns([2.0, 1.0, 1.4, 1.2, 1.2],
                                                                      vertical_alignment="bottom")
    with search_col:
        query = st.text_input("Search", placeholder="Search summaries and source files", key=keys["search"],
                              type="search", live=True,
                              help="Shows events whose summary or source file name contains every word you type. "
                                   "Capital letters don't matter.")
    with type_col:
        present = {e.get("event_type") for e in events}
        event_type = st.selectbox("Event type", ["All"] + [t for t in EVENT_TYPES if t in present],
                                  format_func=lambda t: t.capitalize(), key=keys["type"],
                                  help="Shows one kind of event only: loss, contact, inspection, estimate, repair, "
                                       "payment, decision or other. Only types in this timeline are listed.")
    with source_col:
        used = sorted({e["source"] for e in events}, key=lambda s: names.get(s, s))
        source = st.selectbox("Source", ["All"] + used, format_func=lambda s: names.get(s, s), key=keys["source"],
                              help="Shows events whose main source is this document. A merged event can quote "
                                   "other documents too; open its evidence to see them.")
    with flag_col:
        options = flag_options(events)
        if st.session_state.get(keys["flag"]) not in options:
            st.session_state[keys["flag"]] = "All"  # a flag from another run that isn't in this one
        flag = st.selectbox("Flag", options, format_func=flag_label, key=keys["flag"],
                            help="Shows events with this tag, such as a contradiction, a gap or no date. "
                                 "\"What the tags mean\" explains each one. \"No flags\" shows events with no tag.")
    with conf_col:
        # no explicit value: Reset sets it through session state, and Streamlit warns if both are given
        min_confidence = st.slider("Minimum confidence", 0.0, 1.0, step=0.05, key=keys["confidence"],
                                   help="Hides events whose confidence is below this value. Confidence is a score "
                                        "from 0 to 1 that our code gives each event, from whether its quote was "
                                        "found in the document and how clearly the date was written. Set it to 0 "
                                        "to show every event.")

    name_col, decision_col, legend_col = st.columns([2, 1.6, 2.4], vertical_alignment="bottom")
    with name_col:
        st.text_input("Reviewer", key="reviewer-name", placeholder="Your name, saved with each decision",
                      max_chars=120,
                      help="Type your name before you confirm, edit or reject an event. It is saved with each "
                           "decision, so others can see who made it.")
    with decision_col:
        if st.session_state.get(keys["decision"]) not in DECISION_FILTERS:
            st.session_state[keys["decision"]] = DEFAULT_DECISION_FILTER
        decision = st.selectbox("Decision", DECISION_FILTERS, key=keys["decision"],
                                help="Reviewer decisions. Rejected events are hidden unless you pick Rejected or All.")
    with legend_col:
        render_legend()

    count_col, review_col, reset_col = st.columns([3.6, 1.6, 1], vertical_alignment="center")
    with review_col:
        review_only = st.toggle("Needs review only", key=keys["review"],
                                help="Events nobody has decided yet with a conflict, a gap, a quote not found, low "
                                     "confidence, a verifier doubt, no date, or a date worked out instead of written "
                                     "in the document.")
    verification = view.get("verification", {})
    visible = filter_events(events, names, query, event_type, source, min_confidence, flag,
                            review_only=review_only, verification=verification, decision=decision)
    filtered = len(visible) != len(events)

    with count_col:
        extra = f" · {hidden} hidden because their source is unchecked" if hidden else ""
        st.html(f'<div class="result-count">Showing <b>{len(visible)}</b> of {plural(len(events), "event")}{extra}</div>')
    with reset_col:
        st.button("Reset filters", key=f"reset-{case_id}", width="stretch", disabled=not filtered,
                  on_click=reset_filters, args=(case_id,),
                  help="Clears the search and sets every filter back to its start value, so all events show "
                       "again (except rejected ones).")

    if not visible:
        if events:
            st.info("No events match these filters. Clear the search or click **Reset filters**.")
        else:
            st.info("The last run found no events in the included sources.")
        return

    verified_run = view.get("verified_run", True)
    if not verified_run:
        st.caption("This run wasn't verified, so no event was checked a second time (the Unverified tag is "
                   "hidden). Tick “Also verify doubtful events” in the Generate tab to check the doubtful ones.")
    else:
        checked = (view.get("report") or {}).get("verification") or {}
        st.caption(f"Verification checked {plural(checked.get('events_checked', len(verification)), 'doubtful event')}; "
                   "each shows its verdict. The other events weren't doubtful, so they weren't checked "
                   "(the Unverified tag is hidden).")
    position = 0
    for day, day_events in group_by_date(visible):
        count = plural(len(day_events), "event")
        st.html(f'<div class="day"><span class="day-name">{html.escape(format_day_heading(day))}</span>'
                f'<span class="day-count">{count}</span></div>')
        for event in day_events:
            render_event(event, sources_by_id, position, verification.get(event.get("event_id")), verified_run,
                         case_id=case_id if view.get("reviewable") else None)
            position += 1
