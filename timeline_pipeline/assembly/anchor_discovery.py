import re
from datetime import date
from enum import Enum

from pydantic import BaseModel

from timeline_pipeline.assembly.candidates import AssemblyCandidate
from timeline_pipeline.assembly.cross_document import anchor_problem, dependent_problem
from timeline_pipeline.schema import EventType

# Only plain descriptions that name one kind of event. "repairs" and "call" are left out
# on purpose: a repair event can be the start or the finish, and contact covers more than calls.
# Anything with an extra word ("the second inspection") isn't in here, so it stays unsupported.
ANCHOR_PHRASES = {
    "inspection": EventType.INSPECTION,
    "payment": EventType.PAYMENT,
    "estimate": EventType.ESTIMATE,
    "loss": EventType.LOSS,
    "accident": EventType.LOSS,
    "collision": EventType.LOSS,
    # words that only ever name the loss itself ("two days after the storm", Level 5 Dev Case 3)
    "crash": EventType.LOSS,
    "storm": EventType.LOSS,
    "hail storm": EventType.LOSS,
    "hailstorm": EventType.LOSS,
    "windstorm": EventType.LOSS,
    "fire": EventType.LOSS,
    "flood": EventType.LOSS,
    "theft": EventType.LOSS,
    "burglary": EventType.LOSS,
    "break-in": EventType.LOSS,
    # "vehicle inspection" is left out on purpose: in L1test-MINT-03 the only usable match was an
    # inspection the insured said was planned that day, which was moved, so the date came out wrong
}

# words that name a type next to a reference id ("after INSP-001 inspection"); kept to the first six
# so a word like "fire" in "fire department report RPT-1" never decides the type
REFERENCE_TYPE_WORDS = {word: ANCHOR_PHRASES[word]
                        for word in ("inspection", "payment", "estimate", "loss", "accident", "collision")}

# a whole id like INSP-001-A. the lookarounds stop WO-001 matching inside WO-001-B
REFERENCE_ID = re.compile(r"(?<![A-Za-z0-9-])[A-Z]{2,}-\d+(?:-[A-Z0-9]+)*(?![A-Za-z0-9-])")

# an id says which record, these say which moment of it the anchor means
ROLE_WORDS = {
    "start": {"start", "starts", "started", "starting", "begin", "begins", "began", "commence", "commenced"},
    "completion": {"complete", "completed", "completion", "finish", "finished"},
}


class DiscoveryStatus(str, Enum):
    SINGLE_MATCH = "single_match"  # still only a proposal, it may be the wrong occurrence
    SINGLE_MATCH_WITH_EXCLUSIONS = "single_match_with_exclusions"
    AMBIGUOUS = "ambiguous"
    NO_MATCH = "no_match"
    UNSUPPORTED_ANCHOR = "unsupported_anchor"
    REFERENCE_NOT_IN_SOURCE = "reference_not_in_source"
    REFERENCE_ROLE_UNCONFIRMED = "reference_role_unconfirmed"


class AnchorMatch(BaseModel):
    anchor_index: int
    artifact_id: str
    event_date: date
    reason: str
    match_method: str = "event_type"
    matched_reference: str | None = None


class ExcludedAnchor(BaseModel):
    anchor_index: int
    artifact_id: str
    reason: str


class AnchorDiscovery(BaseModel):
    dependent_index: int
    dependent_artifact_id: str
    anchor_text: str
    status: DiscoveryStatus
    matches: list[AnchorMatch]
    excluded: list[ExcludedAnchor]  # same kind of event or id, but couldn't be used as an anchor
    reason: str | None = None


def anchor_event_type(anchor_text: str) -> EventType | None:
    phrase = " ".join(anchor_text.lower().split()).strip(".,;:")
    if phrase.startswith("the "):
        phrase = phrase[len("the "):]
    return ANCHOR_PHRASES.get(phrase)


def needs_an_anchor(candidate: AssemblyCandidate) -> bool:
    return not candidate.resolved_date.resolved and dependent_problem(candidate) is None


def discovery_status(matches: list[AnchorMatch], excluded: list[ExcludedAnchor]) -> DiscoveryStatus:
    if len(matches) > 1:
        return DiscoveryStatus.AMBIGUOUS

    if len(matches) == 0:
        return DiscoveryStatus.NO_MATCH

    if excluded:
        return DiscoveryStatus.SINGLE_MATCH_WITH_EXCLUSIONS

    return DiscoveryStatus.SINGLE_MATCH


def reference_ids(text: str) -> set[str]:
    return set(REFERENCE_ID.findall(text))


def words_in(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


def anchor_role(anchor_words: set[str]) -> str | None:
    roles = [role for role, words in ROLE_WORDS.items() if anchor_words & words]
    if len(roles) == 1:
        return roles[0]
    return None


def anchor_named_type(anchor_words: set[str]) -> EventType | None:
    types = {REFERENCE_TYPE_WORDS[word] for word in anchor_words if word in REFERENCE_TYPE_WORDS}
    if len(types) == 1:
        return types.pop()
    return None


def role_problem(candidate: AssemblyCandidate, wanted_type: EventType | None, wanted_role: str | None) -> str | None:
    if wanted_type is not None and candidate.event.event_type != wanted_type:
        return f"it mentions the reference but is a {candidate.event.event_type.value} event"

    if wanted_role is not None and not words_in(candidate.event.excerpt) & ROLE_WORDS[wanted_role]:
        return f"it mentions the reference but its excerpt doesn't describe the {wanted_role}"

    return None


def reference_method(wanted_type: EventType | None, wanted_role: str | None, from_excerpt: bool = False) -> str:
    if from_excerpt:
        return "reference_id_from_excerpt_and_role_wording"
    if wanted_role is not None:
        return "reference_id_and_role_wording"
    if wanted_type is not None:
        return "reference_id_and_event_type"
    return "reference_id_only"


def discover_by_reference(dependent_index: int, candidates: list[AssemblyCandidate], refs: set[str],
                          from_excerpt: bool = False) -> AnchorDiscovery:
    """from_excerpt: the anchor names no id ("the start date recorded on the work order"), so the
    one id in the dependent event's own excerpt stands in for it; the anchor must name a role."""
    dependent = candidates[dependent_index]
    anchor_text = dependent.event.relative.anchor

    def result(status, matches=(), excluded=(), reason=None):
        return AnchorDiscovery(
            dependent_index=dependent_index,
            dependent_artifact_id=dependent.artifact_id,
            anchor_text=anchor_text,
            status=status,
            matches=list(matches),
            excluded=list(excluded),
            reason=reason,
        )

    if len(refs) > 1:
        return result(DiscoveryStatus.UNSUPPORTED_ANCHOR, reason="the anchor names more than one reference id")

    reference = next(iter(refs))
    evidence = dependent.grounding.evidence

    # the model wrote the anchor text, so the id has to be in text we actually found in the document
    if evidence is None or reference not in reference_ids(evidence.excerpt):
        return result(
            DiscoveryStatus.REFERENCE_NOT_IN_SOURCE,
            reason=f"{reference} isn't in the dependent event's grounded excerpt",
        )

    anchor_words = words_in(REFERENCE_ID.sub(" ", anchor_text))
    wanted_role = anchor_role(anchor_words)
    wanted_type = anchor_named_type(anchor_words)
    method = reference_method(wanted_type, wanted_role, from_excerpt)
    matches = []
    excluded = []

    for index, candidate in enumerate(candidates):
        if index == dependent_index or reference not in reference_ids(candidate.event.excerpt):
            continue

        problem = anchor_problem(candidate)
        if candidate.artifact_id == dependent.artifact_id:
            problem = "it is in the same document as the dependent event"
        if problem is None:
            problem = role_problem(candidate, wanted_type, wanted_role)

        if problem:
            excluded.append(ExcludedAnchor(anchor_index=index, artifact_id=candidate.artifact_id, reason=problem))
        else:
            matches.append(AnchorMatch(
                anchor_index=index,
                artifact_id=candidate.artifact_id,
                event_date=candidate.resolved_date.event_date,
                reason=(f"its grounded excerpt contains {reference}, the id in the dependent event's excerpt"
                        if from_excerpt else f"its grounded excerpt contains {reference}"),
                match_method=method,
                matched_reference=reference,
            ))

    if len(matches) == 1 and method == "reference_id_only":
        return result(
            DiscoveryStatus.REFERENCE_ROLE_UNCONFIRMED, matches, excluded,
            reason="the anchor names the reference but not which event of it",
        )

    return result(discovery_status(matches, excluded), matches, excluded)


def id_from_excerpt(dependent: AssemblyCandidate) -> set[str]:
    """The id an anchor like "the start date recorded on the work order" means, or nothing.

    Prompt v4 leaves the id out of the anchor ("WO-001-B" in v3); the excerpt still names it. Used
    only when the excerpt names exactly one id and the anchor says which moment (start or
    completion), so the match is the same record's other step, never just any event with the id.
    """
    evidence = dependent.grounding.evidence
    if evidence is None or anchor_role(words_in(dependent.event.relative.anchor)) is None:
        return set()
    refs = reference_ids(evidence.excerpt)
    return refs if len(refs) == 1 else set()


def discover_for_dependent(dependent_index: int, candidates: list[AssemblyCandidate]) -> AnchorDiscovery:
    dependent = candidates[dependent_index]
    anchor_text = dependent.event.relative.anchor

    # an id is more specific than a type, so never fall back to type matching when one is there
    refs = reference_ids(anchor_text)
    if refs:
        return discover_by_reference(dependent_index, candidates, refs)

    wanted_type = anchor_event_type(anchor_text)
    excerpt_refs = id_from_excerpt(dependent) if wanted_type is None else set()
    if excerpt_refs:
        return discover_by_reference(dependent_index, candidates, excerpt_refs, from_excerpt=True)
    matches = []
    excluded = []

    if wanted_type is not None:
        for index, candidate in enumerate(candidates):
            if index == dependent_index or candidate.event.event_type != wanted_type:
                continue

            problem = anchor_problem(candidate)
            if candidate.artifact_id == dependent.artifact_id:
                problem = "it is in the same document as the dependent event"

            if problem:
                excluded.append(ExcludedAnchor(anchor_index=index, artifact_id=candidate.artifact_id, reason=problem))
            else:
                matches.append(AnchorMatch(
                    anchor_index=index,
                    artifact_id=candidate.artifact_id,
                    event_date=candidate.resolved_date.event_date,
                    reason=f"event type {wanted_type.value} matches the description {anchor_text!r}",
                ))

    if wanted_type is None:
        status = DiscoveryStatus.UNSUPPORTED_ANCHOR
    else:
        status = discovery_status(matches, excluded)

    return AnchorDiscovery(
        dependent_index=dependent_index,
        dependent_artifact_id=dependent.artifact_id,
        anchor_text=anchor_text,
        status=status,
        matches=matches,
        excluded=excluded,
    )


def discover_anchors(candidates: list[AssemblyCandidate]) -> list[AnchorDiscovery]:
    discoveries = []

    for index, candidate in enumerate(candidates):
        if needs_an_anchor(candidate):
            discoveries.append(discover_for_dependent(index, candidates))

    return discoveries
