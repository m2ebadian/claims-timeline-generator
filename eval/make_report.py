import argparse
import csv
from collections import defaultdict
from datetime import date
from pathlib import Path

from eval.metrics import metrics
from eval.score import load_events, score

REPO = Path(__file__).resolve().parents[1]
OUTPUT_DIR = REPO / "runs" / "eval"
COLUMNS = ["f1", "date_acc", "order_tau", "type_acc", "evidence_acc", "hallucination"]


def pct(x):
    return "-" if x is None else f"{x:.0%}"


def tau(x):
    return "-" if x is None else f"{x:.2f}"


def average(rows, field):
    values = [r[field] for r in rows if r[field] is not None]
    return sum(values) / len(values) if values else None


def find_replies(folder, prompt=None):
    replies = []
    if not folder.exists():
        return replies
    for f in sorted(folder.rglob("*.json")):
        parts = f.relative_to(folder).parts
        if prompt is None and len(parts) == 3:
            replies.append({"prompt": parts[0], "model": parts[1], "case": f.stem, "file": f})
        elif prompt is not None and len(parts) == 2:
            replies.append({"prompt": prompt, "model": parts[0], "case": f.stem, "file": f})
    return replies


def score_replies(replies, cases):
    rows, failed = [], []
    for r in replies:
        if r["case"] not in cases:
            continue
        c = cases[r["case"]]
        try:
            s = score(load_events(REPO / c["answer_key"]), load_events(r["file"]))
        except Exception as e:
            failed.append(f"- {r['case']} / {r['model']} / {r['prompt']}: could not read reply ({e})")
            continue
        rows.append({**r, "line": c["type"], "level": c["level"], **metrics(s)})
    return rows, failed


def results_table(rows):
    lines = ["| Case | Line | Level | Model | Prompt | Event F1 | Date acc. | Order τ | Type acc. | Evidence acc. | Halluc. | Winner |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    by_case = defaultdict(list)
    for r in rows:
        by_case[(r["case"], r["prompt"])].append(r)
    for (case, prompt), group in sorted(by_case.items(), key=lambda x: (str(x[1][0]["level"]), x[0])):
        best = max(group, key=lambda r: (r["f1"], r["date_acc"], r["type_acc"]))
        for r in sorted(group, key=lambda r: r["model"]):
            win = "✓" if r is best else ""
            lines.append(f"| {case} | {r['line']} | {r['level']} | {r['model']} | {prompt} | {pct(r['f1'])} | {pct(r['date_acc'])} | "
                         f"{tau(r['order_tau'])} | {pct(r['type_acc'])} | {pct(r['evidence_acc'])} | {pct(r['hallucination'])} | {win} |")
    return lines


def summary_table(rows):
    done = defaultdict(lambda: defaultdict(set))
    for r in rows:
        done[r["prompt"]][r["model"]].add(r["case"])
    common = {p: set.intersection(*m.values()) for p, m in done.items()}
    groups = defaultdict(list)
    for r in rows:
        if r["case"] in common[r["prompt"]]:
            groups[(r["model"], r["prompt"])].append(r)
    summary = []
    for (model, prompt), g in groups.items():
        hard = [r for r in g if str(r["level"]) not in ("1", "?")]
        summary.append({"model": model, "prompt": prompt, "claims": len(g),
                        **{c: average(g, c) for c in COLUMNS},
                        "hard_f1": average(hard, "f1") if hard else None})
    summary.sort(key=lambda s: (-(s["f1"] or 0), -(s["date_acc"] or 0)))
    lines = ["| Model | Prompt | Claims | Event F1 | F1, Levels 2+ | Date acc. | Order τ | Type acc. | Evidence acc. | Halluc. |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for s in summary:
        lines.append(f"| {s['model']} | {s['prompt']} | {s['claims']} | {pct(s['f1'])} | {pct(s['hard_f1'])} | {pct(s['date_acc'])} | "
                     f"{tau(s['order_tau'])} | {pct(s['type_acc'])} | {pct(s['evidence_acc'])} | {pct(s['hallucination'])} |")
    return summary, lines


def main():
    ap = argparse.ArgumentParser(prog="python -m eval.make_report")
    ap.add_argument("--replies", default=str(OUTPUT_DIR / "results" / "raw"), help="folder of replies: <prompt>/<model>/<case>.json")
    ap.add_argument("--round1", default=str(OUTPUT_DIR / "results" / "round1_prompt1" / "replies"), help="folder of round 1 replies: <model>/<case>.json")
    args = ap.parse_args()

    cases_csv = OUTPUT_DIR / "cases.csv"
    if not cases_csv.exists():
        raise SystemExit("No runs/eval/cases.csv yet. Run: uv run --with pdfplumber python -m eval.make_cases_csv")
    cases = {r["case"]: r for r in csv.DictReader(open(cases_csv))}

    lines = ["# Model testing results", "",
             f"Updated {date.today()}. Scored with `score.py` + `metrics.py` against our ground truth.", ""]

    rows, failed = score_replies(find_replies(Path(args.replies)), cases)
    if rows:
        summary, table = summary_table(rows)
        w = summary[0]
        lines += ["## Summary", "", "Compared on the claims every model finished for that prompt.", ""] + table
        lines += ["", f"**Winning model so far:** {w['model']} with {w['prompt']} (Event F1 {pct(w['f1'])}).", ""]
        lines += ["## Every case", ""] + results_table(rows)
    else:
        lines += ["No model replies found yet.", ""]
    if failed:
        lines += ["", "## Replies that could not be scored", ""] + failed

    r1_rows, _ = score_replies(find_replies(Path(args.round1), prompt="p1"), cases)
    if r1_rows:
        lines += ["", "## Round 1 (Oct 15, chat apps, Prompt 1)", ""] + results_table(r1_rows)

    out = OUTPUT_DIR / "results" / "RESULTS.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
