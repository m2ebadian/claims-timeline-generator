"""SG-14: score the question box against a question key.

    uv run --env-file .env python -m eval.score_answers <key.json> [--answers saved.jsonl]

The key lists questions per case (format: eval/question_key_example.json). Without --answers,
each question is asked through Pinecone (one model call each, about $0.005, cached after the first
time) and the answers are saved to runs/eval/answers_<key name>.jsonl. With --answers, saved
answers are scored again for $0.

Each question ends in one of four outcomes:
  correct       answered, every expected phrase is in the answer or its quote, and the quote comes
                from one of the expected files (when the key lists any)
  wrong         answered, but not correctly; or answered a question the documents can't answer
  declined      not answered, and the key says the documents can't answer it (the right call)
  missed        not answered, but the key says the documents answer it
The number that matters most is `wrong`: an answer shown to a reviewer that isn't right.
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from pydantic import BaseModel

from timeline_pipeline.schema import stable_case_id

OUT_DIR = Path("runs/eval")
OUTCOMES = ("correct", "wrong", "declined", "missed")


class KeyQuestion(BaseModel):
    question: str
    answerable: bool = True
    answer_contains: list[str] = []  # phrases a correct answer must contain (any case, any spacing)
    source_files: list[str] = []  # file names an answer may quote from; empty = any


class KeyCase(BaseModel):
    batch_key: str
    case_key: str
    questions: list[KeyQuestion]

    @property
    def case_id(self) -> str:
        return stable_case_id(self.batch_key, self.case_key)


class QuestionKey(BaseModel):
    origin: str
    cases: list[KeyCase]


def normal(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def outcome(question: KeyQuestion, result: dict) -> str:
    if not result.get("answered"):
        return "missed" if question.answerable else "declined"
    if not question.answerable:
        return "wrong"
    said = normal(result.get("answer", "") + " " + ((result.get("evidence") or {}).get("excerpt") or ""))
    if not all(normal(phrase) in said for phrase in question.answer_contains):
        return "wrong"
    if question.source_files and result.get("filename") not in question.source_files:
        return "wrong"
    return "correct"


def score(key: QuestionKey, results: dict[tuple[str, str], dict]) -> dict:
    """results: (case_id, question) -> the saved QuestionResult as a dict."""
    counts, rows = Counter(), []
    for case in key.cases:
        for question in case.questions:
            result = results.get((case.case_id, question.question))
            if result is None:
                rows.append((case.case_key, question.question, "not asked", ""))
                continue
            found = outcome(question, result)
            counts[found] += 1
            rows.append((case.case_key, question.question, found, result.get("answer", "")))
    asked = sum(counts.values())
    return {"asked": asked, "counts": {o: counts[o] for o in OUTCOMES}, "rows": rows,
            "correct_rate": counts["correct"] / asked if asked else 0.0,
            "wrong_rate": counts["wrong"] / asked if asked else 0.0}


def ask_all(key: QuestionKey, out: Path) -> dict[tuple[str, str], dict]:
    from timeline_pipeline.extraction.cache import ExtractionCache
    from timeline_pipeline.extraction.client import OpenRouterClient
    from timeline_pipeline.run_case import default_case_store
    from timeline_pipeline.verification.answer import answer_question

    store, client, cache = default_case_store(), OpenRouterClient(), ExtractionCache()
    results = {}
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for case in key.cases:
            stored = store.load(case.case_id)
            search = lambda q, k, cid=case.case_id: store.search(cid, q, k)  # noqa: E731
            for question in case.questions:
                result = answer_question(stored, question.question, search, client, cache)
                row = {"case_id": case.case_id, **json.loads(result.model_dump_json())}
                f.write(json.dumps(row) + "\n")
                results[(case.case_id, question.question)] = row
    return results


def load_answers(path: Path) -> dict[tuple[str, str], dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {(row["case_id"], row["question"]): row for row in rows}


def report(name: str, scored: dict, cost: float | None) -> str:
    c = scored["counts"]
    lines = [f"# Question scores: {name}", "",
             f"{scored['asked']} questions: {c['correct']} correct, {c['wrong']} wrong, "
             f"{c['declined']} correctly declined, {c['missed']} missed. "
             f"Correct {scored['correct_rate']:.0%}, wrong {scored['wrong_rate']:.0%}.", ""]
    if cost is not None:
        lines += [f"Cost of the model calls: ${cost:.4f} (cached answers cost nothing).", ""]
    lines += ["| Case | Question | Outcome | Answer |", "|---|---|---|---|"]
    for case_key, question, found, answer in scored["rows"]:
        lines.append(f"| {case_key} | {question} | {found} | {answer.replace('|', '/')} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Score the question box against a question key.")
    parser.add_argument("key", type=Path, help="question key JSON")
    parser.add_argument("--answers", type=Path, help="saved answers (.jsonl) to score again, at no cost")
    args = parser.parse_args(argv)
    key = QuestionKey.model_validate_json(args.key.read_text(encoding="utf-8"))
    name = args.key.stem
    if args.answers:
        results = load_answers(args.answers)
    else:
        results = ask_all(key, OUT_DIR / f"answers_{name}.jsonl")
    costs = [r.get("cost_usd") for r in results.values()]
    cost = None if any(c is None for c in costs) else sum(costs)
    text = report(name, score(key, results), cost)
    out = OUT_DIR / f"questions_{name}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"saved to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
