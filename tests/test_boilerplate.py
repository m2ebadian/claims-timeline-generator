# Setting aside undated template sentences repeated across documents (assembly/boilerplate.py).

import unittest

from test_auto_links_and_folding import assemble, explicit, undated

FILED = "Documentation received and filed."
FNOL = f"Case update: Roof leak discovered occurred on February 19, 2026. {FILED}"
EMAIL = f"Adjuster visit occurred on February 23, 2026. {FILED}"


def documents():
    return {
        "art-fnol": (FNOL, [explicit("Roof leak discovered occurred on February 19, 2026.", "Roof leak discovered.",
                                     "loss", "2026-02-19"),
                            undated(FILED, "Documentation was received and filed.", "other")]),
        "art-email": (EMAIL, [explicit("Adjuster visit occurred on February 23, 2026.", "Adjuster visited.",
                                       "inspection", "2026-02-23"),
                              undated(FILED, "Documentation was received and filed.", "other")]),
    }


class BoilerplateTests(unittest.TestCase):
    def test_off_by_default(self):
        assembled = assemble(documents())
        self.assertEqual(len(assembled.timeline.events), 4)
        self.assertEqual(assembled.report.set_aside_boilerplate, [])

    def test_repeated_undated_sentence_is_set_aside_and_listed(self):
        assembled = assemble(documents(), set_aside_repeated_boilerplate=True)
        summaries = sorted(e.summary for e in assembled.timeline.events)
        self.assertEqual(summaries, ["Adjuster visited.", "Roof leak discovered."])

        aside = assembled.report.set_aside_boilerplate
        self.assertEqual(len(aside), 2)
        self.assertTrue(all(item.documents_with_excerpt == 2 for item in aside))
        self.assertEqual({item.evidence[0].artifact_id for item in aside}, {"art-fnol", "art-email"})
        self.assertEqual(len(assembled.report.event_links), 2)  # links stay parallel to events

    def test_sentence_in_one_document_is_kept(self):
        docs = documents()
        docs["art-email"] = (EMAIL.replace(FILED, ""), docs["art-email"][1][:1])
        assembled = assemble(docs, set_aside_repeated_boilerplate=True)
        self.assertIn("Documentation was received and filed.", [e.summary for e in assembled.timeline.events])

    def test_undated_loss_is_never_set_aside(self):
        line = "Loss category: basement sewer backup"
        assembled = assemble({
            "art-a": (line, [undated(line, "Basement sewer backup loss.", "loss")]),
            "art-b": (line + "\nMore notes.", [undated(line, "Basement sewer backup loss.", "loss")]),
        }, set_aside_repeated_boilerplate=True)
        self.assertEqual(assembled.report.set_aside_boilerplate, [])

    def test_dated_events_are_never_set_aside(self):
        line = "Inspection completed on March 3, 2026 at the site."
        assembled = assemble({
            "art-a": (line, [explicit(line, "Inspection completed.")]),
            "art-b": (line, [explicit(line, "Inspection completed.")]),
        }, set_aside_repeated_boilerplate=True)
        self.assertEqual(assembled.report.set_aside_boilerplate, [])

    def test_short_excerpts_are_kept(self):
        assembled = assemble({
            "art-a": ("Approved.", [undated("Approved.", "Approved.", "decision")]),
            "art-b": ("Approved.", [undated("Approved.", "Approved.", "decision")]),
        }, set_aside_repeated_boilerplate=True)
        self.assertEqual(assembled.report.set_aside_boilerplate, [])

    def test_line_breaks_inside_words_do_not_hide_the_repeat(self):
        # Level 3 packet PDFs wrap lines inside words, each document in another place
        first, second = "Documentation re\nceived and filed.", "Documenta\ntion received and filed."
        fnol = f"Case update: Roof leak discovered occurred on February 19, 2026. {first}"
        email = f"Adjuster visit occurred on February 23, 2026. {second}"
        assembled = assemble({
            "art-fnol": (fnol, [undated(first, "Documentation was received and filed.", "other")]),
            "art-email": (email, [undated(second, "Documentation was received and filed.", "other")]),
        }, set_aside_repeated_boilerplate=True)
        self.assertEqual(assembled.timeline.events, [])
        self.assertEqual(len(assembled.report.set_aside_boilerplate), 2)

    def test_normalize_keeps_letters_digits_and_dollars_only(self):
        from timeline_pipeline.assembly.boilerplate import normalize
        self.assertEqual(normalize("Documenta\ntion received and filed."), "documentationreceivedandfiled")
        self.assertEqual(normalize("Paid $1,200.00 on 3/4"), "paid$120000on34")


if __name__ == "__main__":
    unittest.main()
