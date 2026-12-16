import argparse
import csv
import json
import os
import re
import zipfile
from pathlib import Path

from eval.read_case import case_id, load_case

REPO = Path(__file__).resolve().parents[1]
REFERENCE = REPO / "reference" / "test_data"
OUTPUT_DIR = REPO / "runs" / "eval"
# these scripts used to live (and write results) here; never read old replies as answer keys
OLD_SCRIPTS_DIR = REFERENCE / "scripts"
DOC_TYPES = {".pdf", ".docx", ".txt", ".csv", ".jpg", ".jpeg", ".png", ".md"}


def norm(text):
    return re.sub(r"\s+", " ", text).strip().lower()


def find_keys():
    keys = []
    for path in sorted(REFERENCE.rglob("*.json")):
        if OLD_SCRIPTS_DIR in path.parents or OUTPUT_DIR in path.parents:
            continue
        try:
            data = json.loads(path.read_text())
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(data, dict) and isinstance(data.get("events"), list) and data["events"]:
            keys.append((path, data))
    return keys


def find_claims():
    claims = []
    for path in sorted(REFERENCE.rglob("*")):
        if OLD_SCRIPTS_DIR in path.parents or path == OLD_SCRIPTS_DIR:
            continue
        if path.suffix == ".zip":
            names = zipfile.ZipFile(path).namelist()
            if any(Path(n).suffix.lower() in DOC_TYPES for n in names):
                claims.append(path)
        elif path.is_dir() and "answer_keys" not in path.parts:
            files = [f for f in path.iterdir() if f.is_file() and f.suffix.lower() in DOC_TYPES - {".md"}]
            if files:
                claims.append(path)
    return claims


def rel(path):
    # relative to the repo, so make_report finds the files from anywhere
    return Path(os.path.relpath(path, REPO)).as_posix()


def main():
    global REFERENCE, OLD_SCRIPTS_DIR
    ap = argparse.ArgumentParser(prog="python -m eval.make_cases_csv")
    ap.add_argument("--root", default=str(REFERENCE), help="folder that holds all claims and ground truth (default: reference/test_data)")
    REFERENCE = Path(ap.parse_args().root).resolve()
    OLD_SCRIPTS_DIR = REFERENCE / "scripts"
    keys = find_keys()
    claims = find_claims()
    print(f"Found {len(keys)} answer keys and {len(claims)} claim folders/zips under {REFERENCE}")

    claim_text = {}
    for c in claims:
        files = load_case(c)
        claim_text[c] = norm(" ".join(data for _, _, kind, data in files if kind == "text"))

    rows, used = [], {}
    for key_path, data in keys:
        excerpts = [norm(e.get("source_excerpt", "")) for e in data["events"] if e.get("source_excerpt")]
        best, best_share = None, 0.0
        for c, text in claim_text.items():
            share = sum(1 for x in excerpts if x and x in text) / max(len(excerpts), 1)
            if share > best_share:
                best, best_share = c, share
        name = case_id(str(data.get("case_id") or data.get("case") or key_path.stem))
        if best is None or best_share < 0.5:
            print(f"  no claim matches {key_path.relative_to(REFERENCE)} (best {best_share:.0%})")
            continue
        if name in used:
            print(f"  skipped {key_path.relative_to(REFERENCE)}: {name} already uses {used[name]}")
            continue
        if not data.get("schema_version") and any(d.get("schema_version") and case_id(str(d.get("case_id") or d.get("case"))) == name for _, d in keys):
            continue
        used[name] = key_path.relative_to(REFERENCE)
        text = claim_text[best]
        kind = data.get("line") or ("property" if "syn-prop" in text or name.startswith("property") else "auto")
        rows.append({
            "case": name,
            "type": kind,
            "level": data.get("level", "?"),
            "files": rel(best),
            "answer_key": rel(key_path),
            "quotes_found": f"{best_share:.0%}",
        })

    rows.sort(key=lambda r: (str(r["level"]), r["case"]))
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_DIR / "cases.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"\nWrote {rel(OUTPUT_DIR / 'cases.csv')} with {len(rows)} test claims:")
    for r in rows:
        print(f"  {r['case']:14} {r['type']:8} level {r['level']}  {r['files']}  <-  {r['answer_key']}  ({r['quotes_found']} quotes found)")


if __name__ == "__main__":
    main()
