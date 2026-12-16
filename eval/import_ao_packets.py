"""Import AO claim packets + ground-truth CSVs into the SG-0 data layout.

    uv run python -m eval.import_ao_packets [root] [--out data/v1] [--repair-l3-dates] [--force]

root defaults to reference/test_data, where every batch is stored as
  level_<N>/<Batch>/Packets/<Packet Name>.zip + level_<N>/<Batch>/Ground Truth/<Packet Name> Ground Truth.csv
AO's own delivery layouts are accepted too:
  <batch>/Packets/<Packet Name>.zip          + <batch>/Ground Truth/<Packet Name> Ground Truth.csv   (Level 2)
  <batch>/<Packet Name>.zip                  + <batch>/<Packet Name> Ground Truth.csv               (Levels 3-4)
  <batch>/packets/<Packet Name>.zip          + <batch>/ground_truth_ao/<Packet Name> Ground Truth.csv  (Levels 5-6)
Output:
  data/v1/<batch_key>/<Packet Name>/<artifacts...>     unzipped packet
  data/v1/<batch_key>/<Packet Name>/ground_truth.json  validated `GroundTruth`

IDs are stable UUIDs, the same every run: case_id = stable_case_id(batch_key, packet
name) and artifact_id = stable_artifact_id(case_id, filename). batch_key comes from
the batch folder ("Level%202%20Claim%20Packet%20A" -> "level_2_packet_a"; a folder named
without its level, like reference/test_data/level_2/"Packet A", gets the level from the
packet name: also "level_2_packet_a"), so to
get the same ids again:  ingest_case(dir, dir.parent.name, dir.name, has_header=True)

The ground-truth CSV schema changed at every level, so the header is sniffed and the
matching converter runs. AO has no event_type column, so labels are mapped with
LABEL_TO_TYPE; an unmapped label stops the import rather than guessing.

Levels 5-6 replace the extraction type with `Expected status`: `confirmed` and
`confirmed (cross-artifact relative)` are plain events, `conflicting` becomes the
`contradiction` flag and `unverified / incomplete` the `gap` flag (the two numbers
`eval.metrics` reports). A trap row has no date on purpose; a confirmed row without
one stops the packet.

Level 3 dates (--repair-l3-dates):
  L3's delivered `Event Date` is a single repeated date per packet and it contradicts
  the artifacts (packet 6 says 2026-03-08 for every event, while the notice says the
  roof leak happened on 2026-02-19). By default the CSV is imported verbatim. With
  --repair-l3-dates the date is reconstructed where it is provable -- relative rows
  from `Anchor Date` minus `Relative Expression`, the rest from the "occurred on
  <date>" sentence in the source artifact -- and the derivation is written to
  `dependency_chain`. A row that can't be re-derived (its source is an image, so it
  needs OCR) is left `event_date = null` with the `undated` flag: the delivered date
  is known to be wrong, so it is not kept as a fallback.
"""
from __future__ import annotations

import argparse
import csv
import re
import shutil
import sys
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

from timeline_pipeline.ingest import ingest_case
from timeline_pipeline.ingest.cases import GROUND_TRUTH_FILENAME, CaseInputError
from timeline_pipeline.ingest import extract_zip
from timeline_pipeline.schema import (
    DateBasis,
    DatePrecision,
    EventType,
    Flag,
    GroundTruth,
    GroundTruthEvent,
    GroundTruthEvidence,
    stable_artifact_id,
    stable_case_id,
)

REPO = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------------------
# event label -> taxonomy type (see EVENT_TYPE_TAXONOMY in schema.py)
#
# Levels use different vocabularies, so they are kept in separate blocks to make
# review easy. A label that is not listed stops the import: a wrong type is worse
# than a failed run. Entries marked [review] are literal readings of the taxonomy
# that the data team should confirm.
# ---------------------------------------------------------------------------

L2_LABELS = {
    "claim reported": EventType.CONTACT,
    "incident report filed": EventType.CONTACT,
    "third party contacted": EventType.CONTACT,
    "inspection completed": EventType.INSPECTION,
    "adjuster inspected": EventType.INSPECTION,
    "assessment completed": EventType.INSPECTION,
    "estimate prepared": EventType.ESTIMATE,
    "estimate received": EventType.ESTIMATE,
    "emergency service completed": EventType.REPAIR,
    "restoration completed": EventType.REPAIR,
    "repairs authorized": EventType.DECISION,
    "review concluded": EventType.DECISION,
    "payment issued": EventType.PAYMENT,
    "settlement paid": EventType.PAYMENT,
}

L3_LABELS = {
    # contact / correspondence
    "claim reported": EventType.CONTACT,
    "police report": EventType.CONTACT,
    "police filing": EventType.CONTACT,
    "police notified": EventType.CONTACT,
    "property owner contacted": EventType.CONTACT,
    "property manager complaint": EventType.CONTACT,
    "witness contacted": EventType.CONTACT,
    "insured report": EventType.CONTACT,
    "security report": EventType.CONTACT,
    "fleet report": EventType.CONTACT,
    "job supervisor report": EventType.CONTACT,
    "income worksheet received": EventType.CONTACT,
    # inspection / assessment
    "adjuster inspection": EventType.INSPECTION,
    "adjuster visit": EventType.INSPECTION,
    "cargo inspection": EventType.INSPECTION,
    "moisture inspection": EventType.INSPECTION,
    "roofer inspection": EventType.INSPECTION,
    "vehicle inspection": EventType.INSPECTION,
    "expert inspection": EventType.INSPECTION,
    "damage appraisal": EventType.INSPECTION,
    "appraisal": EventType.INSPECTION,  # [review] taxonomy names appraisers under inspection
    "equipment assessment": EventType.INSPECTION,
    "expert evaluation": EventType.INSPECTION,
    "contractor site visit": EventType.INSPECTION,
    "service technician visit": EventType.INSPECTION,
    "roofer survey": EventType.INSPECTION,
    "diagnostic report": EventType.INSPECTION,
    "site photos reviewed": EventType.INSPECTION,
    "roof photos": EventType.INSPECTION,
    "security review": EventType.INSPECTION,  # [review] examines the premises, decides nothing
    "ems evaluation": EventType.INSPECTION,
    "medical follow-up": EventType.INSPECTION,  # [review] taxonomy covers examining a person
    # estimates
    "repair estimate": EventType.ESTIMATE,
    "roof bid": EventType.ESTIMATE,
    "replacement quote": EventType.ESTIMATE,
    "cleaning estimate": EventType.ESTIMATE,
    "contents valuation": EventType.ESTIMATE,  # [review] a costing, not an examination
    # physical work
    "door replacement": EventType.REPAIR,
    "door secured": EventType.REPAIR,
    "emergency tarp": EventType.REPAIR,
    "temporary roof tarp": EventType.REPAIR,
    "glass replacement": EventType.REPAIR,
    "inventory moved": EventType.REPAIR,
    "roof replacement": EventType.REPAIR,
    "repair completion": EventType.REPAIR,
    "contractor mobilization": EventType.REPAIR,
    "water extraction": EventType.REPAIR,
    "vehicle tow": EventType.REPAIR,
    "tow service": EventType.REPAIR,
    "recovery tow": EventType.REPAIR,
    "emergency covering": EventType.REPAIR,
    "mitigation started": EventType.REPAIR,
    "food inventory discarded": EventType.REPAIR,  # [review] loss mitigation
    "replacement installed": EventType.REPAIR,
    "roof work completed": EventType.REPAIR,
    "electrician dispatched": EventType.REPAIR,
    "equipment installed": EventType.REPAIR,
    # decisions
    "adjuster review": EventType.DECISION,
    "liability review": EventType.DECISION,
    "liability determination": EventType.DECISION,
    "repair authorization": EventType.DECISION,
    "roof scope approval": EventType.DECISION,
    "fleet dispatch review": EventType.DECISION,  # [review] a review that concludes
    # money
    "payment issued": EventType.PAYMENT,
    "settlement issued": EventType.PAYMENT,
    # none of the above
    "vehicle released": EventType.OTHER,
    "vehicle returned": EventType.OTHER,
    "vehicle recovered": EventType.OTHER,
    "parts ordered": EventType.OTHER,
    "inventory count": EventType.OTHER,
    "inventory reconciliation": EventType.OTHER,
    "facility shutdown": EventType.OTHER,
    "equipment shutdown": EventType.OTHER,
    "fire crew arrival": EventType.OTHER,
    "police response": EventType.OTHER,
    "temporary lodging check-in": EventType.OTHER,
    "other driver identified": EventType.OTHER,
    # the loss itself
    "animal collision": EventType.LOSS,
    "lane-change collision": EventType.LOSS,
    "intersection crash": EventType.LOSS,
    "customer property damaged": EventType.LOSS,
    "sprinkler release": EventType.LOSS,
    "stove fire": EventType.LOSS,
    "freezer failure": EventType.LOSS,
    "hailstorm damage": EventType.LOSS,
    "parked vehicle struck": EventType.LOSS,
    "pipe fitting failure": EventType.LOSS,
    "truck theft discovered": EventType.LOSS,
    "electrical surge": EventType.LOSS,
    "forced entry discovered": EventType.LOSS,
    "roof leak discovered": EventType.LOSS,
    "wind damage discovered": EventType.LOSS,
}

L4_LABELS = {
    "incident report filed": EventType.CONTACT,
    "claimant or insured contacted": EventType.CONTACT,
    "insured requested status": EventType.CONTACT,
    "closeout correspondence issued": EventType.CONTACT,
    "inspection performed": EventType.INSPECTION,
    "photos cataloged": EventType.INSPECTION,  # [review] evidence examined and filed
    "estimate prepared": EventType.ESTIMATE,
    "vendor work started": EventType.REPAIR,
    "vendor work completed": EventType.REPAIR,
    "temporary protective measures installed": EventType.REPAIR,
    "claim payment issued": EventType.PAYMENT,
    "approval recorded": EventType.DECISION,
    "coverage and documents reviewed": EventType.DECISION,
    "vendor invoice issued": EventType.OTHER,  # [review] a cost document, but no money moved
}

# Levels 5-6 reuse the same eight sentences in every packet; the traps are in `Expected status`.
L5_LABELS = {
    "loss first reported by insured": EventType.CONTACT,  # FNOL, not the loss itself
    "insured contacted adjuster": EventType.CONTACT,
    "on-site inspection performed": EventType.INSPECTION,
    "repair estimate completed": EventType.ESTIMATE,
    "repair work started": EventType.REPAIR,
    "emergency mitigation completed": EventType.REPAIR,
    "initial claim payment issued": EventType.PAYMENT,
    "estimate authorization issued": EventType.DECISION,
}

# Levels 5-6: the answer key says what the timeline should do with the event
L5_STATUS_FLAGS: dict[str, list[Flag]] = {
    "confirmed": [],
    "confirmed (cross-artifact relative)": [],
    "conflicting": [Flag.CONTRADICTION],
    "unverified / incomplete": [Flag.GAP],
}

# Event types the data team (Mint Menakanit) gave AO's labels in Level 3 packets 20-29, in her
# converted answer keys (reference/test_data/level_3/answer_keys/ao_converted/, also
# reference/test_data/level_3/Packets 20-29/LABEL_TYPES.json). Labels also in the tables above
# agree with them; the union below checks that.
DATA_TEAM_L3_LABELS: dict[str, EventType] = {
    'adjuster inspection': EventType.INSPECTION,
    'adjuster review': EventType.DECISION,
    'appliance leak reported': EventType.CONTACT,
    'backup discovered': EventType.LOSS,
    'bus collision': EventType.LOSS,
    'business interruption review': EventType.DECISION,
    'cargo salvage': EventType.OTHER,
    'cargo valuation': EventType.ESTIMATE,
    'claim filed': EventType.CONTACT,
    'claim reported': EventType.CONTACT,
    'claim review': EventType.DECISION,
    'claimant urgent care': EventType.OTHER,
    'cleaning proposal': EventType.ESTIMATE,
    'contents inventory': EventType.OTHER,
    'customer estimate': EventType.ESTIMATE,
    'dent estimate': EventType.ESTIMATE,
    'dent repair': EventType.REPAIR,
    'dishwasher supply break': EventType.LOSS,
    'driver statement': EventType.CONTACT,
    'emergency tree removal': EventType.REPAIR,
    'engineer assessment': EventType.INSPECTION,
    'engineering review': EventType.DECISION,
    'fire crew cleared building': EventType.OTHER,
    'fleet inspection': EventType.INSPECTION,
    'garage estimate': EventType.ESTIMATE,
    'glass service': EventType.REPAIR,
    'glass vendor contacted': EventType.CONTACT,
    'hail impact': EventType.LOSS,
    'hvac shutdown': EventType.OTHER,
    'incident report': EventType.OTHER,
    'inventory relocation': EventType.OTHER,
    'kitchen equipment assessment': EventType.INSPECTION,
    'liability evaluation': EventType.DECISION,
    'liability review': EventType.DECISION,
    'mirror replacement': EventType.REPAIR,
    'mitigation dispatch': EventType.REPAIR,
    'mitigation extraction': EventType.REPAIR,
    'office reopened': EventType.OTHER,
    'passenger statements': EventType.CONTACT,
    'payment issued': EventType.PAYMENT,
    'photo review': EventType.INSPECTION,
    'plumber callout': EventType.OTHER,
    'product retrieved': EventType.OTHER,
    'racking impact': EventType.LOSS,
    'repair proposal': EventType.ESTIMATE,
    'repair quote': EventType.ESTIMATE,
    'repair work started': EventType.REPAIR,
    'repairs completed': EventType.REPAIR,
    'restaurant reopened': EventType.OTHER,
    'restoration bid': EventType.ESTIMATE,
    'restoration inspection': EventType.INSPECTION,
    'retailer complaint': EventType.CONTACT,
    'roadway response': EventType.OTHER,
    'route supervisor notice': EventType.CONTACT,
    'safety inspection': EventType.INSPECTION,
    'settlement agreement': EventType.DECISION,
    'site inspection': EventType.INSPECTION,
    'smoke detected': EventType.LOSS,
    'staff incident report': EventType.OTHER,
    'structural inspection': EventType.INSPECTION,
    'trailer overturned': EventType.LOSS,
    'tree fell': EventType.LOSS,
    'visitor tripped': EventType.LOSS,
    'warehouse shutdown': EventType.OTHER,
    'water isolated': EventType.REPAIR,
    'witness interview': EventType.CONTACT,
}

# conflict-free union: the same lowercased label must not mean two things
LABEL_TO_TYPE = dict(L2_LABELS)
for _table in (L3_LABELS, L4_LABELS, DATA_TEAM_L3_LABELS, L5_LABELS):
    for _label, _type in _table.items():
        if LABEL_TO_TYPE.get(_label, _type) != _type:
            raise RuntimeError(f"label {_label!r} is mapped to two different types")
        LABEL_TO_TYPE[_label] = _type
del _table, _label, _type

BASIS_BY_LABEL = {b.value: b for b in DateBasis} | {"cross-artifact": DateBasis.CROSS_ARTIFACT}

# date formats seen in the delivered CSVs (ISO at L2/L4, long form at L3)
DATE_FORMATS = ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%m/%d/%Y")

# "Roof leak discovered occurred on February 19, 2026." -- the generator's sentence
OCCURRED_ON = re.compile(r"occurred on ([A-Z][a-z]+ \d{1,2}, \d{4})")

RELATIVE_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                  "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
RELATIVE_UNITS = {"day": 1, "week": 7, "month": 30, "year": 365}

# CSVs that live next to the packets but are not a packet's ground truth
NON_PACKET_CSVS = {
    "Master Ground Truth": "aggregate of every packet in the batch, not a single case",
    "Index": "batch manifest, not a claim timeline",
}

# checked before converting, so a renamed column is reported by name instead of KeyError
REQUIRED_COLUMNS = {
    "l2": ("Event", "Event Date", "Date Extraction Type",
           "Source Document(s)", "Source Document Date(s)"),
    "l3": ("Event", "Event Date", "Source Document", "Source Document Date", "Extraction Type"),
    "l4": ("Event", "Event Date", "Primary Source", "Source Document Date", "Extraction Type"),
    "l5": ("Event", "Expected event date", "Expected status", "Source documents"),
}


def event_type_for(label: str) -> EventType:
    key = label.strip().lower()
    if key.startswith("loss occurred"):
        return EventType.LOSS
    if key not in LABEL_TO_TYPE:
        raise ValueError(f"unmapped ground-truth event label {label!r}; add it to LABEL_TO_TYPE")
    return LABEL_TO_TYPE[key]


def date_basis_for(value: str) -> DateBasis:
    """'Cross-Artifact' -> DateBasis.CROSS_ARTIFACT, with a readable error otherwise."""
    try:
        return BASIS_BY_LABEL[value.strip().lower()]
    except KeyError:
        raise ValueError(f"unknown extraction type {value!r}; add it to BASIS_BY_LABEL") from None


def parse_date(value: str | None) -> date | None:
    """ISO or 'March 8, 2026'. Returns None for blank/unparseable."""
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def event_date_and_flags(value: str | None) -> tuple[date | None, DatePrecision, list[Flag]]:
    """A blank or unreadable date is unknown + `undated`, never `day` with no flag."""
    parsed = parse_date(value)
    if parsed is None:
        return None, DatePrecision.UNKNOWN, [Flag.UNDATED]
    return parsed, DatePrecision.DAY, []


def relative_days(expression: str) -> int | None:
    """'two days ago' -> 2, 'one week ago' -> 7. None when it can't be read.

    The unit is read from the expression itself: L3's `Relative Unit` column says
    "day" even for "one week ago", so it can't be trusted.
    """
    match = re.fullmatch(r"(\w+)\s+(day|week|month|year)s?\s+ago", expression.strip().lower())
    if not match:
        return None
    raw_count = match.group(1)
    count = int(raw_count) if raw_count.isdigit() else RELATIVE_WORDS.get(raw_count)
    step = RELATIVE_UNITS.get(match.group(2))
    if count is None or step is None:
        return None
    return count * step


def batch_key_for(batch_folder: str) -> str:
    """'Level%202%20Claim%20Packet%20A' -> 'level_2_packet_a'. Frozen: it feeds every case_id."""
    name = unquote(batch_folder).strip().lower()
    match = re.fullmatch(r"level\s*(\d+)\s*claim\s*packet\s*([a-z0-9]+)", name)
    if match:
        return f"level_{match.group(1)}_packet_{match.group(2)}"
    return re.sub(r"[^a-z0-9]+", "_", name).strip("_")


def _split(cell: str) -> list[str]:
    return [part.strip() for part in cell.split(";") if part.strip()]


def _split_plus(cell: str) -> list[str]:
    return [part.strip() for part in re.split(r"\s*\+\s*", cell) if part.strip()]


# ---- per-level converters ----


def convert_level2(rows: list[dict], case_id: str, level: int | None) -> list[GroundTruthEvent]:
    events = []
    for i, row in enumerate(rows, start=1):
        files = _split(row["Source Document(s)"])
        dates = _split(row["Source Document Date(s)"])
        if not files:
            raise ValueError(f"row {i}: no source document listed")
        if len(files) != len(dates):
            raise ValueError(f"row {i}: {len(files)} sources but {len(dates)} dates")
        evidence = [
            GroundTruthEvidence(artifact_id=stable_artifact_id(case_id, f), artifact_date=parse_date(d))
            for f, d in zip(files, dates)
        ]
        event_date, precision, flags = event_date_and_flags(row["Event Date"])
        events.append(GroundTruthEvent(
            event_id=f"gt_{i:03d}",
            event_date=event_date,
            date_precision=precision,
            date_basis=date_basis_for(row["Date Extraction Type"]),
            event_type=event_type_for(row["Event"]),
            summary=row["Event"].strip(),
            source=evidence[0].artifact_id,  # AO lists no primary; first listed is used
            artifact_date=evidence[0].artifact_date,
            flags=flags,
            evidence=evidence,
        ))
    return events


def convert_level3(rows: list[dict], case_id: str, level: int | None,
                   case=None, repair: bool = False) -> list[GroundTruthEvent]:
    artifacts = {a.filename: a for a in case.artifacts} if case is not None else {}
    events = []

    for i, row in enumerate(rows, start=1):
        source_file = row["Source Document"].strip()
        if not source_file:
            raise ValueError(f"row {i}: no source document listed")
        artifact_id = stable_artifact_id(case_id, source_file)
        artifact_date = parse_date(row["Source Document Date"])
        basis = date_basis_for(row["Extraction Type"])
        expression = row.get("Relative Expression", "").strip()
        anchor = parse_date(row.get("Anchor Date"))

        event_date, precision, flags = event_date_and_flags(row["Event Date"])
        dependency = None

        if basis is DateBasis.RELATIVE:
            dependency = f"{expression} (anchor {anchor.isoformat()})" if anchor else expression
            days = relative_days(expression)
            if repair:
                if anchor is not None and days is not None:
                    event_date = anchor - timedelta(days=days)
                    dependency += f" -> {event_date.isoformat()} [derived from anchor]"
                else:
                    # the delivered date is the packet's placeholder, so don't keep it
                    event_date = None
                    precision = DatePrecision.UNKNOWN
                    flags = [Flag.UNDATED]
                    dependency += " [unrepaired: relative expression unreadable; left undated]"
        elif repair:
            event_date, dependency = _repair_level3_date(source_file, artifacts)
            if event_date is None:
                precision = DatePrecision.UNKNOWN
                flags = [Flag.UNDATED]

        events.append(GroundTruthEvent(
            event_id=f"gt_{i:03d}",
            event_date=event_date,
            date_precision=precision,
            date_basis=basis,
            date_text=expression or None,
            event_type=event_type_for(row["Event"]),
            summary=row["Event"].strip(),
            source=artifact_id,
            artifact_date=artifact_date,
            flags=flags,
            dependency_chain=dependency,
            evidence=[GroundTruthEvidence(artifact_id=artifact_id, artifact_date=artifact_date)],
        ))
    return events


def _repair_level3_date(source_file: str, artifacts: dict) -> tuple[date | None, str]:
    """Recover an L3 date from the artifact text, or say why it can't be recovered.

    The delivered `Event Date` is never used as a fallback here: in every L3 packet
    it is one repeated date that contradicts the artifacts, so a row that can't be
    re-derived is left undated rather than scored against a date known to be wrong.
    """
    artifact = artifacts.get(source_file)
    if artifact is None:
        return None, "unrepaired: source file not loaded; left undated"
    if artifact.needs_ocr:
        return None, "unrepaired: source is an image (needs OCR); left undated"
    match = OCCURRED_ON.search(artifact.text)
    if not match:
        return None, "unrepaired: no 'occurred on' sentence in the source; left undated"
    found = parse_date(match.group(1))
    if found is None:
        return None, "unrepaired: unparseable date in the source; left undated"
    return found, f"derived from source text: {match.group(0)!r}"


def convert_level4(rows: list[dict], case_id: str, level: int | None) -> list[GroundTruthEvent]:
    # a file cited as a primary source elsewhere has a known document date
    date_by_file: dict[str, date | None] = {}
    ambiguous: set[str] = set()
    for row in rows:
        name = row["Primary Source"].strip()
        parsed = parse_date(row["Source Document Date"])
        if name in date_by_file and date_by_file[name] != parsed:
            ambiguous.add(name)
        date_by_file[name] = parsed
    for name in ambiguous:
        date_by_file[name] = None

    events = []
    for i, row in enumerate(rows, start=1):
        primary = row["Primary Source"].strip()
        if not primary:
            raise ValueError(f"row {i}: no primary source listed")
        required = _split_plus(row.get("Required Source Documents", ""))
        # primary first, then the cross-artifact witnesses, without duplicates
        names = [primary] + [n for n in required if n != primary]
        evidence = []
        for name in names:
            if name == primary:
                artifact_date = parse_date(row["Source Document Date"])
            else:
                # a required document has no date column; reuse its primary-source date
                artifact_date = date_by_file.get(name)
            evidence.append(GroundTruthEvidence(
                artifact_id=stable_artifact_id(case_id, name),
                artifact_date=artifact_date,
            ))
        event_date, precision, flags = event_date_and_flags(row["Event Date"])
        events.append(GroundTruthEvent(
            event_id=f"gt_{i:03d}",
            event_date=event_date,
            date_precision=precision,
            date_basis=date_basis_for(row["Extraction Type"]),
            event_type=event_type_for(row["Event"]),
            summary=row["Event"].strip(),
            source=evidence[0].artifact_id,
            artifact_date=evidence[0].artifact_date,
            flags=flags,
            evidence=evidence,
            dependency_chain=(row.get("Dependency Chain") or "").strip() or None,
        ))
    return events


def convert_level5(rows: list[dict], case_id: str, level: int | None) -> list[GroundTruthEvent]:
    """Levels 5-6: a status instead of an extraction type; the trap rows have no date on purpose."""
    events = []
    for i, row in enumerate(rows, start=1):
        status = row["Expected status"].strip()
        if status not in L5_STATUS_FLAGS:
            raise ValueError(f"row {i}: unknown expected status {status!r}; add it to L5_STATUS_FLAGS")
        files = _split(row["Source documents"])
        if not files:
            raise ValueError(f"row {i}: no source document listed")
        evidence = [GroundTruthEvidence(artifact_id=stable_artifact_id(case_id, f)) for f in files]
        event_date = parse_date(row["Expected event date"])
        if event_date is None and status.startswith("confirmed"):
            raise ValueError(f"row {i}: confirmed event with an unreadable date "
                             f"{row['Expected event date']!r}")
        if event_date is None:
            basis = DateBasis.UNKNOWN
        elif "cross-artifact" in status:
            basis = DateBasis.CROSS_ARTIFACT
        else:
            basis = DateBasis.EXPLICIT
        notes = " | ".join(part for part in ((row.get("Evidence / reasoning") or "").strip(),
                                             (row.get("Resolution policy") or "").strip()) if part)
        events.append(GroundTruthEvent(
            event_id=f"gt_{i:03d}",
            event_date=event_date,
            date_precision=DatePrecision.DAY if event_date else DatePrecision.UNKNOWN,
            date_basis=basis,
            event_type=event_type_for(row["Event"]),
            summary=row["Event"].strip(),
            source=evidence[0].artifact_id,
            artifact_date=None,
            flags=list(L5_STATUS_FLAGS[status]),
            evidence=evidence,
            dependency_chain=notes or None,
        ))
    return events


# ---- reading one CSV ----
def csv_kind(fieldnames: list[str] | None, path: Path) -> str:
    keys = set(fieldnames or [])
    if {"Expected status", "Source documents"} <= keys:
        return "l5"
    if {"Primary Source", "Required Source Documents"} <= keys:
        return "l4"
    if {"Source Document", "Relative Expression"} <= keys:
        return "l3"
    if {"Source Document(s)", "Date Extraction Type"} <= keys:
        return "l2"
    raise ValueError(f"{path.name}: unrecognised ground-truth columns {sorted(keys)}")


def convert_csv(csv_path: Path, case_id: str, level: int | None,
                case=None, repair_l3: bool = False) -> GroundTruth:
    with csv_path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)
        fields = reader.fieldnames

    kind = csv_kind(fields, csv_path)
    absent = [c for c in REQUIRED_COLUMNS[kind] if c not in (fields or [])]
    if absent:
        raise ValueError(f"{csv_path.name}: missing required column(s) {absent}")
    if kind == "l2":
        events = convert_level2(rows, case_id, level)
    elif kind == "l3":
        events = convert_level3(rows, case_id, level, case=case, repair=repair_l3)
    elif kind == "l5":
        events = convert_level5(rows, case_id, level)
    else:
        events = convert_level4(rows, case_id, level)

    first = rows[0] if rows else {}
    return GroundTruth(
        case_id=case_id,
        level=level,
        line_of_business=first.get("Policy Type") or first.get("Policy Line"),
        claim_id=first.get("Claim ID"),
        origin=csv_path.relative_to(REPO).as_posix() if csv_path.is_relative_to(REPO) else str(csv_path),
        events=events,
    )


def _level_from(name: str) -> int | None:
    match = re.search(r"level\s*(\d)", name, re.IGNORECASE)
    return int(match.group(1)) if match else None


def non_packet_reason(csv_path: Path) -> str | None:
    for marker, reason in NON_PACKET_CSVS.items():
        if marker in csv_path.name:
            return reason
    return None


def find_packet_zip(gt_csv: Path) -> Path | None:
    stem = gt_csv.stem.removesuffix(" Ground Truth").strip()
    for candidate in (gt_csv.parent / f"{stem}.zip",
                      gt_csv.parent.parent / "Packets" / f"{stem}.zip",
                      gt_csv.parent.parent / "packets" / f"{stem}.zip"):  # Levels 5-6
        if candidate.is_file():
            return candidate
    return None


def policy_lines(root: Path) -> dict[str, str]:
    """claim_id -> policy line, from any batch manifest (Level 4 CSVs don't carry it)."""
    lines = {}
    for index_csv in sorted(root.rglob("*Index*.csv")):
        try:
            with index_csv.open(encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    claim = (row.get("Claim ID") or "").strip()
                    line = (row.get("Policy Line") or row.get("Policy Type") or "").strip()
                    if claim and line:
                        lines[claim] = line
        except (OSError, csv.Error):
            continue
    return lines


def foreign_files(case_dir: Path, zip_path: Path) -> list[str]:
    """Files in a previous import's case dir that the incoming packet doesn't contain."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            incoming = {name.replace("\\", "/").rstrip("/") for name in zf.namelist()}
    except (OSError, zipfile.BadZipFile):
        return []  # extract_zip reports the real problem

    foreign = []
    for path in case_dir.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(case_dir).as_posix()
        if relative != GROUND_TRUTH_FILENAME and relative not in incoming:
            foreign.append(relative)
    return sorted(foreign)


def import_packets(root: Path, out_root: Path, repair_l3: bool = False,
                   force: bool = False) -> int:
    # absolute, so `origin` is stored as a repo-relative posix path whatever the cwd
    root = Path(root).resolve()
    out_root = Path(out_root).resolve()
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 1
    if out_root.exists() and not out_root.is_dir():
        print(f"error: --out {out_root} exists and is not a directory", file=sys.stderr)
        return 1
    csv_files = sorted(root.rglob("*Ground Truth.csv"))
    if not csv_files:
        print(f"error: no '*Ground Truth.csv' files under {root}", file=sys.stderr)
        return 1

    lines = policy_lines(root)
    imported = 0
    skipped: list[tuple[str, str]] = []
    failed: list[tuple[str, str]] = []

    for gt_csv in csv_files:
        reason = non_packet_reason(gt_csv)
        if reason:
            skipped.append((gt_csv.relative_to(root).as_posix(), reason))
            continue

        case_key = gt_csv.stem.removesuffix(" Ground Truth").strip()
        zip_path = find_packet_zip(gt_csv)
        if zip_path is None:
            failed.append((case_key, "no packet zip next to the ground truth"))
            print(f"  !! {case_key}: no packet zip next to {gt_csv}")
            continue

        batch_key = batch_key_for(gt_csv.parent.name if zip_path.parent.name.lower() != "packets"
                                  else gt_csv.parent.parent.name)
        level = _level_from(gt_csv.name)
        if not batch_key.startswith("level_") and level is not None:  # reference/test_data/level_2/Packet A
            batch_key = f"level_{level}_{batch_key}"
        case_id = stable_case_id(batch_key, case_key)
        case_dir = out_root / batch_key / case_key

        # one damaged packet is one failed line, not the end of the run
        try:
            if case_dir.exists():  # start clean so files removed from a packet don't linger
                foreign = foreign_files(case_dir, zip_path)
                if foreign and not force:
                    raise ValueError(
                        f"{case_dir} holds files this packet doesn't contain ({foreign}); "
                        "move them away or re-run with --force"
                    )
                shutil.rmtree(case_dir)
            case_dir.mkdir(parents=True)
            extract_zip(zip_path, case_dir)
            # ingest first: --repair-l3-dates reads the artifact text to recover dates
            case, report = ingest_case(case_dir, batch_key, case_key, has_header=True)
            gt = convert_csv(gt_csv, case_id, _level_from(unquote(str(gt_csv.relative_to(root)))),
                             case=case, repair_l3=repair_l3)
        except (ValueError, KeyError, IndexError, csv.Error, CaseInputError) as e:  # CaseInputError: bad zip
            failed.append((case_key, str(e)))
            print(f"  !! {batch_key}/{case_key}: {e}")
            continue

        if gt.line_of_business is None and gt.claim_id in lines:
            gt = gt.model_copy(update={"line_of_business": lines[gt.claim_id]})

        # Cross-check: ingesting the folder gives the same ids, and every cited source exists.
        by_id = {a.artifact_id: a for a in case.artifacts}
        cited = {ev.artifact_id for e in gt.events for ev in e.evidence}
        unreadable = {stable_artifact_id(case_id, f.filename) for f in report.failed}
        broken = sorted(cited & unreadable)          # in the packet, but the loader couldn't read it
        missing = sorted(cited - set(by_id) - unreadable)  # not in the packet at all
        ocr_only = sum(1 for e in gt.events if all(ev.artifact_id not in by_id
                                                   or by_id[ev.artifact_id].needs_ocr for ev in e.evidence))
        undated = sum(1 for e in gt.events if e.event_date is None)
        kinds = Counter(Path(a.filename).suffix.lower() for a in case.artifacts)
        status = "ok"
        if missing:
            status = f"MISSING {missing}"
        elif broken or report.failed:
            status = f"UNREADABLE {[f.filename for f in report.failed]}"
        elif report.warnings:  # skipped files are reported as warnings on this branch
            status = f"ok ({len(report.warnings)} warning(s))"
        print(f"  {batch_key}/{case_key:<26} {len(gt.events):3d} GT events | files {dict(kinds)} | "
              f"images-only events: {ocr_only} | undated: {undated} | {status}")

        # a case that failed the cross-check gets no ground_truth.json: an unscoreable
        # case must not look imported when a later run reads data/v1
        if missing:
            failed.append((case_key, f"ground truth cites files that are not in the packet: {missing}"))
            continue
        if broken or report.failed:
            detail = ", ".join(f"{f.filename} ({f.reason})" for f in report.failed)
            failed.append((case_key, f"source files could not be read: {detail}"))
            continue

        (case_dir / GROUND_TRUTH_FILENAME).write_text(gt.model_dump_json(indent=2), encoding="utf-8")
        imported += 1

    print()
    print(f"imported {imported} cases -> {out_root}")
    print(f"failed {len(failed)}, skipped {len(skipped)}")
    for name, why in skipped:
        print(f"  skipped {name}: {why}")
    for name, why in failed:
        print(f"  FAILED  {name}: {why}")
    return 1 if failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", nargs="?", default=REPO / "reference" / "test_data", type=Path,
                        help="folder holding the AO batches (searched recursively)")
    parser.add_argument("--out", default=REPO / "data" / "v1", type=Path)
    parser.add_argument("--repair-l3-dates", action="store_true",
                        help="reconstruct Level 3 dates from anchors/artifact text (see module docstring)")
    parser.add_argument("--force", action="store_true",
                        help="replace a case folder even if it holds files the packet doesn't")
    args = parser.parse_args()
    print(f"importing {args.root} -> {args.out}"
          f"{' (repairing Level 3 dates)' if args.repair_l3_dates else ''}")
    sys.exit(1 if import_packets(args.root, args.out, args.repair_l3_dates, args.force) else 0)


if __name__ == "__main__":
    main()
