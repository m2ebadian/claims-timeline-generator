import unittest
from unittest import mock

from frontend.review import (
    context_bounds,
    evidence_view,
    evidence_where,
    failure_reasons,
    filter_events,
    format_day_heading,
    group_by_date,
    highlight_html,
    run_status,
)

TEXT = "Line one.\nThe vehicle was inspected on September 10, 2026 at 2:15 PM.\nLine three."
START = TEXT.index("The vehicle")
END = TEXT.index(".\nLine three") + 1


def pdf(text=TEXT, pages=None):
    return {"artifact_id": "art-1", "mime_type": "application/pdf", "text": text,
            "pages": pages or [{"page_number": 1, "char_start": 0, "char_end": len(text)}]}


def event(summary, source="art-1", event_type="inspection", confidence=0.8, event_date="2026-09-10"):
    return {"summary": summary, "source": source, "event_type": event_type,
            "confidence": confidence, "event_date": event_date}


class EvidenceTests(unittest.TestCase):
    def test_highlight_uses_the_stored_offsets_exactly(self):
        item = {"artifact_id": "art-1", "excerpt": TEXT[START:END], "page": 1, "char_start": START, "char_end": END}
        view = evidence_view(item, pdf())

        self.assertEqual(view["kind"], "highlight")
        self.assertEqual(view["match"], TEXT[START:END])
        self.assertEqual(view["before"] + view["match"] + view["after"], TEXT)
        self.assertIsNone(view["note"])
        self.assertEqual(view["page"], 1)

    def test_highlight_html_escapes_document_text(self):
        text = "a <b>bold</b> claim & more"
        item = {"artifact_id": "art-1", "excerpt": "<b>bold</b>", "char_start": 2, "char_end": 13}
        rendered = highlight_html(evidence_view(item, pdf(text)))

        self.assertIn('<mark class="evidence-mark">&lt;b&gt;bold&lt;/b&gt;</mark>', rendered)
        self.assertIn("&amp; more", rendered)
        self.assertNotIn("<b>", rendered)

    def test_page_comes_from_the_offset_when_not_stored(self):
        text = "page one text\npage two text"
        pages = [{"page_number": 1, "char_start": 0, "char_end": 13},
                 {"page_number": 2, "char_start": 14, "char_end": len(text)}]
        item = {"artifact_id": "art-1", "excerpt": "page two", "char_start": 14, "char_end": 22}

        self.assertEqual(evidence_view(item, pdf(text, pages))["page"], 2)

    def test_non_pdf_sources_get_no_page_number(self):
        artifact = pdf() | {"mime_type": "text/csv"}
        item = {"artifact_id": "art-1", "excerpt": "x", "page": 1, "char_start": START, "char_end": END}

        self.assertIsNone(evidence_view(item, artifact)["page"])

    def test_missing_offsets_fall_back_to_the_excerpt(self):
        view = evidence_view({"artifact_id": "art-1", "excerpt": "inspected"}, pdf())

        self.assertEqual(view["kind"], "excerpt")
        self.assertIn("No character offsets", view["note"])

    def test_offsets_outside_the_text_are_not_used(self):
        item = {"artifact_id": "art-1", "excerpt": "inspected", "char_start": 5, "char_end": 10_000}
        view = evidence_view(item, pdf())

        self.assertEqual(view["kind"], "excerpt")
        self.assertIn("outside the source text", view["note"])

    def test_missing_source_keeps_the_excerpt(self):
        item = {"artifact_id": "art-gone", "excerpt": "inspected", "char_start": 0, "char_end": 5}
        view = evidence_view(item, None)

        self.assertEqual(view["kind"], "excerpt")
        self.assertIn("isn't in this case", view["note"])

    def test_nothing_stored_says_so(self):
        view = evidence_view({"artifact_id": "art-1", "excerpt": ""}, pdf())

        self.assertEqual(view["kind"], "missing")
        self.assertIn("No character offsets", view["note"])

    def test_excerpt_that_differs_from_the_offsets_is_flagged(self):
        item = {"artifact_id": "art-1", "excerpt": "something else", "char_start": START, "char_end": END}
        view = evidence_view(item, pdf())

        self.assertEqual(view["kind"], "highlight")
        self.assertIn("differs", view["note"])

    def test_whitespace_differences_are_not_flagged(self):
        item = {"artifact_id": "art-1", "excerpt": "  " + TEXT[START:END].replace(" ", "  "),
                "char_start": START, "char_end": END}

        self.assertIsNone(evidence_view(item, pdf())["note"])

    def test_evidence_location_is_a_page_not_offsets(self):
        item = {"artifact_id": "art-1", "excerpt": TEXT[START:END], "page": 2,
                "char_start": START, "char_end": END}

        self.assertEqual(evidence_where(evidence_view(item, pdf())), "page 2")
        # TXT/CSV/DOCX have no real page numbers, and offsets never belong in the card
        self.assertEqual(evidence_where(evidence_view(item, pdf() | {"mime_type": "text/csv"})), "")
        self.assertNotIn("chars", evidence_where(evidence_view(item, pdf())))

    def test_context_stops_at_whole_lines(self):
        text = "x" * 50 + "\nbefore line\nTARGET\nafter line\n" + "y" * 50
        start = text.index("TARGET")
        left, right = context_bounds(text, start, start + 6, margin=15)

        self.assertEqual(text[left:right], "before line\nTARGET\nafter line")

    def test_whole_document_shows_everything(self):
        text = "a" * 2000 + "TARGET" + "b" * 2000
        item = {"artifact_id": "art-1", "excerpt": "TARGET", "char_start": 2000, "char_end": 2006}

        short = evidence_view(item, pdf(text))
        whole = evidence_view(item, pdf(text), whole_document=True)
        self.assertTrue(short["cut_before"] and short["cut_after"])
        self.assertEqual(whole["before"] + whole["match"] + whole["after"], text)


class FilterTests(unittest.TestCase):
    EVENTS = [
        event("Vehicle inspected at the body shop", "art-1", "inspection", 0.8),
        event("Rear-end collision on Main St", "art-2", "loss", 0.75, "2026-09-08"),
        event("Payment issued", "art-3", "payment", 0.4, None),
    ]
    NAMES = {"art-1": "05_Initial_Repair_Estimate.pdf", "art-2": "02_Police_Report_Narrative.txt",
             "art-3": "08_Final_Payment_Letter.pdf"}

    def summaries(self, **filters):
        return [e["summary"] for e in filter_events(self.EVENTS, self.NAMES, **filters)]

    def test_search_matches_summary_or_file_name_ignoring_case(self):
        self.assertEqual(self.summaries(query="COLLISION"), ["Rear-end collision on Main St"])
        self.assertEqual(self.summaries(query="police"), ["Rear-end collision on Main St"])
        self.assertEqual(self.summaries(query="payment letter"), ["Payment issued"])
        self.assertEqual(self.summaries(query="collision payment"), [])

    def test_filters_combine(self):
        self.assertEqual(self.summaries(event_type="loss"), ["Rear-end collision on Main St"])
        self.assertEqual(self.summaries(source="art-3"), ["Payment issued"])
        self.assertEqual(len(self.summaries(min_confidence=0.75)), 2)
        self.assertEqual(self.summaries(query="vehicle", min_confidence=0.9), [])

    def test_no_filters_keeps_everything(self):
        self.assertEqual(len(self.summaries()), 3)

    def test_groups_by_date_with_undated_last(self):
        groups = group_by_date(self.EVENTS)

        self.assertEqual([day for day, _ in groups], ["2026-09-08", "2026-09-10", None])
        self.assertEqual(format_day_heading("2026-09-10"), "Thursday, September 10, 2026")
        self.assertEqual(format_day_heading(None), "Undated")

    def test_same_day_events_keep_the_run_order(self):
        same_day = [event("first"), event("second"), event("third")]
        self.assertEqual([e["summary"] for e in group_by_date(same_day)[0][1]], ["first", "second", "third"])


class StatusTests(unittest.TestCase):
    def report(self, **fields):
        base = {"status": "complete", "documents_loaded": 8, "documents_extracted": 8, "documents_cached": 0,
                "partial_reasons": [], "files_not_processed": []}
        return {"timeline": {}, "run_report": base | fields}

    def test_statuses_come_from_the_run_report(self):
        self.assertEqual(run_status(None)["label"], "Not generated")
        self.assertEqual(run_status({"timeline": {}, "run_report": None})["label"], "No run report")
        self.assertEqual(run_status(self.report())["label"], "Complete")
        partial = self.report(status="partial", documents_extracted=7, partial_reasons=["1 file skipped"])
        self.assertEqual(run_status(partial)["label"], "Partial")
        self.assertEqual(run_status(partial)["detail"], "1 file skipped")

    def test_cached_documents_count_as_processed(self):
        cached = self.report(status="partial", documents_extracted=0, documents_cached=8)
        self.assertEqual(run_status(cached)["label"], "Partial")

    def test_nothing_extracted_is_a_failed_run(self):
        failed = self.report(status="partial", documents_extracted=0, files_not_processed=[
            {"filename": "a.txt", "stage": "extraction", "status": "failed", "reason": "HTTP 401"},
            {"filename": "b.txt", "stage": "extraction", "status": "failed", "reason": "HTTP 401"},
            {"filename": "c.jpg", "stage": "extraction", "status": "skipped", "reason": "needs OCR"},
        ])

        self.assertEqual(run_status(failed)["label"], "Failed")
        self.assertEqual(failure_reasons(failed["run_report"]), ["HTTP 401 (a.txt, b.txt)"])


if __name__ == "__main__":
    unittest.main()


class FlagFilterAndBadgeTests(unittest.TestCase):
    # SG-8: flag filter, OCR / handwriting note on sources, SG-5 verdicts on events
    EVENTS = [
        {**event("merged"), "flags": ["unverified", "merged_duplicate"]},
        {**event("undated"), "flags": ["undated", "unverified"]},
        {**event("clean"), "flags": []},
    ]

    def test_flag_options_follow_the_events(self):
        from frontend.review import NO_FLAGS, flag_label, flag_options
        options = flag_options(self.EVENTS)
        self.assertEqual(options, ["All", "undated", "unverified", "merged_duplicate", NO_FLAGS])
        self.assertEqual(flag_label("merged_duplicate"), "Merged duplicate")
        self.assertEqual(flag_options([{**event("x"), "flags": ["gap"]}]), ["All", "gap"])

    def test_filter_by_flag(self):
        from frontend.review import NO_FLAGS
        summaries = lambda flag: [e["summary"] for e in filter_events(self.EVENTS, {}, flag=flag)]  # noqa: E731
        self.assertEqual(summaries("unverified"), ["merged", "undated"])
        self.assertEqual(summaries("merged_duplicate"), ["merged"])
        self.assertEqual(summaries(NO_FLAGS), ["clean"])
        self.assertEqual(len(summaries("All")), 3)

    def test_ocr_note(self):
        from frontend.review import ocr_note
        self.assertIsNone(ocr_note({"ocr": None}))
        self.assertEqual(ocr_note({"ocr": "azure", "handwritten": 0.0}), "Text read by OCR (may contain misreads)")
        self.assertIn("about 80% handwritten", ocr_note({"ocr": "azure", "handwritten": 0.8}))

    def test_verification_by_event_keeps_checked_entries(self):
        from frontend.review import verification_by_event
        report = {"verification": {"entries": [
            {"event_id": "evt-1", "status": "checked", "verdict": "supported", "reason": "r"},
            {"event_id": "evt-2", "status": "failed", "error": "402"},
        ]}}
        self.assertEqual(list(verification_by_event(report)), ["evt-1"])
        self.assertEqual(verification_by_event({}), {})
        self.assertEqual(verification_by_event(None), {})


class TagMeaningTests(unittest.TestCase):
    def test_every_flag_and_type_has_a_meaning(self):
        from frontend.review import FLAG_DESCRIPTIONS, FLAG_INFO, flag_description, type_description
        from timeline_pipeline.schema import EventType, Flag
        self.assertEqual(set(FLAG_DESCRIPTIONS), {f.value for f in Flag})
        self.assertEqual(set(FLAG_INFO), set(FLAG_DESCRIPTIONS))
        for flag in Flag:
            self.assertTrue(flag_description(flag.value).startswith(FLAG_INFO[flag.value][0] + ":"))
        for event_type in EventType:
            text = type_description(event_type.value)
            self.assertIn("Example:", text)
        self.assertEqual(type_description("made_up"), "Made_up")
        self.assertEqual(flag_description("new_flag"), "New flag")


def thread_event(event_id, day, confidence=0.8, flags=(), conflicts=(), evidence=("art-1",), event_type="payment",
                 basis="explicit"):
    return {"event_id": event_id, "event_date": day, "event_type": event_type, "summary": f"Event {event_id}",
            "source": evidence[0], "confidence": confidence, "flags": list(flags), "conflicts": list(conflicts),
            "date_basis": basis, "date_text": "two days ago" if basis == "relative" else None,
            "evidence": [{"artifact_id": a} for a in evidence]}


class ThreadTests(unittest.TestCase):
    def test_order_explanation_and_issues(self):
        from frontend.review import thread_items
        events = [
            thread_event("b", "2026-06-20", evidence=("art-1", "art-2"), flags=("merged_duplicate", "unverified")),
            thread_event("a", "2026-06-18", confidence=0.3, basis="relative"),
            thread_event("c", None, flags=("undated",), basis="unknown"),
            thread_event("d", "2026-06-21", flags=("contradiction",),
                         conflicts=({"attribute": "amounts", "values": ["$100", "$120"]},)),
        ]
        items = thread_items(events, {"art-1": "letter.pdf", "art-2": "log.csv"})
        self.assertEqual([i["summary"] for i in items], ["Event a", "Event b", "Event d", "Event c"])
        a, b, d, c = items
        self.assertTrue(a["problem"])
        self.assertIn("Low confidence (30%)", a["issues"])
        self.assertIn("worked out from other dates (\"two days ago\")", a["explanation"])
        self.assertFalse(b["problem"])  # merged and unverified aren't problems
        self.assertIn("Told by 2 documents, shown here from letter.pdf.", b["explanation"])
        self.assertEqual(c["date"], "Undated")
        self.assertFalse(c["problem"])
        self.assertTrue(d["problem"])
        self.assertIn("Documents disagree (amounts: $100, $120)", d["issues"])

    def test_verifier_verdict_counts_as_an_issue(self):
        from frontend.review import thread_items
        items = thread_items([thread_event("x", "2026-06-20")], {}, {"x": {"verdict": "unsupported"}})
        self.assertEqual(items[0]["issues"], ["Not confirmed by retrieval"])


def load_picture():
    # picture.py imports its neighbours by bare name, as Streamlit runs it; frontend/ goes at the END of
    # sys.path so the `frontend` package still wins for other tests
    import sys
    from pathlib import Path
    folder = str(Path(__file__).resolve().parents[1] / "frontend")
    if folder not in sys.path:
        sys.path.append(folder)
    import picture
    return picture


class PictureTests(unittest.TestCase):
    def test_days_in_order_with_undated_last(self):
        picture = load_picture()
        events = [
            thread_event("b", "2026-06-20", flags=("contradiction",),
                         conflicts=({"attribute": "amounts", "values": ["$1", "$2"]},)),
            thread_event("a", "2026-06-18"),
            thread_event("a2", "2026-06-18", event_type="contact"),
            thread_event("c", None, flags=("undated",), basis="unknown"),
        ]
        days = picture.timeline_days(events, {"art-1": "letter.pdf"}, {})
        self.assertEqual([d["label"] for d in days], ["Jun 18, 2026", "Jun 20, 2026", "Undated"])
        self.assertEqual([len(d["events"]) for d in days], [2, 1, 1])
        self.assertEqual([d["problem"] for d in days], [False, True, False])
        self.assertTrue(days[2]["undated"])
        self.assertEqual(days[0]["sub"], "2 events")
        self.assertIn("Example:", days[0]["events"][0]["typeTip"])
        self.assertIn("Documents disagree (amounts: $1, $2)", days[1]["events"][0]["issues"])

    def test_card_shows_everything_and_escapes_text(self):
        picture = load_picture()
        event = thread_event("x", "2026-06-18", flags=("merged_duplicate",),
                             conflicts=({"attribute": "amounts", "values": ["$1", "$2"]},), evidence=("art-1", "art-2"))
        event.update(summary="Paid <b>twice</b>", amounts=["$1"], artifact_date="2026-06-19", date_text="June 18")
        event["evidence"] = [{"artifact_id": "art-1", "excerpt": "Paid $1 on June 18.", "page": 2},
                             {"artifact_id": "art-2", "excerpt": "<script>alert(1)</script>"}]
        page = picture.picture_html(picture.timeline_days([event], {"art-1": "letter.pdf", "art-2": "log.csv"}, {}))
        self.assertNotIn("<script>", page)
        self.assertNotIn("<b>twice</b>", page)
        self.assertIn("&lt;b&gt;twice&lt;/b&gt;", page)
        for text in ("Event date", "Document date", "How we know", "Amounts", "Flags", "Merged duplicate",
                     "Conflict", "Evidence (2)", "letter.pdf", "page 2", "Paid $1 on June 18.", "log.csv",
                     "Issues", "<details", "pic-card problem"):
            self.assertIn(text, page)

    def test_no_events(self):
        picture = load_picture()
        page = picture.picture_html([])
        self.assertIn("This run found no events.", page)
        self.assertNotIn('id="track"', page)


def load_bare(name):
    # frontend modules import each other by bare name, as Streamlit runs them; frontend/ goes
    # at the END of sys.path so the `frontend` package still wins for other tests
    import sys
    from pathlib import Path
    folder = str(Path(__file__).resolve().parents[1] / "frontend")
    if folder not in sys.path:
        sys.path.append(folder)
    return __import__(name)


class EvidenceLocationTests(unittest.TestCase):
    def test_rendered_evidence_shows_the_page_and_hides_offsets(self):
        timeline_view = load_bare("timeline_view")
        item = {"artifact_id": "art-1", "excerpt": "Paid.", "page": 2,
                "char_start": 120, "char_end": 180}

        with mock.patch.object(timeline_view, "st") as st:
            st.session_state.get.return_value = False
            timeline_view.render_evidence({"evidence": [item], "event_id": "e1"}, {"art-1": pdf()}, 0)

        shown = "".join(str(args[0]) for args, _ in st.html.call_args_list)
        self.assertIn("page 2", shown)
        self.assertNotIn("chars", shown)
        self.assertNotIn("120", shown)


class SharedReadTests(unittest.TestCase):
    def test_failed_page_load_read_shows_an_error_without_rerunning(self):
        from backend.client import ApiError
        from frontend import shared

        def down():
            raise ApiError("backend down", 500)

        with mock.patch.object(shared, "st") as st:
            result = shared.read("load the earlier questions", down)

        self.assertIsNone(result)
        st.error.assert_called_once()
        self.assertIn("load the earlier questions", st.error.call_args.args[0])
        st.rerun.assert_not_called()

    def test_successful_read_returns_the_value(self):
        from frontend import shared

        with mock.patch.object(shared, "st") as st:
            result = shared.read("load the earlier questions", lambda: [{"question": "When?"}])

        self.assertEqual(result, [{"question": "When?"}])
        st.error.assert_not_called()
        st.rerun.assert_not_called()

    def test_pinecone_error_names_pinecone_not_the_model(self):
        from backend.client import ApiError
        from frontend import shared

        message = shared.explain(ApiError("Pinecone: RuntimeError: max namespaces (0)", 502), "generate the timeline")
        self.assertIn("PINECONE_API_KEY", message)
        self.assertIn("max namespaces (0)", message)
        self.assertNotIn("OPENROUTER_API_KEY", message)
        self.assertNotIn("model call failed", message)

    def test_model_error_still_points_at_openrouter(self):
        from backend.client import ApiError
        from frontend import shared

        message = shared.explain(ApiError("model returned 401", 502), "generate the timeline")
        self.assertIn("OPENROUTER_API_KEY", message)


class OcrToggleTests(unittest.TestCase):
    """Issue #19: the sidebar toggle warns when OCR is off and saves a change."""

    def render(self, enabled, choice):
        from frontend import shared
        fake = mock.Mock()
        fake.config.return_value = {"ocr": enabled}
        with mock.patch.object(shared, "st") as st, mock.patch.object(shared, "api", return_value=fake):
            st.toggle.return_value = choice
            shared.ocr_toggle()
        return st, fake

    def test_off_shows_the_warning_and_a_saved_change_is_pushed(self):
        st, fake = self.render(False, True)
        self.assertIn("OCR is off", st.warning.call_args.args[0])
        fake.set_ocr.assert_called_once_with(True)
        st.rerun.assert_called_once()

    def test_on_hides_the_warning_and_leaves_the_setting_alone(self):
        st, fake = self.render(True, True)
        st.warning.assert_not_called()
        fake.set_ocr.assert_not_called()
        st.rerun.assert_not_called()

class ReviewHelperTests(unittest.TestCase):
    """The UI/UX fixes of 2026-12-03: needs review, exports, README skipping, folders, highlights."""

    def setUp(self):
        from frontend import review
        self.r = review

    def test_plural_and_percent(self):
        self.assertEqual(self.r.plural(1, "event"), "1 event")
        self.assertEqual(self.r.plural(2, "event"), "2 events")
        self.assertEqual(self.r.pct(0.755), "76%")
        self.assertEqual(self.r.pct(None), "—")

    def test_needs_review(self):
        solid = dict(event("ok"), date_basis="explicit", flags=["unverified", "merged_duplicate"])
        self.assertFalse(self.r.needs_review(solid))  # unverified / merged alone aren't problems
        self.assertTrue(self.r.needs_review(dict(solid, date_basis="relative")))
        self.assertTrue(self.r.needs_review(dict(solid, event_date=None)))
        self.assertTrue(self.r.needs_review(dict(solid, confidence=0.3)))
        self.assertTrue(self.r.needs_review(dict(solid, conflicts=[{"attribute": "amount", "values": ["$1", "$2"]}])))
        self.assertTrue(self.r.needs_review(solid, {"verdict": "unsupported"}))
        shown = filter_events([solid, dict(solid, confidence=0.3)], {}, review_only=True)
        self.assertEqual(len(shown), 1)

    def test_exports(self):
        e = dict(event("Paid $1,000"), date_basis="explicit", flags=["gap"], event_id="evt-1",
                 conflicts=[{"attribute": "amount", "values": ["$1", "$2"]}])
        csv_text = self.r.events_csv([e], {"art-1": "letter.pdf"})
        self.assertIn("letter.pdf", csv_text)
        self.assertIn('"Paid $1,000"', csv_text)
        self.assertIn("amount: $1, $2", csv_text)
        md = self.r.events_markdown("Claim", [e], {"art-1": "letter.pdf"})
        self.assertIn("# Claim", md)
        self.assertIn("## Thursday, September 10, 2026", md)
        self.assertIn("confidence 80%", md)

    def test_readmes_are_left_out_also_inside_zips(self):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("packet/README_Level_1_Explicit.txt", "answers")
            z.writestr("packet/letters/a.txt", "claim text")
        kept, skipped = self.r.drop_readmes([("README.md", b"x"), ("a.txt", b"y"), ("packet.zip", buf.getvalue())])
        self.assertEqual([name for name, _ in kept], ["a.txt", "packet.zip"])
        self.assertEqual(skipped, ["README.md", "packet.zip/packet/README_Level_1_Explicit.txt"])
        with zipfile.ZipFile(io.BytesIO(kept[1][1])) as z:
            self.assertEqual(z.namelist(), ["packet/letters/a.txt"])  # every other path unchanged
        broken = [("bad.zip", b"not a zip")]
        self.assertEqual(self.r.drop_readmes(broken), (broken, []))

    def test_folder_becomes_one_zip_named_after_it(self):
        import io
        import zipfile
        name, raw = self.r.folder_to_zip([("Auto Claim 1/a.txt", b"1"), ("Auto Claim 1/sub/b.csv", b"2")])
        self.assertEqual(name, "Auto Claim 1.zip")
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(sorted(z.namelist()), ["a.txt", "sub/b.csv"])
        name, raw = self.r.folder_to_zip([("a.txt", b"1")])
        self.assertEqual(name, "folder.zip")

    def test_document_spans_highlights_every_stored_span_and_escapes(self):
        text = "<b>Loss</b> on May 1. Paid on May 9."
        page = self.r.document_spans_html(text, [(text.index("Paid"), len(text)), (0, 11), (5, 8), (90, 99)])
        self.assertEqual(page.count('<mark class="evidence-mark">'), 2)  # overlap and out-of-range dropped
        self.assertIn("&lt;b&gt;Loss&lt;/b&gt;", page)


class ReviewDecisionHelperTests(unittest.TestCase):
    """Issues #39, #46, #48, #49: decisions, run estimate, document pages, printable export."""

    def setUp(self):
        from frontend import review
        self.r = review
        self.event = {"event_id": "e1", "event_date": "2026-03-03", "event_type": "inspection",
                      "summary": "Inspected.", "confidence": 0.9, "date_basis": "explicit", "source": "a1",
                      "source_excerpt": "Inspected on March 3.", "flags": [], "conflicts": []}

    def test_apply_reviews_shows_edits_and_keeps_the_model_values(self):
        review = {"decision": "edited", "by": "Ana", "at": "2026-12-03T10:00:00Z",
                  "edits": {"event_date": "2026-03-04", "event_type": None, "summary": None}}
        (shown,) = self.r.apply_reviews([self.event], {"e1": review})
        self.assertEqual(shown["event_date"], "2026-03-04")
        self.assertEqual(shown["original"], {"event_date": "2026-03-03"})
        self.assertEqual(self.event["event_date"], "2026-03-03")  # input unchanged
        self.assertEqual(self.r.review_line(review), "Edited by Ana on Dec 3, 2026")

    def test_decision_filter(self):
        rejected = {**self.event, "event_id": "e2", "review": {"decision": "rejected"}}
        events = [self.event, rejected]
        visible = lambda choice: [e["event_id"] for e in self.r.filter_events(events, {}, decision=choice)]
        self.assertEqual(visible("All but rejected"), ["e1"])
        self.assertEqual(visible("Rejected"), ["e2"])
        self.assertEqual(visible("Not reviewed yet"), ["e1"])
        self.assertEqual(visible("All"), ["e1", "e2"])

    def test_decided_events_leave_needs_review(self):
        doubtful = {**self.event, "confidence": 0.2}
        self.assertEqual(len(self.r.filter_events([doubtful], {}, review_only=True)), 1)
        done = {**doubtful, "review": {"decision": "confirmed"}}
        self.assertEqual(self.r.filter_events([done], {}, review_only=True), [])

    def test_estimate_uses_the_last_run_or_a_default(self):
        self.assertAlmostEqual(self.r.estimate_run(10, None)["cost"], 0.09)
        last = {"documents_extracted": 4, "documents_loaded": 4, "cost_usd": 0.02,
                "durations": {"total_seconds": 40}}
        estimate = self.r.estimate_run(10, last)
        self.assertAlmostEqual(estimate["cost"], 0.05)
        self.assertAlmostEqual(estimate["seconds"], 100)

    def test_document_pages_split_only_pdfs(self):
        text = "page one\npage two"
        pdf = {"mime_type": "application/pdf", "text": text, "pages": [
            {"page_number": 1, "char_start": 0, "char_end": 8}, {"page_number": 2, "char_start": 9, "char_end": 17}]}
        self.assertEqual(self.r.document_pages(pdf), [(1, "page one"), (2, "page two")])
        self.assertEqual(self.r.document_pages({**pdf, "mime_type": "text/plain"}), [(None, text)])

    def test_printable_page_and_csv_carry_the_decision(self):
        rejected = {**self.event, "summary": "<b>Bad</b>", "review": {"decision": "rejected", "by": "Bo"}}
        page = self.r.events_print_html("Claim & co", [rejected], {"a1": "note.txt"})
        self.assertIn("<title>Claim &amp; co</title>", page)
        self.assertIn("&lt;b&gt;Bad&lt;/b&gt;", page)
        self.assertIn("class='ev rejected'", page)
        self.assertIn("Rejected by Bo", page)
        rows = self.r.events_csv([rejected], {"a1": "note.txt"}).splitlines()
        self.assertIn("review_decision", rows[0])
        self.assertIn("rejected,Bo", rows[1])


class DocumentLinkTests(unittest.TestCase):
    """A document name opens the whole document in a new browser tab."""

    def setUp(self):
        from frontend import review
        self.r = review

    def test_href_and_spans_round_trip(self):
        href = self.r.document_href("case-1", "art-2", [(4, 9), (None, 3)])
        self.assertEqual(href, "?case=case-1&doc=art-2&hl=4-9")
        self.assertEqual(self.r.parse_spans("4-9,bad,9-2,12-20"), [(4, 9), (12, 20)])

    def test_reader_marks_passages_and_pdf_pages(self):
        pdf = {"mime_type": "application/pdf", "text": "first page\nsecond <page>",
               "pages": [{"page_number": 1, "char_start": 0, "char_end": 10},
                         {"page_number": 2, "char_start": 11, "char_end": 24}]}
        page = self.r.document_reader_html(pdf, [(0, 5), (18, 24), (2, 4), (30, 40)])
        self.assertIn('<mark class="evidence-mark" id="first-passage">first</mark>', page)
        self.assertIn('<div class="page-break" id="page-2">Page 2</div>', page)
        self.assertIn('<mark class="evidence-mark">&lt;page&gt;</mark>', page)
        self.assertEqual(page.count("<mark"), 2)  # the overlapping and out-of-range spans are left out
