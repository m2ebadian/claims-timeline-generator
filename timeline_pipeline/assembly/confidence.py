from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

from timeline_pipeline.assembly.candidates import AssemblyCandidate
from timeline_pipeline.assembly.grounding import GroundingStatus
from timeline_pipeline.assembly.merging import MergedCandidates
from timeline_pipeline.schema import DateBasis, DatePrecision

# All of these are provisional judgment calls for the demo, not measured probabilities.
UNIQUE_GROUNDING_CAP = 0.80
AMBIGUOUS_GROUNDING_CAP = 0.55
UNMATCHED_GROUNDING_CAP = 0.20
INVALID_GROUNDING_CAP = 0.10

EXPLICIT_DATE_CAP = 0.80
RELATIVE_DATE_CAP = 0.65
REFERENCED_DATE_CAP = 0.60
CROSS_ARTIFACT_DATE_CAP = 0.50
INFERRED_DATE_CAP = 0.40
UNKNOWN_BASIS_DATE_CAP = 0.40
UNRESOLVED_DATE_CAP = 0.40

DAY_PRECISION_CAP = 0.80
MONTH_PRECISION_CAP = 0.65
YEAR_PRECISION_CAP = 0.55
UNKNOWN_PRECISION_CAP = 0.40

MISSING_ARTIFACT_DATE_PENALTY = 0.05
# the text gave no year and the document's year put the event in the future, so the year before was used
GUESSED_YEAR_CAP = 0.50

# the score gets no credit for any of these
NOT_CHECKED = (
    "whether the excerpt supports the summary",
    "whether the excerpt or date_text supports the date",
    "contradictions between documents",
    "whether sources are independent or copied",
)


class ReasonCode(str, Enum):
    GROUNDING_UNIQUE = "grounding_unique"
    GROUNDING_AMBIGUOUS = "grounding_ambiguous"
    GROUNDING_UNMATCHED = "grounding_unmatched"
    GROUNDING_INVALID = "grounding_invalid"
    DATE_EXPLICIT = "date_explicit"
    DATE_RELATIVE = "date_relative"
    DATE_REFERENCED = "date_referenced"
    DATE_CROSS_ARTIFACT = "date_cross_artifact"
    DATE_INFERRED = "date_inferred"
    DATE_UNKNOWN_BASIS = "date_unknown_basis"
    DATE_UNRESOLVED = "date_unresolved"
    PRECISION_DAY = "precision_day"
    PRECISION_MONTH = "precision_month"
    PRECISION_YEAR = "precision_year"
    PRECISION_UNKNOWN = "precision_unknown"
    MISSING_ARTIFACT_DATE = "missing_artifact_date"
    DATE_YEAR_GUESSED = "date_year_guessed"


GROUNDING_RULES = {
    GroundingStatus.MATCHED: (ReasonCode.GROUNDING_UNIQUE, UNIQUE_GROUNDING_CAP),
    GroundingStatus.AMBIGUOUS: (ReasonCode.GROUNDING_AMBIGUOUS, AMBIGUOUS_GROUNDING_CAP),
    GroundingStatus.UNMATCHED: (ReasonCode.GROUNDING_UNMATCHED, UNMATCHED_GROUNDING_CAP),
    GroundingStatus.INVALID: (ReasonCode.GROUNDING_INVALID, INVALID_GROUNDING_CAP),
}

DATE_BASIS_RULES = {
    DateBasis.EXPLICIT: (ReasonCode.DATE_EXPLICIT, EXPLICIT_DATE_CAP),
    DateBasis.RELATIVE: (ReasonCode.DATE_RELATIVE, RELATIVE_DATE_CAP),
    DateBasis.REFERENCED: (ReasonCode.DATE_REFERENCED, REFERENCED_DATE_CAP),
    DateBasis.CROSS_ARTIFACT: (ReasonCode.DATE_CROSS_ARTIFACT, CROSS_ARTIFACT_DATE_CAP),
    DateBasis.INFERRED: (ReasonCode.DATE_INFERRED, INFERRED_DATE_CAP),
    DateBasis.UNKNOWN: (ReasonCode.DATE_UNKNOWN_BASIS, UNKNOWN_BASIS_DATE_CAP),
}

PRECISION_RULES = {
    DatePrecision.DAY: (ReasonCode.PRECISION_DAY, DAY_PRECISION_CAP),
    DatePrecision.MONTH: (ReasonCode.PRECISION_MONTH, MONTH_PRECISION_CAP),
    DatePrecision.YEAR: (ReasonCode.PRECISION_YEAR, YEAR_PRECISION_CAP),
    DatePrecision.UNKNOWN: (ReasonCode.PRECISION_UNKNOWN, UNKNOWN_PRECISION_CAP),
}


class ScoreReason(BaseModel):
    code: ReasonCode
    effect: Literal["cap", "penalty"]
    value: float


class CandidateScore(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    reasons: list[ScoreReason]


class ScoredCandidate(BaseModel):
    candidate_index: int  # position in MergeResult.candidates
    artifact_id: str
    score: float = Field(ge=0.0, le=1.0)
    reasons: list[ScoreReason]


class MergedScore(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    members: list[ScoredCandidate]
    determining_candidate_indexes: list[int]  # every member tied for the lowest score


def make_cap(rule: tuple[ReasonCode, float]) -> ScoreReason:
    return ScoreReason(code=rule[0], effect="cap", value=rule[1])


def date_reasons(candidate: AssemblyCandidate) -> list[ScoreReason]:
    resolved_date = candidate.resolved_date

    if not resolved_date.resolved or resolved_date.event_date is None:
        return [make_cap((ReasonCode.DATE_UNRESOLVED, UNRESOLVED_DATE_CAP))]

    reasons = [
        make_cap(DATE_BASIS_RULES[resolved_date.date_basis]),
        make_cap(PRECISION_RULES[resolved_date.date_precision]),
    ]

    if resolved_date.year_guessed:
        reasons.append(make_cap((ReasonCode.DATE_YEAR_GUESSED, GUESSED_YEAR_CAP)))

    # an unresolved date is already capped, so it doesn't lose points for this too
    if candidate.artifact_date is None:
        reasons.append(ScoreReason(
            code=ReasonCode.MISSING_ARTIFACT_DATE,
            effect="penalty",
            value=MISSING_ARTIFACT_DATE_PENALTY,
        ))

    return reasons


def score_from_reasons(reasons: list[ScoreReason]) -> float:
    score = min(reason.value for reason in reasons if reason.effect == "cap")

    for reason in reasons:
        if reason.effect == "penalty":
            score -= reason.value

    return round(min(1.0, max(0.0, score)), 2)


def score_candidate(candidate: AssemblyCandidate) -> CandidateScore:
    reasons = [make_cap(GROUNDING_RULES[candidate.grounding.status])]
    reasons.extend(date_reasons(candidate))
    return CandidateScore(score=score_from_reasons(reasons), reasons=reasons)


def make_scored_candidate(index: int, candidate: AssemblyCandidate) -> ScoredCandidate:
    candidate_score = score_candidate(candidate)
    return ScoredCandidate(
        candidate_index=index,
        artifact_id=candidate.artifact_id,
        score=candidate_score.score,
        reasons=candidate_score.reasons,
    )


def score_merged(group: MergedCandidates) -> MergedScore:
    # lowest member and no bonus, more copies of a document shouldn't raise the score
    members = []
    for index, candidate in zip(group.candidate_indexes, group.candidates):
        members.append(make_scored_candidate(index, candidate))

    lowest = min(member.score for member in members)

    determining = []
    for member in members:
        if member.score == lowest:
            determining.append(member.candidate_index)

    return MergedScore(score=lowest, members=members, determining_candidate_indexes=determining)
