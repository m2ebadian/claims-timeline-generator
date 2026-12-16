# Issue #16: answer a reviewer's question about one case from passages searched in Pinecone.
# The same safeguards as verification (verify.py): the model sees only this case's passages, must
# cite one by chunk id and quote it word for word, and code checks the quote before it is shown.
# An answer whose quote isn't in the cited passage is shown as "not answered".

import hashlib
import time
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from timeline_pipeline import config
from timeline_pipeline.extraction.cache import ExtractionCache
from timeline_pipeline.extraction.client import LLMClient
from timeline_pipeline.extraction.extract import ExtractionFailed, parse_model_output
from timeline_pipeline.extraction.prompt import load_prompt_text
from timeline_pipeline.run_report import UsageMeter
from timeline_pipeline.schema import Case, Evidence
from timeline_pipeline.verification.verify import Search

ANSWER_PROMPT_VERSION = "answer_v1"
ANSWER_TOP_K = 8
SCHEMA_NAME = "case_answer"
MAX_QUESTION_CHARS = 500
NOT_ANSWERED = "The documents found don't answer this question."


class CaseAnswer(BaseModel):
    """What the model returns."""
    answered: bool
    answer: str = Field(description="one or two plain sentences")
    chunk_id: str | None = Field(default=None, description="id of the passage relied on; null when not answered")
    excerpt: str | None = Field(default=None, description="verbatim text from that passage; null when not answered")


class QuestionResult(BaseModel):
    """What the API returns: the answer, and the checked evidence when there is one."""
    question: str
    answered: bool
    answer: str
    evidence: Evidence | None = None
    filename: str | None = None
    model_said_answered: bool  # before the quote check
    passages: int
    cached: bool = False
    model: str | None = None
    cost_usd: float | None = 0.0  # this question's model calls; 0 when the answer came from the cache
    asked_at: datetime | None = None


def case_fingerprint(case: Case) -> str:
    """Changes whenever a document is added, removed or its text changes, so callers know when the
    Pinecone copy of the case is out of date and must be indexed again."""
    digest = hashlib.sha256()
    for artifact in sorted(case.artifacts, key=lambda a: a.artifact_id):
        digest.update(artifact.artifact_id.encode())
        digest.update(hashlib.sha256(artifact.text.encode()).digest())
    return digest.hexdigest()


def wait_until_indexed(load, case_id: str, fingerprint: str, attempts: int = 3, delay: float = 2.0,
                       sleeper=time.sleep) -> bool:
    """Right after a re-index, wait until Pinecone's copy of the case matches what was saved.

    Pinecone is eventually consistent, so a search straight after a save can miss new chunks. load is
    the case store's load (it already retries an incomplete read). Best effort: False when the copy
    still doesn't match after `attempts` reads, or a read fails; the question is answered anyway."""
    for attempt in range(1, attempts + 1):
        try:
            if case_fingerprint(load(case_id)) == fingerprint:
                return True
        except Exception:  # incomplete or failed read: try again
            pass
        if attempt < attempts:
            sleeper(delay)
    return False


def retry_when_empty(search: Search, attempts: int = 3, delay: float = 2.0, sleeper=time.sleep) -> Search:
    """A search that tries again when it finds nothing: use it right after a re-index only."""
    def run(query: str, top_k: int) -> list:
        for attempt in range(1, attempts + 1):
            hits = search(query, top_k)
            if hits or attempt == attempts:
                return hits
            sleeper(delay)
        return []
    return run


def build_messages(question: str, hits: list, case: Case,
                   version: str = ANSWER_PROMPT_VERSION, sort: bool = False) -> list[dict[str, str]]:
    """sort=True puts the passages in chunk-id order: the cache key, which must not depend on search order."""
    names = {a.artifact_id: a.filename for a in case.artifacts}
    if sort:
        hits = sorted(hits, key=lambda h: h.chunk_id)
    blocks = [f"[{h.chunk_id}] {names.get(h.artifact_id, h.artifact_id)}\n{h.text}" for h in hits]
    user = "QUESTION\n" + question + "\n\nPASSAGES\n\n" + "\n\n".join(blocks) + "\n\nReturn the CaseAnswer JSON."
    return [{"role": "system", "content": load_prompt_text(version)}, {"role": "user", "content": user}]


def ask_model(messages, client: LLMClient, cache: ExtractionCache | None,
              version: str = ANSWER_PROMPT_VERSION, key_messages=None) -> tuple[CaseAnswer, bool]:
    """(answer, came from the cache). One retry with the validation error, like extraction.

    key_messages: the same prompt with the passages in chunk-id order (build_messages(sort=True)). The
    answer is stored under that key, so a change in Pinecone's result order still hits the cache. The
    key of `messages` as sent is looked up too, so answers cached before this change still count."""
    schema = CaseAnswer.model_json_schema()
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
                return parse_model_output(cached.content, CaseAnswer), True
            except ExtractionFailed:
                pass
    last_error = None
    for _ in (1, 2):
        response = client.complete(messages, schema, SCHEMA_NAME)
        try:
            answer = parse_model_output(response.content, CaseAnswer)
        except ExtractionFailed as exc:
            last_error = exc
            messages = messages + [
                {"role": "assistant", "content": response.content},
                {"role": "user", "content": f"That output failed validation: {exc}. Return corrected CaseAnswer JSON only."},
            ]
            continue
        if cache is not None and key is not None:
            cache.put(key, response, version)
        return answer, False
    raise ExtractionFailed(f"answer failed validation after 2 attempts: {last_error}")


def checked_evidence(answer: CaseAnswer, hits: list, case: Case) -> Evidence | None:
    """The quote has to be in the cited passage, at the same place in the case text."""
    if not answer.answered or not answer.chunk_id or not (answer.excerpt or "").strip():
        return None
    hit = next((h for h in hits if h.chunk_id == answer.chunk_id), None)
    if hit is None:
        return None
    position = hit.text.find(answer.excerpt)
    artifact = next((a for a in case.artifacts if a.artifact_id == hit.artifact_id), None)
    if position == -1 or artifact is None:
        return None
    start = hit.char_start + position
    end = start + len(answer.excerpt)
    if artifact.text[start:end] != answer.excerpt:
        return None
    return Evidence(artifact_id=artifact.artifact_id, excerpt=answer.excerpt,
                    page=artifact.page_for_offset(start), char_start=start, char_end=end)


def answer_question(case: Case, question: str, search: Search, client: LLMClient,
                    cache: ExtractionCache | None = None, top_k: int = ANSWER_TOP_K) -> QuestionResult:
    question = question.strip()
    if not question:
        raise ValueError("ask a question first")
    if len(question) > MAX_QUESTION_CHARS:
        raise ValueError(f"the question is too long (max {MAX_QUESTION_CHARS} characters)")
    from timeline_pipeline.retrieval.search import verify_hit

    asked_at = datetime.now(timezone.utc)
    model = getattr(client, "model", None)
    # only passages that are still exactly this case's text reach the model and the cache key: Pinecone
    # can hold chunks of a removed or excluded document, or of an older version of one
    hits = [h for h in search(question, top_k) if verify_hit(h, case)]
    if not hits:
        return QuestionResult(question=question, answered=False, answer=NOT_ANSWERED, model_said_answered=False,
                              passages=0, model=model, asked_at=asked_at)
    meter = UsageMeter(client)
    answer, cached = ask_model(build_messages(question, hits, case), meter, cache,
                               key_messages=build_messages(question, hits, case, sort=True))
    evidence = checked_evidence(answer, hits, case)
    filename = next((a.filename for a in case.artifacts if evidence and a.artifact_id == evidence.artifact_id), None)
    return QuestionResult(
        question=question,
        answered=evidence is not None,
        answer=answer.answer if evidence is not None else NOT_ANSWERED,
        evidence=evidence, filename=filename, model_said_answered=answer.answered,
        passages=len(hits), cached=cached, model=model, cost_usd=meter.cost_usd, asked_at=asked_at,
    )
