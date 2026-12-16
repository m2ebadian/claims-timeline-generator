# The data team's ground truth classifies towing as other, not repair.

import unittest
from pathlib import Path

from eval.import_ao_packets import LABEL_TO_TYPE
from timeline_pipeline import config
from timeline_pipeline.assembly.demo import RESPONSES, TOW_TEXT
from timeline_pipeline.extraction.prompt import load_prompt_text, system_prompt
from timeline_pipeline.schema import EVENT_TYPE_TAXONOMY, EventType, load_ground_truth, load_timeline

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"
OLD_RULE = "Towing, mitigation and repairs are `repair`."


class TaxonomyTests(unittest.TestCase):
    def test_event_type_values_did_not_change(self):
        self.assertEqual({item.value for item in EventType}, {
            "loss", "contact", "inspection", "estimate", "repair", "payment", "decision", "other",
        })

    def test_towing_is_listed_under_other(self):
        self.assertIn("towing", EVENT_TYPE_TAXONOMY[EventType.OTHER][0].lower())

    def test_repair_says_towing_is_not_repair(self):
        definition = EVENT_TYPE_TAXONOMY[EventType.REPAIR][0]

        self.assertIn("Towing and vehicle pickup/drop-off are other, not repair", definition)
        self.assertIn("tarps", definition)
        self.assertIn("water extraction", definition)


class VehiclePickupTests(unittest.TestCase):
    def test_pickup_and_drop_off_are_listed_under_other(self):
        self.assertIn("vehicle pickup/drop-off", EVENT_TYPE_TAXONOMY[EventType.OTHER][0])

    def test_pickup_is_only_mentioned_in_repair_as_excluded(self):
        definition = EVENT_TYPE_TAXONOMY[EventType.REPAIR][0]
        included_part = definition.split("Towing and")[0]

        self.assertNotIn("pickup", included_part)

    def test_rendered_prompt_has_the_new_definition(self):
        self.assertIn("vehicle pickup/drop-off", system_prompt())


class PromptTests(unittest.TestCase):
    def test_default_prompt_is_v3(self):
        # #7: v4 dropped every "Photos cataloged" event on Level 4 (recall 96% -> 87%), so v3 is the default again
        self.assertEqual(config.PROMPT_VERSION, "extract_v3")

    def test_default_prompt_has_the_towing_rule(self):
        prompt = " ".join(system_prompt().split())  # the rule may wrap across lines

        self.assertIn("Towing is `other`, not `repair`.", prompt)
        self.assertNotIn(OLD_RULE, prompt)

    def test_older_prompt_files_are_preserved(self):
        for version in ("extract_v1", "extract_v2"):
            with self.subTest(version=version):
                text = load_prompt_text(version)
                self.assertIn(f"({version})", text)
                self.assertIn(OLD_RULE, text)


class FixtureTests(unittest.TestCase):
    def test_demo_tow_events_are_other(self):
        found = 0
        for response in RESPONSES.values():
            for event in response["events"]:
                if event["excerpt"] == TOW_TEXT:
                    found += 1
                    self.assertEqual(event["event_type"], "other")

        self.assertEqual(found, 2)

    def test_sample_timeline_tow_event_is_other(self):
        events = [e for e in load_timeline(SAMPLES / "timeline.json").events if "Towing" in e.summary]

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_type, EventType.OTHER)

    def test_sample_ground_truth_tow_event_is_other(self):
        events = [e for e in load_ground_truth(SAMPLES / "ground_truth.json").events if "Towing" in e.summary]

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_type, EventType.OTHER)

    def test_ao_label_mapping_is_not_relabelled(self):
        self.assertEqual(LABEL_TO_TYPE["emergency service completed"], EventType.REPAIR)
        self.assertEqual(LABEL_TO_TYPE["restoration completed"], EventType.REPAIR)


if __name__ == "__main__":
    unittest.main()
