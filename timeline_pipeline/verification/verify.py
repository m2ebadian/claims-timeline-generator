# SG-5: check doubtful events against passages retrieved from the case.
#
# 1. pick the doubtful events: a contradiction, an excerpt not found in its document, or a
#    confidence below the threshold
# 2. search the case for each one (summary + date wording + excerpt), top k passages
# 3. ask the model, with only those passages, whether they support the event
#    (supported / corrected / unsupported), citing a chunk id and a verbatim excerpt
# 4. check that answer in code: the excerpt has to be in the cited passage, or the answer
#    counts as unsupported, so the verifier can't make up support
# 5. apply it, deleting nothing:
#      supported   -> unverified flag removed, the passage added as evidence, confidence up
#      corrected   -> the new value is used, the old one kept in `conflicts` (+ contradiction)
#      unsupported -> unverified kept, confidence down
# A search or model error leaves the event as it was and is listed in the report.

from typing import Callable, Literal

from pydantic import BaseModel

from timeline_pipeline import config
from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import ExtractionError, LLMClient
from timeline_pipeline.extraction.extract import ExtractionFailed, parse_model_output
from timeline_pipeline.extraction.prompt import load_prompt_text
from timeline_pipeline.schema import (
    Case,
    Conflict,
    DateBasis,
    DatePrecision,
    Evidence,
    Flag,
    TimelineEvent,
    VerificationVerdict,
    VerifierAnswer,
)

SCHEMA_NAME = "verifier_answer"
SUPPORTED_BONUS = 0.1
SUPPORTED_CAP = 0.9
UNSUPPORTED_PENALTY = 0.2
CONFIDENCE_FLOOR = 0.05

Search = Callable[[str, int], list]  # (query, top_k) -> SearchHit list for this case only

NOTE = (
    "Doubtful events (contradiction, excerpt not found, or confidence below the threshold) were "
    "checked by a second model call that saw only passages retrieved from this case. An answer "
    "only counts when its excerpt is found in the passage it cites. Nothing was deleted: "
    "corrections keep the old value in conflicts, unsupported events keep the unverified flag."
)


class Passage(BaseModel):
    chunk_id: str
    artifact_id: str
    char_start: int
    char_end: int
    score: float
    rerank_score: float | None = None  # set when the reranker chose this passage


class VerificationEntry(BaseModel):
    event_id: str
    reasons: list[str]  # why the event was picked
    query: str
    passages: list[Passage] = []
    status: Literal["checked", "failed"]
    verdict: VerificationVerdict | None = None  # after the code check
    model_verdict: VerificationVerdict | None = None  # what the model said
    answer_checked: bool = False  # the model's excerpt was found in the passage it cited
    cached: bool = False
    reranked: bool = False  # the reranker picked the passages (False: plain search order)
    rerank_error: str | None = None  # the reranker failed, so plain search order was used
    changes: list[str] = []
    reason: str | None = None  # the model's one-sentence reason
    error: str | None = None


class VerificationReport(BaseModel):
    prompt_version: str
    below_confidence: float
    top_k: int
    rerank_model: str | None = None  # None: no reranker
    rerank_candidates: int | None = None  # passages searched before reranking down to top_k
    merged_after_verification: list["MergedCopy"] = []  # newly dated copies joined to their dated original
    events_checked: int
    supported: int
    corrected: int
    unsupported: int
    failed: int
    entries: list[VerificationEntry]
    note: str = NOTE


def doubt_reasons(event: TimelineEvent, below: float) -> list[str]:
    reasons = []
    if Flag.CONTRADICTION in event.flags or event.conflicts:
        reasons.append("contradiction")
    if Flag.UNGROUNDED in event.flags:
        reasons.append("ungrounded")
    if event.confidence < below:
        reasons.append(f"confidence {event.confidence:.2f} < {below:.2f}")
    return reasons


def build_query(event: TimelineEvent) -> str:
    parts = [event.summary, event.date_text or "", event.source_excerpt or ""]
    return " ".join(part.strip() for part in parts if part and part.strip())


def describe_event(event: TimelineEvent) -> str:
    return "\n".join([
        f"type: {event.event_type.value}",
        f"date: {event.event_date.isoformat() if event.event_date else 'unknown'}",
        f"date wording: {event.date_text or 'none'}",
        f"amounts: {', '.join(event.amounts) if event.amounts else 'none'}",
        f"summary: {event.summary}",
        f"original excerpt: {event.source_excerpt or 'none'}",
    ])


def build_messages(event: TimelineEvent, hits: list, case: Case,
                   version: str = config.VERIFY_PROMPT_VERSION, sort: bool = False) -> list[dict[str, str]]:
    """sort=True puts the passages in chunk-id order: the cache key, which must not depend on search order."""
    names = {artifact.artifact_id: artifact.filename for artifact in case.artifacts}
    if sort:
        hits = sorted(hits, key=lambda hit: hit.chunk_id)
    blocks = [f"[{hit.chunk_id}] {names.get(hit.artifact_id, hit.artifact_id)}\n{hit.text}" for hit in hits]
    user = ("EVENT\n" + describe_event(event) + "\n\nPASSAGES\n\n" + "\n\n".join(blocks)
            + "\n\nReturn the VerifierAnswer JSON.")
    return [{"role": "system", "content": load_prompt_text(version)}, {"role": "user", "content": user}]


def ask_verifier(messages: list[dict[str, str]], client: LLMClient, cache: ExtractionCache | None,
                 version: str = config.VERIFY_PROMPT_VERSION,
                 key_messages: list[dict[str, str]] | None = None) -> tuple[VerifierAnswer, bool]:
    """Returns (answer, came from the cache). Retries once with the validation error, like extraction.

    key_messages: the same prompt with the passages in a fixed order (build_messages(sort=True)). The
    answer is stored under that key, so a change in Pinecone's result order still hits the cache. The
    key of `messages` as sent is looked up too, so answers cached before this change still count."""
    schema = VerifierAnswer.model_json_schema()
    key = None
    if cache is not None:
        lookups = cache.keys(
            messages, key_messages,
            schema=schema, schema_name=SCHEMA_NAME,
            model=getattr(client, "model", "unknown"),
            prompt_version=version,
            temperature=getattr(client, "temperature", config.EXTRACTION_TEMPERATURE),
            max_tokens=getattr(client, "max_tokens", config.MAX_OUTPUT_TOKENS))
        key = lookups[0]
        for lookup in lookups:
            cached = cache.get(lookup)
            if cached is None:
                continue
            try:
                return parse_model_output(cached.content, VerifierAnswer), True
            except ExtractionFailed:
                pass

    last_error = None
    for attempt in (1, 2):
        response = client.complete(messages, schema, SCHEMA_NAME)
        try:
            answer = parse_model_output(response.content, VerifierAnswer)
        except ExtractionFailed as exc:
            last_error = exc
            messages = messages + [
                {"role": "assistant", "content": response.content},
                {"role": "user", "content": f"That output failed validation: {exc}. Return corrected "
                                            "VerifierAnswer JSON only."},
            ]
            continue
        if cache is not None and key is not None:
            cache.put(key, response, version)
        return answer, False
    raise ExtractionFailed(f"verifier output failed validation after 2 attempts: {last_error}")


def find_evidence(answer: VerifierAnswer, hits: list, case: Case) -> Evidence | None:
    """The cited passage's text has to contain the excerpt exactly, and the case text has to match."""
    if not answer.chunk_id or not answer.excerpt or not answer.excerpt.strip():
        return None
    hit = next((h for h in hits if h.chunk_id == answer.chunk_id), None)
    if hit is None:
        return None
    position = hit.text.find(answer.excerpt)
    if position == -1:
        return None
    artifact = next((a for a in case.artifacts if a.artifact_id == hit.artifact_id), None)
    if artifact is None:
        return None
    start = hit.char_start + position
    end = start + len(answer.excerpt)
    if artifact.text[start:end] != answer.excerpt:
        return None
    return Evidence(artifact_id=artifact.artifact_id, excerpt=answer.excerpt,
                    page=artifact.page_for_offset(start), char_start=start, char_end=end)


def ordered(flags: set[Flag]) -> list[Flag]:
    return [flag for flag in Flag if flag in flags]


def add_evidence(event: TimelineEvent, evidence: Evidence) -> list[Evidence]:
    return list(event.evidence) + ([evidence] if evidence not in event.evidence else [])


MISSING = {"unknown", "none"}  # old values meaning "the event had none", see corrections()


def corrections(event: TimelineEvent, answer: VerifierAnswer) -> list[tuple[str, str, str]]:
    """(attribute, old value, new value) for each field the answer changes."""
    found = []
    if answer.corrected_event_date and answer.corrected_event_date != event.event_date:
        old = event.event_date.isoformat() if event.event_date else "unknown"
        found.append(("event_date", old, answer.corrected_event_date.isoformat()))
    if answer.corrected_amounts and set(answer.corrected_amounts) != set(event.amounts or []):
        found.append(("amounts", ", ".join(event.amounts or []) or "none", ", ".join(answer.corrected_amounts)))
    if answer.corrected_event_type and answer.corrected_event_type != event.event_type:
        found.append(("event_type", event.event_type.value, answer.corrected_event_type.value))
    return found


def apply_answer(event: TimelineEvent, verdict: VerificationVerdict, answer: VerifierAnswer,
                 evidence: Evidence | None) -> tuple[TimelineEvent, list[str]]:
    flags = set(event.flags)

    if verdict == VerificationVerdict.UNSUPPORTED or evidence is None:
        flags.add(Flag.UNVERIFIED)
        confidence = max(CONFIDENCE_FLOOR, round(event.confidence - UNSUPPORTED_PENALTY, 2))
        return event.model_copy(update={"flags": ordered(flags), "confidence": confidence}), [
            f"confidence {event.confidence:.2f} -> {confidence:.2f}"]

    changes = corrections(event, answer) if verdict == VerificationVerdict.CORRECTED else []
    update = {"evidence": add_evidence(event, evidence)}
    flags.discard(Flag.UNVERIFIED)

    if not changes:  # supported, or "corrected" with nothing actually different
        confidence = max(event.confidence, min(SUPPORTED_CAP, round(event.confidence + SUPPORTED_BONUS, 2)))
        update.update(flags=ordered(flags), confidence=confidence)
        return event.model_copy(update=update), [
            "unverified flag removed", "passage added as evidence", f"confidence {event.confidence:.2f} -> {confidence:.2f}"]

    conflicts = list(event.conflicts)
    log = ["unverified flag removed", "passage added as evidence"]
    disagreed = False
    for attribute, old, new in changes:
        if old in MISSING:  # the event had no value: the passage fills it in, nothing contradicts
            log.append(f"{attribute}: filled in as {new} from the passage (was missing)")
            continue
        disagreed = True
        conflicts.append(Conflict(attribute=attribute, values=[old, new],
                                  artifact_ids=sorted({event.source, evidence.artifact_id})))
        log.append(f"{attribute}: {old} -> {new} (old value kept in conflicts)")
    if answer.corrected_event_date and any(c[0] == "event_date" for c in changes):
        update.update(event_date=answer.corrected_event_date, date_precision=DatePrecision.DAY,
                      date_basis=DateBasis.EXPLICIT if evidence.artifact_id == event.source else DateBasis.CROSS_ARTIFACT)
        flags.discard(Flag.UNDATED)
    if answer.corrected_amounts and any(c[0] == "amounts" for c in changes):
        update["amounts"] = list(answer.corrected_amounts)
    if answer.corrected_event_type and any(c[0] == "event_type" for c in changes):
        update["event_type"] = answer.corrected_event_type
    if disagreed:
        flags.add(Flag.CONTRADICTION)
    else:  # every change filled in a missing value: the passage supports the event, so it gets the same bonus
        confidence = max(event.confidence, min(SUPPORTED_CAP, round(event.confidence + SUPPORTED_BONUS, 2)))
        update["confidence"] = confidence
        log.append(f"confidence {event.confidence:.2f} -> {confidence:.2f}")
    update.update(flags=ordered(flags), conflicts=conflicts)
    return event.model_copy(update=update), log


class MergedCopy(BaseModel):
    event_id: str  # the already-dated event that was kept
    merged_event_id: str  # the copy verification had just dated
    event_date: str


VerificationReport.model_rebuild()  # it refers to MergedCopy, defined after it


def merge_dated_copies(events: list[TimelineEvent],
                       dated_ids: set[str]) -> tuple[list[TimelineEvent], list[MergedCopy]]:
    """Second merge, after verification: an event whose date verification filled in is often a copy
    of an event another document already dates ("Inspection INSP-001-A took place" next to
    "Inspection INSP-001-A was performed on January 16"). It joins that event when exactly one
    event has the same type and day, a different source document, compatible amounts and no
    contradiction. The dated event is kept and gets the copy's evidence. Nothing else changes."""
    from timeline_pipeline.assembly.restatements import amounts_fit

    by_id = {event.event_id: event for event in events}
    removed, merges = set(), []
    for copy_id in sorted(dated_ids):
        copy = by_id.get(copy_id)
        if copy is None or copy_id in removed or Flag.CONTRADICTION in copy.flags:
            continue
        partners = [e for e in events if e.event_id != copy_id and e.event_id not in removed
                    and e.event_id not in dated_ids and e.event_type == copy.event_type
                    and e.event_date == copy.event_date and e.date_precision == DatePrecision.DAY
                    and e.source != copy.source and Flag.CONTRADICTION not in e.flags
                    and amounts_fit(e.amounts, copy.amounts)]
        if len(partners) != 1:
            continue
        kept = partners[0]
        evidence = list(kept.evidence) + [item for item in copy.evidence if item not in kept.evidence]
        flags = (set(kept.flags) | set(copy.flags) | {Flag.MERGED_DUPLICATE}) - {Flag.UNDATED}
        if Flag.UNVERIFIED not in kept.flags or Flag.UNVERIFIED not in copy.flags:
            flags.discard(Flag.UNVERIFIED)  # one of the two was checked against the documents
        lists = [a for a in (kept.amounts, copy.amounts) if a]
        by_id[kept.event_id] = kept.model_copy(update={
            "evidence": evidence, "flags": ordered(flags),
            "amounts": max(lists, key=len) if lists else kept.amounts,
            "confidence": max(kept.confidence, copy.confidence),
        })
        removed.add(copy_id)
        merges.append(MergedCopy(event_id=kept.event_id, merged_event_id=copy_id,
                                 event_date=kept.event_date.isoformat()))
    return [by_id[e.event_id] for e in events if e.event_id not in removed], merges


def rerank_hits(query: str, hits: list, reranker, keep: int) -> tuple[list, list[float]]:
    results = reranker.rerank(query, [hit.text for hit in hits], keep)
    return [hits[r.index] for r in results], [r.score for r in results]


def verify_events(case: Case, events: list[TimelineEvent], search: Search, client: LLMClient,
                  cache: ExtractionCache | None = None, below: float = config.VERIFY_BELOW_CONFIDENCE,
                  top_k: int = config.VERIFY_TOP_K, version: str = config.VERIFY_PROMPT_VERSION,
                  reranker=None, candidates: int = config.VERIFY_RERANK_CANDIDATES,
                  ) -> tuple[list[TimelineEvent], VerificationReport]:
    """Returns the events (same order, doubtful ones updated) and what happened to each checked one.

    reranker (optional): search `candidates` passages, then keep the reranker's best `top_k`."""
    from timeline_pipeline.retrieval.search import verify_hit

    result = list(events)
    entries = []

    for index, event in enumerate(events):
        reasons = doubt_reasons(event, below)
        if not reasons:
            continue
        query = build_query(event)
        entry = {"event_id": event.event_id, "reasons": reasons, "query": query}

        try:
            found = search(query, candidates if reranker else top_k)
        except Exception as exc:  # network / Pinecone: keep the event, report the failure
            entries.append(VerificationEntry(**entry, status="failed", error=f"search failed: {exc}"))
            continue
        # only passages that are still exactly this case's text reach the reranker, the model and the cache
        # key: Pinecone can hold chunks of a removed or excluded document, or of an older version of one
        hits = [hit for hit in found if verify_hit(hit, case)]
        if found and not hits:
            entries.append(VerificationEntry(**entry, status="failed", error=(
                f"search returned no usable passages ({len(found)} found, none match the case's current documents)")))
            continue
        rerank_scores = [None] * len(hits)
        if reranker is not None and hits:
            try:
                hits, rerank_scores = rerank_hits(query, hits, reranker, top_k)
                entry["reranked"] = True
            except Exception as exc:  # reranker down: carry on with plain search order
                hits, rerank_scores = hits[:top_k], [None] * min(top_k, len(hits))
                entry["rerank_error"] = str(exc)[:300]
        entry["passages"] = [Passage(chunk_id=h.chunk_id, artifact_id=h.artifact_id, char_start=h.char_start,
                                     char_end=h.char_end, score=round(h.score, 4),
                                     rerank_score=None if r is None else round(r, 4))
                             for h, r in zip(hits, rerank_scores)]
        if not hits:
            entries.append(VerificationEntry(**entry, status="failed", error="search returned no passages"))
            continue

        try:
            answer, cached = ask_verifier(build_messages(event, hits, case, version), client, cache, version,
                                          key_messages=build_messages(event, hits, case, version, sort=True))
        except ExtractionError as exc:
            entries.append(VerificationEntry(**entry, status="failed", error=str(exc)))
            continue

        evidence = None
        if answer.verdict != VerificationVerdict.UNSUPPORTED:
            evidence = find_evidence(answer, hits, case)
        verdict = answer.verdict if evidence is not None else VerificationVerdict.UNSUPPORTED
        if verdict == VerificationVerdict.CORRECTED and not corrections(event, answer):
            verdict = VerificationVerdict.SUPPORTED  # "corrected" to the values it already had
        updated, changes = apply_answer(event, verdict, answer, evidence)
        result[index] = updated
        entries.append(VerificationEntry(
            **entry, status="checked", verdict=verdict, model_verdict=answer.verdict,
            answer_checked=evidence is not None, cached=cached, changes=changes, reason=answer.reason,
        ))

    # second merge: events whose missing date was just filled in may be copies of a dated event
    dated = {e.event_id for e in entries if any(c.startswith("event_date: filled in") for c in e.changes)}
    result, merged_copies = merge_dated_copies(result, dated)

    checked = [e for e in entries if e.status == "checked"]
    report = VerificationReport(
        merged_after_verification=merged_copies,
        prompt_version=version, below_confidence=below, top_k=top_k, events_checked=len(checked),
        rerank_model=getattr(reranker, "model", None) if reranker is not None else None,
        rerank_candidates=candidates if reranker is not None else None,
        supported=sum(1 for e in checked if e.verdict == VerificationVerdict.SUPPORTED),
        corrected=sum(1 for e in checked if e.verdict == VerificationVerdict.CORRECTED),
        unsupported=sum(1 for e in checked if e.verdict == VerificationVerdict.UNSUPPORTED),
        failed=sum(1 for e in entries if e.status == "failed"), entries=entries,
    )
    return result, report
