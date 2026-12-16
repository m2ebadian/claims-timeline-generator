# Issue #8, AO Level 6: work that was assigned and followed up, but that no document confirms happened.
#
#   02 "Assignment SYN-L6-010-FS concerns emergency mitigation completed for the reported fallen tree ..."
#   03 "We are checking whether emergency mitigation completed took place under assignment SYN-L6-010-FS.
#       We cannot verify completion from the available work log."
#
# Report-only: the finding goes into the assembly report, nothing in the timeline changes, and it is
# reported even when extraction produced no event for the activity. Never a new event: whether the work
# happened is exactly what is unknown.
#
# A finding needs, for one (assignment id, step, activity):
#   - an assignment document: a statement of the assignment that doesn't say the work happened
#     ("concerns", "scheduled", "requested" ...)
#   - a follow-up in another document, with explicit doubt that the work took place ("checking whether
#     ... took place", "cannot verify", "not confirmed") in the mention or the sentence next to it.
#     A missing date ("No completion date is recorded") is not doubt about whether it happened.
#   - no affirmative statement of the same assignment, step and activity anywhere in the readable text,
#     dated or not. Questions, negations, plans and disclaimers don't confirm; a confirmation of another
#     assignment, step or activity doesn't count either.
# Only text the case has is read: images that weren't OCR'd and unread pages can hold a confirmation this
# check can't see, so every result lists those documents.
# The assignment and the follow-up must name the same activity words; a confirmation may add or drop words
# ("The vendor reports emergency mitigation finished" confirms "emergency mitigation completed"). A
# confirmation must name the assignment id (or sit next to the document's only labelled one).

import re

from pydantic import BaseModel

from timeline_pipeline.assembly.candidates import AssemblyCandidate
from timeline_pipeline.assembly.conflicting import ASSIGNMENT_LABEL, account_assignment, claim_ids, step_and_activity
from timeline_pipeline.schema import Case, TextCoverage

UNCONFIRMED_NOTE = (
    "Report-only: an assignment that one document states and a follow-up in another document doubts "
    "(\"checking whether ... took place\", \"cannot verify\"), with no affirmative statement of the same "
    "assignment, step and activity in the case. The timeline is not changed and no event is created. Only the "
    "documents' readable text is checked: documents listed in unread_artifact_ids (images without OCR, "
    "unread pages) could hold a confirmation."
)

# a sentence, or a header line: a newline ends a unit when the next line starts with a capital letter, so
# "Document date: April 06, 2026" is its own unit but a PDF wrap ("on February\n17, 2026") is not
UNIT_END = re.compile(r"(?<=[.!?])\s+|\n+(?=[A-Z])")
QUESTION = re.compile(r"\bwhether\b|\?")
NEGATION = re.compile(r"\b(?:not|never|no|cannot|can't|unable|without|yet\s+to)\b|n't\b", re.IGNORECASE)
PLAN = re.compile(r"\b(?:concerns?|scheduled|planned|plans?|will|to\s+be|expected|requested|requests?|pending|"
                  r"awaiting|assigned|proposed|tentative|due)\b", re.IGNORECASE)
DOUBT = re.compile(r"\b(?:cannot|can't|unable\s+to|could\s+not|couldn't)\s+(?:verify|confirm)\b|"
                   r"\bnot\s+(?:yet\s+)?(?:been\s+)?(?:verified|confirmed)\b|\bpending\s+(?:verification|confirmation)\b|"
                   r"\b(?:unverified|unconfirmed)\b|\bwhether\b.*\b(?:took\s+place|occurred|happened)\b",
                   re.IGNORECASE | re.DOTALL)


class Passage(BaseModel):
    artifact_id: str
    excerpt: str  # verbatim: case text[char_start:char_end]
    char_start: int
    char_end: int
    candidate_indexes: list[int] = []  # extracted candidates whose excerpt overlaps this passage


class AssignmentCheck(BaseModel):
    assignment_id: str
    step: str  # start / completion / performed
    activity: list[str]  # the activity's words, sorted
    artifact_ids: list[str]
    assignment: list[Passage]  # how the assignment is stated
    follow_up: list[Passage]  # the follow-up mention
    doubt: list[Passage]  # the explicit doubt that the work took place
    confirmations: list[Passage] = []  # affirmative statements found: these prevent a finding
    unread_artifact_ids: list[str] = []  # documents with text this check couldn't read


def units(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for boundary in UNIT_END.finditer(text):
        spans.append((start, boundary.start()))
        start = boundary.end()
    spans.append((start, len(text)))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def mood(sentence: str) -> str:
    if QUESTION.search(sentence):
        return "question"
    if NEGATION.search(sentence):
        return "negated"
    if PLAN.search(sentence):
        return "plan"
    return "affirmative"


def passage(artifact_id: str, text: str, span: tuple[int, int], candidates, indexes) -> Passage:
    start, end = span
    related = [i for i in indexes if candidates[i].artifact_id == artifact_id and candidates[i].grounding.evidence
               and candidates[i].grounding.evidence.char_start < end and candidates[i].grounding.evidence.char_end > start]
    return Passage(artifact_id=artifact_id, excerpt=text[start:end], char_start=start, char_end=end,
                   candidate_indexes=related)


def unread(case: Case) -> list[str]:
    return sorted(a.artifact_id for a in case.artifacts if a.needs_ocr or a.text_coverage != TextCoverage.COMPLETE)


def check_unconfirmed_assignments(case: Case, candidates: tuple[AssemblyCandidate, ...] = ()
                                  ) -> tuple[list[AssignmentCheck], list[AssignmentCheck]]:
    # (findings, confirmed): assignments followed up with doubt and confirmed nowhere, and the ones a
    # confirmation kept from being a finding
    claims = claim_ids(case)
    indexes = range(len(candidates))
    mentions = {}  # (id, step, activity) -> list of (artifact, span, mood, doubt spans)
    for artifact in case.artifacts:
        text = artifact.text
        spans = units(text)
        for n, (start, end) in enumerate(spans):
            sentence = text[start:end]
            if DOUBT.search(sentence) and not QUESTION.search(sentence):
                continue  # "We cannot verify completion ...": doubt about a mention, not a mention itself
            parsed = step_and_activity(sentence)
            assignment = account_assignment(sentence, text, start, end, claims) if parsed else None
            if assignment is None:
                continue
            # the doubt sits in the mention or right next to it, and isn't about another assignment
            doubt = []
            for m in (n - 1, n, n + 1):
                if 0 <= m < len(spans):
                    near = text[spans[m][0]:spans[m][1]]
                    if DOUBT.search(near) and set(ASSIGNMENT_LABEL.findall(near)) - claims <= {assignment}:
                        doubt.append(spans[m])
            key = (assignment, parsed[0], parsed[1])
            mentions.setdefault(key, []).append((artifact, (start, end), mood(sentence), doubt))

    findings, confirmed = [], []
    def order(item):
        return item[0][0], item[0][1], sorted(item[0][2])

    for (assignment, step, activity), found in sorted(mentions.items(), key=order):
        plans = [m for m in found if m[2] == "plan"]
        follow_ups = [m for m in found if m[2] in ("question", "plan") and m[3]]
        pairs = [(p, f) for p in plans for f in follow_ups if p[0].artifact_id != f[0].artifact_id]
        if not pairs:
            continue
        stated = {id(p) for p, _ in pairs}
        followed = {id(f) for _, f in pairs}
        check = AssignmentCheck(
            assignment_id=assignment, step=step, activity=sorted(activity),
            artifact_ids=sorted({m[0].artifact_id for p, f in pairs for m in (p, f)}),
            assignment=[passage(m[0].artifact_id, m[0].text, m[1], candidates, indexes)
                        for m in found if id(m) in stated],
            follow_up=[passage(m[0].artifact_id, m[0].text, m[1], candidates, indexes)
                       for m in found if id(m) in followed],
            doubt=[passage(m[0].artifact_id, m[0].text, span, candidates, indexes)
                   for m in found if id(m) in followed for span in m[3]],
            confirmations=[passage(m[0].artifact_id, m[0].text, m[1], candidates, indexes)
                           for (other, other_step, other_activity), told in sorted(mentions.items(), key=order)
                           if other == assignment and other_step == step
                           and (activity <= other_activity or other_activity <= activity)
                           for m in told if m[2] == "affirmative"],
            unread_artifact_ids=unread(case),
        )
        (confirmed if check.confirmations else findings).append(check)
    return findings, confirmed
