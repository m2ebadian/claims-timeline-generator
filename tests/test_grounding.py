# Tests for SG-4 exact excerpt grounding.

import unittest

from timeline_pipeline.assembly import GroundingStatus, ground_excerpt
from timeline_pipeline.schema import Artifact, PageRange


def make_artifact(text, page_spans=None):
    if page_spans is None:
        page_spans = [(0, len(text))]

    pages = []
    for number, (start, end) in enumerate(page_spans, start=1):
        pages.append(PageRange(page_number=number, char_start=start, char_end=end))

    return Artifact(artifact_id="art-1", case_id="case-1", filename="a.txt", text=text, pages=tuple(pages))


class GroundingTestCase(unittest.TestCase):
    def assert_matched(self, artifact, excerpt, char_start, char_end, page):
        result = ground_excerpt(artifact, excerpt)

        self.assertEqual(result.status, GroundingStatus.MATCHED)
        self.assertEqual(result.match_count, 1)
        self.assertEqual(result.evidence.artifact_id, artifact.artifact_id)
        self.assertEqual(result.evidence.excerpt, excerpt)
        self.assertEqual(result.evidence.char_start, char_start)
        self.assertEqual(result.evidence.char_end, char_end)
        self.assertEqual(result.evidence.page, page)
        self.assertEqual(artifact.text[char_start:char_end], excerpt)

    def assert_no_evidence(self, artifact, excerpt, status, match_count=0):
        result = ground_excerpt(artifact, excerpt)

        self.assertEqual(result.status, status)
        self.assertEqual(result.match_count, match_count)
        self.assertIsNone(result.evidence)


class UniqueMatchTests(GroundingTestCase):
    def test_match_in_middle(self):
        artifact = make_artifact("Towed on May 1. Paid on May 2. Closed.")
        self.assert_matched(artifact, "Paid on May 2", 16, 29, 1)

    def test_match_is_whole_text(self):
        self.assert_matched(make_artifact("Paid"), "Paid", 0, 4, 1)

    def test_surrounding_whitespace_is_kept(self):
        artifact = make_artifact("Towed. Paid.")
        self.assert_matched(artifact, " Paid", 6, 11, 1)


class UnmatchedTests(GroundingTestCase):
    def test_missing_excerpt(self):
        self.assert_no_evidence(make_artifact("Towed on May 1."), "Paid", GroundingStatus.UNMATCHED)

    def test_case_has_to_match(self):
        self.assert_no_evidence(make_artifact("Towed on May 1."), "towed", GroundingStatus.UNMATCHED)

    def test_extra_whitespace_is_not_stripped(self):
        self.assert_no_evidence(make_artifact("Paid"), "Paid ", GroundingStatus.UNMATCHED)

    def test_empty_artifact_text(self):
        artifact = make_artifact("")
        self.assert_no_evidence(artifact, "Paid", GroundingStatus.UNMATCHED)


class AmbiguousTests(GroundingTestCase):
    def test_repeated_excerpt(self):
        artifact = make_artifact("Paid. Towed. Paid.")
        self.assert_no_evidence(artifact, "Paid", GroundingStatus.AMBIGUOUS, match_count=2)

    def test_overlapping_matches(self):
        self.assert_no_evidence(make_artifact("aaa"), "aa", GroundingStatus.AMBIGUOUS, match_count=2)

    def test_many_overlapping_matches(self):
        artifact = make_artifact("abababa")
        self.assert_no_evidence(artifact, "aba", GroundingStatus.AMBIGUOUS, match_count=3)

    def test_repeats_on_different_pages(self):
        artifact = make_artifact("Paid\nPaid", [(0, 4), (5, 9)])
        self.assert_no_evidence(artifact, "Paid", GroundingStatus.AMBIGUOUS, match_count=2)


class InvalidTests(GroundingTestCase):
    def test_empty_excerpt(self):
        self.assert_no_evidence(make_artifact("Paid"), "", GroundingStatus.INVALID)

    def test_whitespace_excerpts(self):
        for excerpt in [" ", "\n", "\r\n\t ", " "]:
            with self.subTest(excerpt=excerpt):
                artifact = make_artifact("Paid \n\r\n\t  ")
                self.assert_no_evidence(artifact, excerpt, GroundingStatus.INVALID)


class UnicodeTests(GroundingTestCase):
    def test_offsets_count_python_characters(self):
        artifact = make_artifact("😀 café paid")
        self.assert_matched(artifact, "café", 2, 6, 1)
        self.assert_matched(artifact, "paid", 7, 11, 1)

    def test_composed_and_decomposed_accents_do_not_match(self):
        artifact = make_artifact("café")
        self.assert_no_evidence(artifact, "café", GroundingStatus.UNMATCHED)

    def test_non_breaking_space_is_not_a_space(self):
        artifact = make_artifact("May 1")
        self.assert_no_evidence(artifact, "May 1", GroundingStatus.UNMATCHED)


class LineEndingTests(GroundingTestCase):
    def test_crlf_excerpt_matches_crlf_text(self):
        artifact = make_artifact("Line one\r\nLine two\r\n")
        self.assert_matched(artifact, "one\r\nLine", 5, 14, 1)

    def test_lf_excerpt_does_not_match_crlf_text(self):
        artifact = make_artifact("Line one\r\nLine two\r\n")
        self.assert_no_evidence(artifact, "one\nLine", GroundingStatus.UNMATCHED)

    def test_crlf_excerpt_does_not_match_lf_text(self):
        artifact = make_artifact("Line one\nLine two\n")
        self.assert_no_evidence(artifact, "one\r\nLine", GroundingStatus.UNMATCHED)


class PageTests(GroundingTestCase):
    def setUp(self):
        # the gap between the pages is 9..11
        self.artifact = make_artifact("Page one.\n\nPage two.", [(0, 9), (11, 20)])

    def test_match_filling_first_page(self):
        self.assert_matched(self.artifact, "Page one.", 0, 9, 1)

    def test_match_filling_last_page(self):
        self.assert_matched(self.artifact, "Page two.", 11, 20, 2)

    def test_match_crossing_pages_has_no_page(self):
        self.assert_matched(self.artifact, "one.\n\nPage", 5, 15, None)

    def test_match_running_into_gap_has_no_page(self):
        self.assert_matched(self.artifact, "Page one.\n", 0, 10, None)

    def test_match_starting_in_gap_has_no_page(self):
        self.assert_matched(self.artifact, "\n\nPage two.", 9, 20, None)

    def test_adjacent_pages_with_no_gap(self):
        artifact = make_artifact("abcdef", [(0, 3), (3, 6)])
        self.assert_matched(artifact, "abc", 0, 3, 1)
        self.assert_matched(artifact, "def", 3, 6, 2)
        self.assert_matched(artifact, "cd", 2, 4, None)

    def test_empty_page_in_the_middle(self):
        artifact = make_artifact("abc\n\ndef", [(0, 3), (4, 4), (5, 8)])
        self.assert_matched(artifact, "def", 5, 8, 3)
        self.assert_matched(artifact, "c\n\nd", 2, 6, None)


if __name__ == "__main__":
    unittest.main()
