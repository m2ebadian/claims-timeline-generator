# Tests for rebuilding a timeline from a saved run and reviewed links. No model calls.

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

from timeline_pipeline.assembly.report import AssemblyReport
from timeline_pipeline.replay_case import ReviewedLinks, load_reviewed_links, main, run_replay
from timeline_pipeline.schema import Flag, load_timeline

CASE_ID = "case-1"
STAMP = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)
FIXTURES = Path(__file__).parent / "fixtures"

INSPECTED = "Inspection reference INSP-001-A was performed on January 16, 2026."
MEASURES = "Field documentation for INSP-001-A confirms measures were installed on the same day as that inspection."
HEADER = "Loss description: rear-end collision"
STARTED = "Work order WO-001-B started on January 18, 2026."
COMPLETED = "Work for WO-001-B was completed 3 calendar days after the start date recorded on the work order."


def explicit(summary, event_type, excerpt, event_date):
    return {"summary": summary, "event_type": event_type, "date_text": excerpt, "event_date": event_date,
            "date_precision": "day", "date_basis": "explicit", "relative": None, "excerpt": excerpt}


def relative(summary, event_type, excerpt, offset, anchor):
    return {"summary": summary, "event_type": event_type, "date_text": excerpt, "event_date": None,
            "date_precision": "day", "date_basis": "relative",
            "relative": {"offset_days": offset, "anchor": anchor}, "excerpt": excerpt}


def undated(summary, event_type, excerpt):
    return {"summary": summary, "event_type": event_type, "date_text": None, "event_date": None,
            "date_precision": "unknown", "date_basis": "unknown", "relative": None, "excerpt": excerpt}


def default_documents():
    return {
        "art-a": (INSPECTED, [explicit("Inspection performed.", "inspection", INSPECTED, "2026-01-16")]),
        "art-b": (HEADER + "\n" + MEASURES, [
            undated("Loss recorded.", "loss", HEADER),
            relative("Measures installed.", "repair", MEASURES, 0, "inspection INSP-001-A"),
        ]),
        "art-c": (STARTED, [explicit("Work started.", "repair", STARTED, "2026-01-18")]),
        "art-d": (COMPLETED, [relative("Work completed.", "repair", COMPLETED, 3, "start date on work order WO-001-B")]),
    }


def default_links():
    return {
        "note": "Test links.",
        "case_id": CASE_ID,
        "links": [
            {"dependent_index": 2, "dependent_artifact_id": "art-b", "dependent_event_index": 1,
             "anchor_index": 0, "anchor_artifact_id": "art-a", "anchor_event_index": 0,
             "reference_id": "INSP-001-A", "offset_days": 0},
            {"dependent_index": 4, "dependent_artifact_id": "art-d", "dependent_event_index": 0,
             "anchor_index": 3, "anchor_artifact_id": "art-c", "anchor_event_index": 0,
             "reference_id": "WO-001-B", "offset_days": 3},
        ],
    }


class ReplayTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.run_dir = self.root / "live"
        self.out = self.root / "replay"
        self.links_path = self.root / "links.json"
        self.save_run(default_documents())

    def file_hash(self, name):
        return hashlib.sha256((self.run_dir / name).read_bytes()).hexdigest()

    def edit_json(self, name, change):
        # changes a saved file but leaves the reviewed links as they were
        path = self.run_dir / name
        payload = json.loads(path.read_text(encoding="utf-8"))
        change(payload)
        path.write_text(json.dumps(payload), encoding="utf-8")

    def save_run(self, documents, case_id=CASE_ID, extraction_case_id=None):
        self.run_dir.mkdir(exist_ok=True)
        artifacts = []
        results = []
        extractions = {}

        for artifact_id, (text, events) in documents.items():
            artifacts.append({
                "case_id": case_id, "artifact_id": artifact_id, "filename": f"{artifact_id}.txt", "text": text,
                "pages": [{"page_number": 1, "char_start": 0, "char_end": len(text)}],
            })
            results.append({"artifact_id": artifact_id, "filename": f"{artifact_id}.txt", "status": "extracted", "events": len(events)})
            extractions[artifact_id] = {"artifact_date": "2026-01-25", "events": events}

        (self.run_dir / "case.json").write_text(json.dumps({"case_id": case_id, "artifacts": artifacts}), encoding="utf-8")
        (self.run_dir / "extraction.json").write_text(json.dumps({
            "case_id": extraction_case_id or case_id,
            "report": {"case_id": case_id, "model": "saved/model", "prompt_version": "extract_v3", "results": results},
            "extractions": extractions,
        }), encoding="utf-8")
        self.save_links(default_links())

    def save_links(self, links):
        links = dict(links, case_sha256=self.file_hash("case.json"), extraction_sha256=self.file_hash("extraction.json"))
        self.links_path.write_text(json.dumps(links), encoding="utf-8")

    def changed_link(self, position=0, **changes):
        links = default_links()
        links["links"][position].update(changes)
        self.save_links(links)

    def run_main(self, extra=()):
        argv = [str(self.run_dir), "--links", str(self.links_path), "--out", str(self.out)] + list(extra)
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(argv)
        self.stdout = stdout.getvalue()
        self.stderr = stderr.getvalue()
        return code

    def assert_rejected(self, reason):
        self.assertEqual(self.run_main(), 2)
        self.assertIn(reason, self.stderr)
        self.assertFalse(self.out.exists())


class SuccessfulReplayTests(ReplayTestCase):
    def setUp(self):
        super().setUp()
        self.assembled = run_replay(self.run_dir, self.links_path, self.out, generated_at=STAMP)
        self.events = {event.summary: event for event in self.assembled.timeline.events}

    def test_both_links_resolve(self):
        self.assertEqual(self.events["Measures installed."].event_date, date(2026, 1, 16))
        self.assertEqual(self.events["Work completed."].event_date, date(2026, 1, 21))

    def test_both_keep_dependent_and_anchor_evidence(self):
        self.assertEqual([item.artifact_id for item in self.events["Measures installed."].evidence], ["art-b", "art-a"])
        self.assertEqual([item.artifact_id for item in self.events["Work completed."].evidence], ["art-d", "art-c"])

    def test_no_event_is_removed(self):
        self.assertEqual(len(self.assembled.timeline.events), 5)

    def test_other_undated_event_stays_undated(self):
        self.assertIsNone(self.events["Loss recorded."].event_date)
        self.assertIn(Flag.UNDATED, self.events["Loss recorded."].flags)

    def test_files_load_back(self):
        timeline = load_timeline(self.out / "timeline.json")
        report = AssemblyReport.model_validate_json((self.out / "assembly_report.json").read_text(encoding="utf-8"))

        self.assertEqual(timeline, self.assembled.timeline)
        self.assertEqual(report, self.assembled.report)

    def test_model_comes_from_the_saved_run(self):
        self.assertEqual(self.assembled.timeline.model, "saved/model")
        self.assertEqual(self.assembled.timeline.prompt_version, "extract_v3")

    def test_links_stay_labelled_as_caller_supplied(self):
        self.assertIn("not automatically verified", self.assembled.report.date_links_note)

    def test_discovery_stays_report_only(self):
        self.assertEqual(len(self.assembled.report.anchor_discoveries), 2)
        self.assertEqual(len(self.assembled.report.date_link_resolutions), 2)

    def test_original_files_are_not_changed(self):
        self.assertEqual(sorted(path.name for path in self.run_dir.iterdir()), ["case.json", "extraction.json"])


class CommandLineTests(ReplayTestCase):
    def test_success_exit_code(self):
        self.assertEqual(self.run_main(), 0)
        self.assertIn("no model calls", self.stdout)

    def test_no_network_call_or_client_is_used(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network call")) as urlopen:
            with mock.patch("timeline_pipeline.extraction.client.OpenRouterClient.__init__",
                            side_effect=AssertionError("client created")) as client:
                self.assertEqual(self.run_main(), 0)

        urlopen.assert_not_called()
        client.assert_not_called()

    def test_link_that_validates_but_cannot_resolve_is_reported(self):
        documents = default_documents()
        documents["art-c"] = (STARTED, [dict(explicit("Work started.", "repair", STARTED, "2026-01-01"), date_precision="month")])
        self.save_run(documents)

        self.assertEqual(self.run_main(), 1)
        self.assertIn("1 reviewed links did not resolve", self.stdout)
        self.assertTrue((self.out / "timeline.json").exists())

    def test_arguments_are_required(self):
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                main([str(self.run_dir)])


class LoadingTests(ReplayTestCase):
    def test_missing_case_file(self):
        (self.run_dir / "case.json").unlink()
        self.assertEqual(self.run_main(), 2)
        self.assertFalse(self.out.exists())

    def test_missing_links_file(self):
        self.links_path.unlink()
        self.assertEqual(self.run_main(), 2)

    def test_bad_json(self):
        (self.run_dir / "extraction.json").write_text("{not json", encoding="utf-8")
        self.save_links(default_links())
        self.assertEqual(self.run_main(), 2)
        self.assertFalse(self.out.exists())

    def test_files_from_two_different_runs(self):
        self.save_run(default_documents(), extraction_case_id="case-other")
        self.assert_rejected("case-other")

    def test_inconsistent_extraction_report(self):
        path = self.run_dir / "extraction.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["report"]["results"][0]["events"] = 9
        path.write_text(json.dumps(payload), encoding="utf-8")
        self.save_links(default_links())

        self.assert_rejected("reports 9 events")

    def test_unknown_field_in_links_file(self):
        links = default_links()
        links["links"][0]["dependent_idx"] = 2
        self.save_links(links)

        self.assertEqual(self.run_main(), 2)

    def test_reviewed_fixture_loads_and_matches_the_anchor_review(self):
        reviewed = load_reviewed_links(FIXTURES / "level_4_packet_1_reviewed_links.json")
        review = json.loads((FIXTURES / "level_4_packet_1_anchor_review.json").read_text(encoding="utf-8"))

        self.assertIsInstance(reviewed, ReviewedLinks)
        self.assertIn("NOT official AO ground truth", reviewed.note)
        self.assertEqual(len(reviewed.case_sha256), 64)
        self.assertEqual(len(reviewed.extraction_sha256), 64)
        self.assertEqual(
            [(link.dependent_index, link.anchor_index, link.reference_id) for link in reviewed.links],
            [(item["dependent"], item["anchor"], item["reference"]) for item in review["dependencies"]],
        )
        for link in reviewed.links:
            self.assertEqual(review["candidates"][link.dependent_index]["relative"]["offset_days"], link.offset_days)


class SavedInputBindingTests(ReplayTestCase):
    # in all of these the ids, reference ids and offsets still match, only the saved input changed
    def assert_rejected_as_changed(self, name):
        self.assert_rejected(f"{name} isn't the file these links were reviewed against")

    def test_matching_hashes_are_accepted(self):
        self.assertEqual(self.run_main(), 0)

    def test_changed_anchor_date_is_rejected(self):
        def move_date(payload):
            payload["extractions"]["art-a"]["events"][0]["event_date"] = "2026-01-20"

        self.edit_json("extraction.json", move_date)
        self.assert_rejected_as_changed("extraction.json")

    def test_changed_document_text_is_rejected(self):
        def change_text(payload):
            artifact = payload["artifacts"][0]
            artifact["text"] = artifact["text"] + " Extra."
            artifact["pages"][0]["char_end"] = len(artifact["text"])

        self.edit_json("case.json", change_text)
        self.assert_rejected_as_changed("case.json")

    def test_reordered_extraction_events_are_rejected(self):
        def reorder(payload):
            payload["extractions"]["art-b"]["events"].reverse()

        self.edit_json("extraction.json", reorder)
        self.assert_rejected_as_changed("extraction.json")

    def test_a_change_to_only_the_formatting_is_rejected(self):
        path = self.run_dir / "case.json"
        path.write_bytes(path.read_bytes() + b"\n")

        self.assert_rejected_as_changed("case.json")

    def test_hashes_are_required(self):
        payload = json.loads(self.links_path.read_text(encoding="utf-8"))
        del payload["extraction_sha256"]
        self.links_path.write_text(json.dumps(payload), encoding="utf-8")

        self.assertEqual(self.run_main(), 2)
        self.assertFalse(self.out.exists())

    def test_rejected_input_writes_nothing_and_leaves_old_output_alone(self):
        self.assertEqual(self.run_main(), 0)
        before = (self.out / "timeline.json").read_bytes()
        self.edit_json("case.json", lambda payload: payload["artifacts"].reverse())

        self.assertEqual(self.run_main(["--overwrite"]), 2)
        self.assertEqual((self.out / "timeline.json").read_bytes(), before)


class SaveFailureTests(ReplayTestCase):
    def run_with_failing_report_write(self):
        original = Path.write_text

        def fail_on_report(path, *args, **kwargs):
            if path.name == "assembly_report.json":
                raise OSError("disk full")
            return original(path, *args, **kwargs)

        with mock.patch.object(Path, "write_text", fail_on_report):
            return self.run_main()

    def test_failure_partway_through_says_output_may_be_incomplete(self):
        self.assertEqual(self.run_with_failing_report_write(), 3)

        self.assertIn("disk full", self.stderr)
        self.assertIn("may be missing or incomplete", self.stderr)
        self.assertNotIn("nothing", self.stderr.lower())
        self.assertTrue((self.out / "timeline.json").exists())
        self.assertFalse((self.out / "assembly_report.json").exists())

    def test_failed_save_is_not_reported_as_success(self):
        self.run_with_failing_report_write()
        self.assertNotIn("saved to", self.stdout)


class LinkValidationTests(ReplayTestCase):
    def test_links_for_another_case(self):
        links = default_links()
        links["case_id"] = "case-other"
        self.save_links(links)
        self.assert_rejected("case-other")

    def test_wrong_dependent_artifact(self):
        self.changed_link(dependent_artifact_id="art-z")
        self.assert_rejected("not art-z")

    def test_wrong_anchor_artifact(self):
        self.changed_link(anchor_artifact_id="art-z")
        self.assert_rejected("not art-z")

    def test_wrong_dependent_event_index(self):
        self.changed_link(dependent_event_index=7)
        self.assert_rejected("not 7")

    def test_wrong_anchor_event_index(self):
        self.changed_link(anchor_event_index=7)
        self.assert_rejected("not 7")

    def test_wrong_offset(self):
        self.changed_link(offset_days=4)
        self.assert_rejected("not 4")

    def test_reference_missing_from_the_dependent(self):
        documents = default_documents()
        other = "Measures were installed on the same day as that inspection."
        documents["art-b"] = (HEADER + "\n" + other, [
            undated("Loss recorded.", "loss", HEADER),
            relative("Measures installed.", "repair", other, 0, "inspection INSP-001-A"),
        ])
        self.save_run(documents)

        self.assert_rejected("dependent 2's grounded excerpt doesn't contain INSP-001-A")

    def test_reference_missing_from_the_anchor(self):
        self.changed_link(reference_id="WO-001-B")
        self.assert_rejected("anchor 0's grounded excerpt doesn't contain WO-001-B")

    def test_partial_reference_is_not_accepted(self):
        self.changed_link(reference_id="INSP-001")
        self.assert_rejected("doesn't contain INSP-001")

    def test_index_out_of_range(self):
        self.changed_link(anchor_index=99)
        self.assert_rejected("anchor index 99 is out of range")

    def test_negative_index(self):
        self.changed_link(dependent_index=-1)
        self.assert_rejected("dependent index -1 is out of range")

    def test_dependent_without_a_relative_date(self):
        self.changed_link(
            dependent_index=0, dependent_artifact_id="art-a", dependent_event_index=0,
            anchor_index=2, anchor_artifact_id="art-b", anchor_event_index=1,
        )
        self.assert_rejected("has no relative date")

    def test_positions_from_a_different_run_are_refused(self):
        documents = default_documents()
        text, events = documents["art-b"]
        documents["art-b"] = (text, list(reversed(events)))
        self.save_run(documents)

        self.assert_rejected("the reviewed links don't fit this run")

    def test_one_bad_link_stops_the_whole_replay(self):
        self.changed_link(position=1, offset_days=9)
        self.assert_rejected("not 9")

    def test_every_problem_is_listed(self):
        self.changed_link(dependent_artifact_id="art-z", offset_days=9)
        self.assertEqual(self.run_main(), 2)
        self.assertIn("art-z", self.stderr)
        self.assertIn("not 9", self.stderr)


class OverwriteTests(ReplayTestCase):
    def test_existing_output_is_refused(self):
        self.assertEqual(self.run_main(), 0)
        (self.out / "timeline.json").write_text("keep me", encoding="utf-8")

        self.assertEqual(self.run_main(), 2)
        self.assertEqual((self.out / "timeline.json").read_text(encoding="utf-8"), "keep me")

    def test_one_existing_file_blocks_both(self):
        self.out.mkdir()
        (self.out / "assembly_report.json").write_text("keep me", encoding="utf-8")

        self.assertEqual(self.run_main(), 2)
        self.assertFalse((self.out / "timeline.json").exists())

    def test_overwrite_replaces_output(self):
        self.assertEqual(self.run_main(), 0)
        (self.out / "timeline.json").write_text("old", encoding="utf-8")

        self.assertEqual(self.run_main(["--overwrite"]), 0)
        load_timeline(self.out / "timeline.json")

    def test_output_can_never_be_the_original_run(self):
        before = (self.run_dir / "case.json").read_bytes()
        self.out = self.run_dir

        self.assertEqual(self.run_main(["--overwrite"]), 2)
        self.assertIn("different folder", self.stderr)
        self.assertEqual((self.run_dir / "case.json").read_bytes(), before)
        self.assertFalse((self.run_dir / "timeline.json").exists())


if __name__ == "__main__":
    unittest.main()
