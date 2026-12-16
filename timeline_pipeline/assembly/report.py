from typing import NamedTuple

from pydantic import BaseModel

from timeline_pipeline.assembly.anchor_discovery import AnchorDiscovery, DiscoveryStatus, discover_anchors
from timeline_pipeline.assembly.boilerplate import BOILERPLATE_NOTE, SetAsideEvent
from timeline_pipeline.assembly.conflicting import CONFLICT_NOTE, FoundContradiction
from timeline_pipeline.assembly.folding import FOLD_NOTE, FoldedEvent
from timeline_pipeline.assembly.restatements import RESTATEMENT_NOTE, MergedRestatement
from timeline_pipeline.assembly.rules import SANITY_NOTE, RuleFinding
from timeline_pipeline.assembly.unconfirmed import UNCONFIRMED_NOTE, AssignmentCheck
from timeline_pipeline.assembly.candidates import (
    AssemblyCandidate,
    build_case_candidates,
    check_extraction_run,
)
from timeline_pipeline.assembly.confidence import (
    NOT_CHECKED,
    MergedScore,
    ScoredCandidate,
    make_scored_candidate,
    score_merged,
)
from timeline_pipeline.assembly.contradictions import OccurrenceCheck, OccurrenceLink, check_linked_dates
from timeline_pipeline.assembly.cross_document import CandidateLink, LinkResolution, resolve_linked_dates
from timeline_pipeline.assembly.duplicates import DuplicateSignal
from timeline_pipeline.assembly.grounding import GroundingStatus
from timeline_pipeline.assembly.merging import MergeBlocker, MergeResult, decide_merges
from timeline_pipeline.extraction.extract import ExtractionRun
from timeline_pipeline.extraction.report import ArtifactExtractionResult, ExtractionStatus
from timeline_pipeline.schema import Artifact, Case, DateBasis


DATE_LINKS_NOTE = "Date links were supplied by the caller and were not automatically verified."
AUTO_LINKS_NOTE = (
    "Date links were applied automatically from anchor discoveries that found exactly one usable anchor "
    "(matching reference id or event type in another document). They are heuristics, not reviewed links; "
    "the dates they produce have date_basis cross_artifact."
)
OCCURRENCE_LINKS_NOTE = (
    "Occurrence links were supplied by the caller and are not verified event identity. "
    "A date conflict keeps both accounts and does not choose a correct date."
)
CONFIDENCE_CONFLICT_NOTE = "Confidence scores do not yet account for date conflicts."
ANCHOR_DISCOVERY_NOTE = (
    "Anchor discoveries are heuristic, unverified proposals from event-type or reference-id matching. "
    "They are for review only and never resolve a date."
)


class CandidateRef(BaseModel):
    candidate_index: int  # position in MergeResult.candidates
    artifact_id: str
    filename: str
    source_key: str | None
    summary: str
    excerpt: str


class ArtifactIssue(BaseModel):
    artifact_id: str
    filename: str
    source_key: str | None
    status: ExtractionStatus
    error: str | None


class MissingArtifactDate(BaseModel):
    artifact_id: str
    filename: str
    source_key: str | None


class GroundingProblem(BaseModel):
    candidate: CandidateRef
    status: GroundingStatus
    match_count: int


class UnresolvedDate(BaseModel):
    candidate: CandidateRef
    date_text: str | None
    date_basis: DateBasis
    reason: str | None


class MergeEntry(BaseModel):
    members: list[CandidateRef]
    confidence: MergedScore


class PossibleDuplicateEntry(BaseModel):
    first: CandidateRef
    second: CandidateRef
    signals: list[DuplicateSignal]
    blockers: list[MergeBlocker]


class EventCandidateLink(BaseModel):
    event_id: str
    primary_artifact_id: str
    candidate_indexes: list[int]  # look these up in candidate_scores and the other sections
    # anchors only explain how the date was worked out, they aren't more sources for this event
    anchor_candidate_indexes: list[int] = []


class AssemblyReport(BaseModel):
    case_id: str
    candidate_count: int
    separate_count: int
    artifact_issues: list[ArtifactIssue]
    missing_artifact_dates: list[MissingArtifactDate]
    grounding_problems: list[GroundingProblem]
    unresolved_dates: list[UnresolvedDate]
    merges: list[MergeEntry]
    possible_duplicates: list[PossibleDuplicateEntry]
    candidate_scores: list[ScoredCandidate]  # provisional, not probabilities
    confidence_not_checked: list[str]
    event_links: list[EventCandidateLink] = []  # filled once the events are built
    date_link_resolutions: list[LinkResolution] = []
    date_links_note: str = DATE_LINKS_NOTE
    anchor_discoveries: list[AnchorDiscovery] = []  # found before any date links are applied
    anchor_discovery_note: str = ANCHOR_DISCOVERY_NOTE
    occurrence_checks: list[OccurrenceCheck] = []
    occurrence_links_note: str = OCCURRENCE_LINKS_NOTE
    confidence_conflict_note: str = CONFIDENCE_CONFLICT_NOTE
    rule_findings: list[RuleFinding] = []  # type-sanity and gap rules, filled once events are built
    rule_findings_note: str = SANITY_NOTE
    # where date_link_resolutions came from: "none", "caller" (reviewed links), or "auto_single_match"
    date_links_source: str = "none"
    folded_undated: list[FoldedEvent] = []  # undated restatements folded into a dated event
    folded_undated_note: str = FOLD_NOTE
    merged_restatements: list[MergedRestatement] = []  # reworded duplicates from different documents
    merged_restatements_note: str = RESTATEMENT_NOTE
    set_aside_boilerplate: list[SetAsideEvent] = []  # repeated template sentences, not in the timeline
    set_aside_boilerplate_note: str = BOILERPLATE_NOTE
    found_contradictions: list[FoundContradiction] = []  # disagreeing accounts of one occurrence, merged
    found_contradictions_note: str = CONFLICT_NOTE
    unconfirmed_assignments: list[AssignmentCheck] = []  # assigned work a follow-up doubts, confirmed nowhere
    confirmed_assignments: list[AssignmentCheck] = []  # the same, kept from a finding by a confirmation
    unconfirmed_assignments_note: str = UNCONFIRMED_NOTE

    def grounding_count(self, status: GroundingStatus) -> int:
        count = 0
        for problem in self.grounding_problems:
            if problem.status == status:
                count += 1
        return count

    def summary(self) -> str:
        lines = [
            f"case {self.case_id}: {self.candidate_count} candidates, "
            f"{len(self.merges)} merges, {len(self.possible_duplicates)} possible duplicates, "
            f"{len(self.unresolved_dates)} unresolved dates, "
            f"{len(self.missing_artifact_dates)} missing artifact dates",
            f"  grounding: {self.grounding_count(GroundingStatus.UNMATCHED)} unmatched, "
            f"{self.grounding_count(GroundingStatus.AMBIGUOUS)} ambiguous, "
            f"{self.grounding_count(GroundingStatus.INVALID)} invalid",
        ]

        if self.rule_findings:
            lines.append(f"  rule findings (type sanity, gaps): {len(self.rule_findings)}")

        for check in self.unconfirmed_assignments:
            lines.append(f"  unconfirmed  {check.assignment_id}: {' '.join(check.activity)} ({check.step}), "
                         f"{len(check.unread_artifact_ids)} unread documents")

        if self.date_link_resolutions:
            lines.append(f"  caller-supplied date links, not verified: {len(self.date_link_resolutions)}")

        if self.occurrence_checks:
            lines.append(f"  caller-supplied occurrence links, not verified: {len(self.occurrence_checks)}")

        if self.anchor_discoveries:
            lines.append(f"  heuristic anchor discoveries, not used for dates: {len(self.anchor_discoveries)}")

        for issue in self.artifact_issues:
            lines.append(f"  {issue.status}  {issue.filename}: {issue.error}")

        for problem in self.grounding_problems:
            lines.append(f"  {problem.status.value}  {problem.candidate.filename}: {problem.candidate.summary}")

        for item in self.unresolved_dates:
            lines.append(f"  no date  {item.candidate.filename}: {item.reason}")

        for entry in self.possible_duplicates:
            blockers = ", ".join(blocker.value for blocker in entry.blockers)
            lines.append(
                f"  possible duplicate  {entry.first.filename} / {entry.second.filename}: {blockers}"
            )

        return "\n".join(lines)


class AssemblyRun(NamedTuple):
    report: AssemblyReport
    merge_result: MergeResult


def check_report_entry(result: ArtifactExtractionResult, extraction_run: ExtractionRun) -> None:
    extraction = extraction_run.extractions.get(result.artifact_id)

    if result.status in ("failed", "skipped"):
        if extraction is not None:
            raise ValueError(f"artifact {result.artifact_id} is {result.status} but has an extraction")
        return

    if extraction is None:
        raise ValueError(f"artifact {result.artifact_id} is {result.status} but has no extraction")

    if result.events != len(extraction.events):
        raise ValueError(
            f"artifact {result.artifact_id} reports {result.events} events "
            f"but its extraction has {len(extraction.events)}"
        )


def check_run_consistency(case: Case, extraction_run: ExtractionRun) -> None:
    check_extraction_run(case, extraction_run)

    case_ids = {artifact.artifact_id for artifact in case.artifacts}
    report_ids = set()

    for result in extraction_run.report.results:
        if result.artifact_id in report_ids:
            raise ValueError(f"artifact {result.artifact_id} is in the report twice")
        report_ids.add(result.artifact_id)

    if report_ids - case_ids:
        raise ValueError(f"report has artifacts not in the case: {sorted(report_ids - case_ids)}")

    if case_ids - report_ids:
        raise ValueError(f"report is missing artifacts: {sorted(case_ids - report_ids)}")

    for result in extraction_run.report.results:
        check_report_entry(result, extraction_run)


def make_ref(index: int, candidate: AssemblyCandidate, artifact: Artifact) -> CandidateRef:
    return CandidateRef(
        candidate_index=index,
        artifact_id=candidate.artifact_id,
        filename=artifact.filename,
        source_key=artifact.source_key,
        summary=candidate.event.summary,
        excerpt=candidate.event.excerpt,
    )


def find_artifact_issues(case: Case, extraction_run: ExtractionRun) -> list[ArtifactIssue]:
    results = {result.artifact_id: result for result in extraction_run.report.results}
    issues = []

    for artifact in case.artifacts:
        result = results[artifact.artifact_id]
        if result.status in ("failed", "skipped"):
            issues.append(ArtifactIssue(
                artifact_id=artifact.artifact_id,
                filename=artifact.filename,
                source_key=artifact.source_key,
                status=result.status,
                error=result.error,
            ))

    return issues


def find_missing_artifact_dates(case: Case, extraction_run: ExtractionRun) -> list[MissingArtifactDate]:
    missing = []

    for artifact in case.artifacts:
        extraction = extraction_run.extractions.get(artifact.artifact_id)
        if extraction is not None and extraction.artifact_date is None:
            missing.append(MissingArtifactDate(
                artifact_id=artifact.artifact_id,
                filename=artifact.filename,
                source_key=artifact.source_key,
            ))

    return missing


def build_report(case: Case, extraction_run: ExtractionRun, merge_result: MergeResult,
                 link_resolutions: tuple[LinkResolution, ...],
                 anchor_discoveries: list[AnchorDiscovery],
                 occurrence_checks: list[OccurrenceCheck]) -> AssemblyReport:
    artifacts = {artifact.artifact_id: artifact for artifact in case.artifacts}
    refs = []
    grounding_problems = []
    unresolved_dates = []

    for index, candidate in enumerate(merge_result.candidates):
        ref = make_ref(index, candidate, artifacts[candidate.artifact_id])
        refs.append(ref)

        if candidate.grounding.status != GroundingStatus.MATCHED:
            grounding_problems.append(GroundingProblem(
                candidate=ref,
                status=candidate.grounding.status,
                match_count=candidate.grounding.match_count,
            ))

        if not candidate.resolved_date.resolved:
            unresolved_dates.append(UnresolvedDate(
                candidate=ref,
                date_text=candidate.event.date_text,
                date_basis=candidate.resolved_date.date_basis,
                reason=candidate.resolved_date.reason,
            ))

    merges = []
    for group in merge_result.merged:
        merges.append(MergeEntry(
            members=[refs[index] for index in group.candidate_indexes],
            confidence=score_merged(group),
        ))

    possible_duplicates = []
    for item in merge_result.possible_duplicates:
        possible_duplicates.append(PossibleDuplicateEntry(
            first=refs[item.pair.first_index],
            second=refs[item.pair.second_index],
            signals=list(item.pair.signals),
            blockers=list(item.blockers),
        ))

    candidate_scores = []
    for index, candidate in enumerate(merge_result.candidates):
        candidate_scores.append(make_scored_candidate(index, candidate))

    return AssemblyReport(
        case_id=case.case_id,
        candidate_count=len(merge_result.candidates),
        separate_count=len(merge_result.separate_indexes),
        artifact_issues=find_artifact_issues(case, extraction_run),
        missing_artifact_dates=find_missing_artifact_dates(case, extraction_run),
        grounding_problems=grounding_problems,
        unresolved_dates=unresolved_dates,
        merges=merges,
        possible_duplicates=possible_duplicates,
        candidate_scores=candidate_scores,
        confidence_not_checked=list(NOT_CHECKED),
        date_link_resolutions=list(link_resolutions),
        anchor_discoveries=anchor_discoveries,
        occurrence_checks=occurrence_checks,
    )


AUTO_LINK_STATUSES = (DiscoveryStatus.SINGLE_MATCH, DiscoveryStatus.SINGLE_MATCH_WITH_EXCLUSIONS)


def auto_anchor_links(discoveries: list[AnchorDiscovery]) -> list[CandidateLink]:
    # only discoveries that found exactly one usable anchor; ambiguous, unsupported and
    # "reference named but not which event of it" are never applied
    return [
        CandidateLink(dependent_index=item.dependent_index, anchor_index=item.matches[0].anchor_index)
        for item in discoveries if item.status in AUTO_LINK_STATUSES and len(item.matches) == 1
    ]


def run_assembly(case: Case, extraction_run: ExtractionRun, links: list[CandidateLink] | None = None,
                 occurrence_links: list[OccurrenceLink] | None = None, auto_links: bool = False) -> AssemblyRun:
    # link indexes are positions in the case's candidates: case order, then extraction order.
    # auto_links: when the caller gives no links, apply discoveries that found exactly one anchor
    check_run_consistency(case, extraction_run)
    candidates = build_case_candidates(case, extraction_run)
    anchor_discoveries = discover_anchors(candidates)
    links_source = "caller" if links else "none"
    if links is None and auto_links:
        links = auto_anchor_links(anchor_discoveries)
        links_source = "auto_single_match" if links else "none"
    link_result = resolve_linked_dates(candidates, links or [])
    occurrence_checks = check_linked_dates(list(link_result.candidates), occurrence_links or [])
    # a conflicting pair can't merge: decide_merges needs both accounts on the same day
    merge_result = decide_merges(list(link_result.candidates))
    report = build_report(
        case, extraction_run, merge_result, link_result.resolutions, anchor_discoveries, occurrence_checks,
    )
    if links_source != "none":
        update = {"date_links_source": links_source}
        if links_source == "auto_single_match":
            update.update(date_links_note=AUTO_LINKS_NOTE, anchor_discovery_note=AUTO_LINKS_NOTE)
        report = report.model_copy(update=update)
    return AssemblyRun(report, merge_result)
