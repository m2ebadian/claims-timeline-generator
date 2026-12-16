# Turn the data team's hand-written answer keys (Mint Menakanit, reference/test_data/level_1/answer_keys/)
# into our GroundTruth schema in data/v1, so pipeline runs (`batch`), `eval.compare_runs` and
# `eval.failure_log` score them like AO's cases.
#
#   uv run python -m eval.import_mint_keys
#
# Writes:
#   data/v1/level_1/<Auto Claim N>/        the claim's documents (packet READMEs left out) + ground_truth.json
#   data/v1/mint_test_cases/<case>/        her 5 harder test cases (Levels 2-4), unzipped + ground_truth.json
# Ids are the stable ones: stable_case_id(batch_key, folder name), stable_artifact_id(case_id, file name).
#
# Her key format: {"case", "level", "events": [{"event_date", "event_type", "summary",
# "source": [file stems], "source_excerpt"}]}. Her keys are not named after their claims
# (auto_claim_03 is Auto Claim 11), so the pairing below is fixed; it is the one her
# eval.make_cases_csv finds by matching each key's excerpts against the claims' text.
# Every cited file must exist; an excerpt is kept on the evidence it is found in.

import json
import re
import shutil
import zipfile
from pathlib import Path

from timeline_pipeline.ingest import ingest_case
from timeline_pipeline.schema import GroundTruth, stable_artifact_id, stable_case_id

REPO = Path(__file__).resolve().parents[1]
REFERENCE = REPO / "reference" / "test_data" / "level_1"
OUT = REPO / "data" / "v1"
KEYS = REFERENCE / "answer_keys"
PACKET_README = re.compile(r"README_Level_\d+_\w*\.txt", re.IGNORECASE)  # packet instructions, not claim evidence


def is_packet_readme(name: str) -> bool:
    return PACKET_README.fullmatch(name) is not None
ORIGIN = "{key} (hand-written by Mint Menakanit; converted by eval/import_mint_keys.py)"

# (answer key, claim folder or zip, batch key, line of business)
PAIRS = [
    ("auto_claims/auto_claim_01.json", "Auto Claim 1", "level_1", "Personal Auto"),
    ("auto_claims/auto_claim_02.json", "Auto Claim 2", "level_1", "Personal Auto"),
    ("auto_claims/auto_claim_03.json", "Auto Claim 11", "level_1", "Personal Auto"),
    ("auto_claims/auto_claim_04.json", "Auto Claim 12", "level_1", "Personal Auto"),
    ("auto_claims/auto_claim_05.json", "Auto Claim 5", "level_1", "Personal Auto"),
    ("auto_claims/auto_claim_06.json", "Auto Claim 6", "level_1", "Personal Auto"),
    ("auto_claims/auto_claim_07.json", "Auto Claim 7", "level_1", "Personal Auto"),
    ("auto_claims/auto_claim_08.json", "Auto Claim 8", "level_1", "Personal Auto"),
    ("auto_claims/auto_claim_09.json", "Auto Claim 9", "level_1", "Personal Auto"),
    ("auto_claims/auto_claim_10.json", "Auto Claim 10", "level_1", "Personal Auto"),
    ("auto_claim_test_cases/L1test-MINT-01.json", "test_cases/L1test-MINT-01.zip", "mint_test_cases", "Personal Auto"),
    ("auto_claim_test_cases/L1test-MINT-02.json", "test_cases/L1test-MINT-02.zip", "mint_test_cases", "Homeowners"),
    ("auto_claim_test_cases/L1test-MINT-03.json", "test_cases/L1test-MINT-03.zip", "mint_test_cases", "Personal Auto"),
    ("auto_claim_test_cases/L1test-MINT-04.json", "test_cases/L1test-MINT-04.zip", "mint_test_cases", "Homeowners"),
    ("auto_claim_test_cases/L1test-MINT-05.json", "test_cases/L1test-MINT-05.zip", "mint_test_cases", "Personal Auto"),
]


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def copy_claim(source: Path, target: Path) -> None:
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    if source.suffix == ".zip":
        with zipfile.ZipFile(source) as archive:
            for info in archive.infolist():
                name = Path(info.filename).name
                if not info.is_dir() and not is_packet_readme(name):
                    (target / name).write_bytes(archive.read(info))
    else:
        for path in source.iterdir():
            if path.is_file() and not is_packet_readme(path.name):
                shutil.copy2(path, target / path.name)


def convert(key_path: Path, folder: Path, batch_key: str, line: str) -> GroundTruth:
    key = json.loads(key_path.read_text(encoding="utf-8"))
    case_key = folder.name
    case_id = stable_case_id(batch_key, case_key)
    case, report = ingest_case(folder, batch_key=batch_key, case_key=case_key, has_header=True)
    assert not report.failed, f"{case_key}: files failed to load: {report.failed}"
    by_stem = {Path(a.filename).stem: a for a in case.artifacts}
    level = int(key.get("level", 1))

    events = []
    for n, event in enumerate(key["events"], start=1):
        stems = event["source"] if isinstance(event["source"], list) else [event["source"]]
        missing = [stem for stem in stems if stem not in by_stem]
        assert not missing, f"{case_key} event {n}: no file named {missing}"
        excerpt = (event.get("source_excerpt") or "").strip() or None
        evidence = []
        for stem in stems:
            artifact = by_stem[stem]
            found = excerpt and norm(excerpt) in norm(artifact.text)
            evidence.append({"artifact_id": artifact.artifact_id, "excerpt": excerpt if found else None})
        when = event.get("event_date")
        events.append({
            "event_id": f"{case_key.lower().replace(' ', '_')}-{n:02d}",
            "event_date": when,
            "date_precision": "day" if when else "unknown",
            "date_basis": ("explicit" if level == 1 else "unknown") if when else "unknown",
            "event_type": event["event_type"],
            "summary": event["summary"],
            "source": by_stem[stems[0]].artifact_id,
            "artifact_date": None,
            "source_excerpt": excerpt,
            "evidence": evidence,
            "flags": [] if when else ["undated"],
        })
    origin = ORIGIN.format(key=key_path.relative_to(REPO).as_posix())
    truth = GroundTruth(case_id=case_id, level=level, line_of_business=line, claim_id=key.get("claim_number"),
                        origin=origin, events=events)
    assert truth.case_id == case.case_id
    return truth


def main() -> None:
    for key_name, claim, batch_key, line in PAIRS:
        source = REFERENCE / claim
        folder = OUT / batch_key / (source.stem if source.suffix == ".zip" else source.name)
        copy_claim(source, folder)
        truth = convert(KEYS / key_name, folder, batch_key, line)
        (folder / "ground_truth.json").write_text(truth.model_dump_json(indent=2), encoding="utf-8")
        quoted = sum(1 for e in truth.events for ev in e.evidence if ev.excerpt)
        print(f"{batch_key}/{folder.name}: level {truth.level}, {len(truth.events)} events, "
              f"{quoted} evidence quotes found in the documents")


if __name__ == "__main__":
    main()
