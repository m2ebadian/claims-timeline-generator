# Find events from different documents that describe one occurrence but disagree, and merge
# them into one event that keeps both values (SG-4: "merged events that disagree on date or
# amount keep every value in conflicts and get contradiction; never silently pick one").
#
# Four rules. The first two raised no false alarm on the 75 AO cases (Levels 2-4, whose answer
# keys have no contradictions) while catching the seeded Level 5 dev ones:
#   - loss date: a claim has one loss, so dated loss events from different documents that are
#     1 to LOSS_WINDOW_DAYS days apart are one loss told with two dates
#   - amount: exactly two payment (or two estimate) events on the same day, from different
#     documents, sharing no amount, are one payment/estimate told with two amounts
#   - reconcile: a document says it records "the same activity (repair work started)" on its own
#     date, or asks to reconcile the date; the one event of that type from another document,
#     1 to RECONCILE_WINDOW_DAYS days away, whose text names that activity, is the same
#     occurrence told with two dates (AO's Level 5 seeds: field register vs vendor job log)
#   - assignment date (issue #14, AO Level 5): exactly two repair or inspection accounts from different
#     documents, 1 to ASSIGNMENT_WINDOW_DAYS days apart, naming the same assignment / work-order id and
#     the same step of the same activity ("repair work started"), each with its date written next to
#     that activity. See assignment_pairs. Runs before the reconcile rule, which gets the rest.
#     Tested on synthetic events built from the real Level 5 text; not yet measured on real model output.
# Other types and shapes are left alone: two inspections or contacts a few days apart are usually two
# real events (roofer vs adjuster inspection), and wording can't tell them apart reliably.
# Every merge is listed in the assembly report. Nothing is deleted.
#
# Date policy of a merge: the kept event's event_date is the primary account's date (explicit basis
# first, then higher confidence, then event id), and every date is in conflicts with its document.
# AO's Level 5 key instead leaves such an event undated; we keep a date so the event still sorts into
# the timeline, and the contradiction flag plus conflicts say that the date is disputed.

import re
from collections import defaultdict
from datetime import date

from pydantic import BaseModel

from timeline_pipeline.assembly.anchor_discovery import ROLE_WORDS
from timeline_pipeline.assembly.candidates import AssemblyCandidate
from timeline_pipeline.assembly.grounding import GroundingStatus
from timeline_pipeline.schema import Case, Conflict, DateBasis, DatePrecision, EventType, Flag, TimelineEvent

LOSS_WINDOW_DAYS = 7
RECONCILE_WINDOW_DAYS = 7
SAME_ACTIVITY = re.compile(r"same activity\s*\(([^)]+)\)", re.IGNORECASE)
RECONCILE = re.compile(r"\breconcil", re.IGNORECASE)
MONTH_WORDS = {"january", "february", "march", "april", "may", "june", "july", "august", "september",
               "october", "november", "december"}
MONEY_TYPES = (EventType.PAYMENT, EventType.ESTIMATE)
ASSIGNMENT_WINDOW_DAYS = 7
ASSIGNMENT_TYPES = (EventType.REPAIR, EventType.INSPECTION)

CONFLICT_NOTE = (
    "Events from different documents that describe one occurrence but disagree were merged into one event "
    "with both values in conflicts and the contradiction flag: dated loss events 1-7 days apart (a claim has "
    "one loss), the only two payments (or estimates) on a day when they share no amount, an event whose "
    "document records \"the same activity\" on another date (or asks to reconcile it) next to the one "
    "same-type event from another document 1-7 days away that names that activity, and the only two "
    "repair or inspection accounts of the same step under the same assignment or work-order id, 1-7 days "
    "apart. The kept event shows the primary account's date; every date is in conflicts. Other event types "
    "are not checked automatically."
)


class FoundContradiction(BaseModel):
    event_id: str  # the event that was kept
    merged_event_ids: list[str]
    attribute: str  # "event_date" or "amounts"
    values: list[str]
    artifact_ids: list[str]
    rule: str


def day(event: TimelineEvent) -> date | None:
    if event.event_date is None or event.date_precision != DatePrecision.DAY:
        return None
    return event.event_date


def documents(link, candidates: tuple[AssemblyCandidate, ...]) -> set[str]:
    return {candidates[index].artifact_id for index in link.candidate_indexes}


def usable(event: TimelineEvent) -> bool:
    return day(event) is not None and Flag.UNGROUNDED not in event.flags


def loss_pairs(events, links, candidates) -> list[tuple[int, int]]:
    losses = [i for i, e in enumerate(events) if e.event_type == EventType.LOSS and usable(e)]
    pairs = []
    for n, a in enumerate(losses):
        for b in losses[n + 1:]:
            gap = abs((day(events[a]) - day(events[b])).days)
            if 1 <= gap <= LOSS_WINDOW_DAYS and not documents(links[a], candidates) & documents(links[b], candidates):
                pairs.append((a, b))
    return pairs


def amount_pairs(events, links, candidates) -> list[tuple[int, int]]:
    by_day = defaultdict(list)
    for i, e in enumerate(events):
        if e.event_type in MONEY_TYPES and usable(e):
            by_day[(e.event_type, day(e))].append(i)
    pairs = []
    for group in by_day.values():
        if len(group) != 2:
            continue
        a, b = group
        first, second = events[a].amounts, events[b].amounts
        if first and second and not set(first) & set(second) \
                and not documents(links[a], candidates) & documents(links[b], candidates):
            pairs.append((a, b))
    return pairs


def text_of(event: TimelineEvent) -> str:
    return " ".join([event.summary, event.source_excerpt or ""] + [item.excerpt for item in event.evidence])


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) >= 4 and w not in MONTH_WORDS}


def activity_words(event: TimelineEvent) -> set[str] | None:
    """The activity a document says it records on another date, or None if it says no such thing."""
    text = text_of(event)
    named = SAME_ACTIVITY.search(text)
    if named:
        return words(named.group(1))
    if RECONCILE.search(text):
        return words(event.summary) - words("record records recorded reconcile reconciled reconciliation "
                                            "request requested date dates with that this pending")
    return None


def reconcile_pairs(events, links, candidates) -> list[tuple[int, int]]:
    pairs = []
    for a, first in enumerate(events):
        if not usable(first):
            continue
        activity = activity_words(first)
        if not activity:
            continue
        matches = []
        for b, second in enumerate(events):
            if b == a or second.event_type != first.event_type or not usable(second):
                continue
            gap = abs((day(first) - day(second)).days)
            if not 1 <= gap <= RECONCILE_WINDOW_DAYS:
                continue
            if documents(links[a], candidates) & documents(links[b], candidates):
                continue
            if activity <= words(text_of(second)):
                matches.append(b)
        if len(matches) == 1:  # two candidates: can't tell which one the document means, leave both
            pairs.append(tuple(sorted((a, matches[0]))))
    return sorted(set(pairs))


# --- assignment date rule (#14) ---------------------------------------------------------------
# a whole id with a digit part: SYN-L5-002-FS, WO-001-B, INSP-001-A (wider than anchor_discovery's
# REFERENCE_ID, which can't see SYN-L5-002). The lookarounds stop SYN-L5-002 matching inside SYN-L5-002-FS
ID = r"[A-Z]{2,}(?:-[A-Z0-9]+)*-\d+(?:-[A-Z0-9]+)*"
WHOLE_ID = re.compile(rf"(?<![A-Za-z0-9-]){ID}(?![A-Za-z0-9-])")
# a labelled claim field: "Claim reference: SYN-L5-002", "claim: SYN-L4-001", "Claim number SYN-..."
CLAIM_FIELD = re.compile(rf"\bclaim(?:\s+(?:reference|ref\.?|number|no\.?|id))?\s*[:#]?\s*((?-i:{ID}))(?![A-Za-z0-9-])",
                         re.IGNORECASE)
# an id labelled as an assignment or work order: "field assignment SYN-L5-002-FS", "Work order WO-001-B"
ASSIGNMENT_LABEL = re.compile(
    rf"\b(?:assignment|work[\s-]+order|job)(?:\s+(?:id|number|no\.?|reference|ref\.?))?\s*[:#]?\s*((?-i:{ID}))"
    r"(?![A-Za-z0-9-])", re.IGNORECASE)

MONTHS = {name: number for number, names in enumerate((
    ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",), ("june", "jun"),
    ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"), ("october", "oct"),
    ("november", "nov"), ("december", "dec")), start=1) for name in names}
MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
WRITTEN_DATES = (  # (pattern, order of year / month / day groups); \s+ also spans a PDF line wrap
    (re.compile(rf"\b({MONTH})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})\b", re.IGNORECASE), "mdy"),
    (re.compile(rf"\b(\d{{1,2}})\s+({MONTH})\.?,?\s+(\d{{4}})\b", re.IGNORECASE), "dmy"),
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), "ymd"),
)
# the step of the work an account reports. start / completion are anchor_discovery's ROLE_WORDS
STEP_WORDS = {**ROLE_WORDS, "performed": {"performed", "conducted"}}
NOT_ACTIVITY = {"was", "were", "is", "are", "been", "be", "being", "has", "have", "had", "the", "a", "an",
                "our", "their", "same", "activity", "records", "record", "recorded", "indicates", "on", "of",
                "we", "checking", "whether", "concerns", "assignment"}
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def written_dates(text: str) -> set[date]:
    found = set()
    for pattern, order in WRITTEN_DATES:
        for match in pattern.finditer(text):
            parts = dict(zip(order, match.groups()))
            month = MONTHS.get(parts["m"].lower().rstrip(".")) if not parts["m"].isdigit() else int(parts["m"])
            try:
                found.add(date(int(parts["y"]), month, int(parts["d"])))
            except (TypeError, ValueError):
                pass
    return found


def claim_ids(case: Case) -> set[str]:
    return {match for artifact in case.artifacts for match in CLAIM_FIELD.findall(artifact.text)}


def sentences(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for boundary in SENTENCE_END.finditer(text):
        spans.append((start, boundary.start()))
        start = boundary.end()
    spans.append((start, len(text)))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def step_and_activity(sentence: str) -> tuple[str, frozenset[str]] | None:
    """('start', {'repair', 'work'}) for "Repair work started on February 26, 2026." The activity is the
    words just before the step word (back to the last punctuation); None when it isn't one clear step."""
    text = WHOLE_ID.sub(" ", sentence)
    hits = [(match, step) for match in re.finditer(r"[A-Za-z]+(?:-[A-Za-z]+)*", text)
            for step, words in STEP_WORDS.items() if match.group().lower() in words]
    if len({step for _, step in hits}) != 1 or len(hits) != 1:
        return None
    match, step = hits[0]
    before = re.split(r"[:;,(\[\"]|\.\s", text[:match.start()])[-1]
    activity = [w.lower() for w in re.findall(r"[A-Za-z]+(?:-[A-Za-z]+)*", before) if w.lower() not in NOT_ACTIVITY]
    return (step, frozenset(activity[-3:])) if activity else None


def account_assignment(excerpt: str, text: str, start: int, end: int, claims: set[str]) -> str | None:
    """The assignment id one account is about: the one labelled in its excerpt, or failing that the one
    the document labels, when the sentence right next to the excerpt names it and states nothing else
    (no date, no step: "Reference: field assignment SYN-L5-002-FS.")."""
    in_excerpt = set(ASSIGNMENT_LABEL.findall(excerpt)) - claims
    if in_excerpt:
        return in_excerpt.pop() if len(in_excerpt) == 1 else None
    in_document = set(ASSIGNMENT_LABEL.findall(text)) - claims
    if len(in_document) != 1:
        return None
    (assignment,) = in_document
    spans = sentences(text)
    first = next((i for i, (s, e) in enumerate(spans) if e > start), None)
    last = next((i for i, (s, e) in enumerate(spans) if e >= end), None)
    if first is None or last is None:
        return None
    for index in (first - 1, last + 1):
        if 0 <= index < len(spans):
            neighbor = text[spans[index][0]:spans[index][1]]
            if assignment in ASSIGNMENT_LABEL.findall(neighbor) and not written_dates(neighbor) \
                    and step_and_activity(neighbor) is None:
                return assignment
    return None


def assignment_key(event: TimelineEvent, link, candidates, case: Case, claims: set[str]):
    """(assignment id, type, step, activity) for one eligible account, else None."""
    if event.event_type not in ASSIGNMENT_TYPES or not usable(event) or event.date_basis != DateBasis.EXPLICIT:
        return None
    if Flag.CONTRADICTION in event.flags or event.conflicts:
        return None
    accounts = [candidates[i] for i in link.candidate_indexes]
    if len({c.artifact_id for c in accounts}) != 1 \
            or any(c.grounding.status != GroundingStatus.MATCHED or c.grounding.evidence is None for c in accounts):
        return None  # one account from one document, its excerpt found exactly once
    artifact = next((a for a in case.artifacts if a.artifact_id == accounts[0].artifact_id), None)
    if artifact is None:
        return None
    keys = set()
    for account in accounts:
        evidence = account.grounding.evidence
        # the date has to be written in the same sentence as the activity, not taken from a header
        tied = [step_and_activity(s) for s in SENTENCE_END.split(evidence.excerpt)
                if day(event) in written_dates(s) and step_and_activity(s) is not None]
        assignment = account_assignment(evidence.excerpt, artifact.text, evidence.char_start, evidence.char_end, claims)
        if len(tied) != 1 or assignment is None:
            return None
        keys.add((assignment, event.event_type, *tied[0]))
    return keys.pop() if len(keys) == 1 else None


def assignment_pairs(events, links, candidates, case: Case | None) -> list[tuple[int, int]]:
    if case is None:
        return []
    claims = claim_ids(case)
    groups = defaultdict(list)
    for i, event in enumerate(events):
        key = assignment_key(event, links[i], candidates, case, claims)
        if key is not None:
            groups[key].append(i)
    pairs = []
    for group in groups.values():
        if len(group) != 2:  # one account has nothing to disagree with; three or more is ambiguous
            continue
        a, b = group
        gap = abs((day(events[a]) - day(events[b])).days)
        if 1 <= gap <= ASSIGNMENT_WINDOW_DAYS and not documents(links[a], candidates) & documents(links[b], candidates):
            pairs.append((a, b))
    return pairs


def components(pairs: list[tuple[int, int]]) -> list[list[int]]:
    neighbors = defaultdict(set)
    for a, b in pairs:
        neighbors[a].add(b)
        neighbors[b].add(a)
    seen, groups = set(), []
    for start in sorted(neighbors):
        if start in seen:
            continue
        stack, group = [start], []
        seen.add(start)
        while stack:
            node = stack.pop()
            group.append(node)
            for other in neighbors[node] - seen:
                seen.add(other)
                stack.append(other)
        groups.append(sorted(group))
    return groups


def primary_rank(event: TimelineEvent) -> tuple[bool, float, str]:
    return event.date_basis != DateBasis.EXPLICIT, -event.confidence, event.event_id


def merge(members: list[TimelineEvent], attribute: str, rule: str = "") -> tuple[TimelineEvent, Conflict]:
    primary = min(members, key=primary_rank)
    if rule == "reconcile_date":
        # keep the plain record of the activity; the note that disputes its date is the other value
        plain = [e for e in members if activity_words(e) is None]
        if len(plain) == 1:
            primary = plain[0]
    ordered = [primary] + sorted((e for e in members if e is not primary), key=lambda e: e.event_id)
    if attribute == "event_date":
        values = [e.event_date.isoformat() for e in ordered]
    else:
        values = [", ".join(e.amounts) for e in ordered]
    conflict = Conflict(attribute=attribute, values=values, artifact_ids=[e.source for e in ordered])

    evidence = []
    for e in ordered:
        evidence += [item for item in e.evidence if item not in evidence]
    flags = {Flag.CONTRADICTION, Flag.MERGED_DUPLICATE}
    for e in members:
        flags |= set(e.flags)
    kept = primary.model_copy(update={
        "evidence": evidence,
        "flags": [flag for flag in Flag if flag in flags],
        "conflicts": list(primary.conflicts) + [conflict],
        "confidence": min(e.confidence for e in members),  # two sources disagree: no more sure than the weakest
    })
    return kept, conflict


def merge_conflicting(events: list[TimelineEvent], links: list, candidates: tuple[AssemblyCandidate, ...],
                      case: Case | None = None) -> tuple[list[TimelineEvent], list, list[FoundContradiction]]:
    """events and links are parallel lists (EventCandidateLink per event). case (its documents' text) is
    needed for the assignment rule only; without it that rule is skipped."""
    events, links = list(events), list(links)
    found, remove, merged = [], set(), set()

    for rule, attribute, pairs in (("loss_date", "event_date", loss_pairs(events, links, candidates)),
                                   ("same_day_amount", "amounts", amount_pairs(events, links, candidates)),
                                   ("same_assignment_date", "event_date",
                                    assignment_pairs(events, links, candidates, case)),
                                   ("reconcile_date", "event_date", reconcile_pairs(events, links, candidates))):
        for group in components([p for p in pairs if not set(p) & merged]):  # one merge per event
            members = [events[i] for i in group]
            kept, conflict = merge(members, attribute, rule)
            keep_index = next(i for i in group if events[i].event_id == kept.event_id)

            candidate_indexes, anchors = set(), set()
            for i in group:
                candidate_indexes |= set(links[i].candidate_indexes)
                anchors |= set(links[i].anchor_candidate_indexes)
            links[keep_index] = links[keep_index].model_copy(update={
                "candidate_indexes": sorted(candidate_indexes),
                "anchor_candidate_indexes": sorted(anchors - candidate_indexes),
            })
            events[keep_index] = kept
            found.append(FoundContradiction(
                event_id=kept.event_id, merged_event_ids=sorted(events[i].event_id for i in group if i != keep_index),
                attribute=attribute, values=conflict.values, artifact_ids=conflict.artifact_ids, rule=rule,
            ))
            remove |= {i for i in group if i != keep_index}
            merged |= set(group)

    keep = [i for i in range(len(events)) if i not in remove]
    return [events[i] for i in keep], [links[i] for i in keep], found
