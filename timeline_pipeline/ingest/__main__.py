"""`python -m timeline_pipeline.ingest <case_dir_or_zip>`: ingest and print the report."""
import sys
from pathlib import Path

from timeline_pipeline.ingest import ingest_case

case, report = ingest_case(Path(sys.argv[1]))
print(report.summary())
for a in case.artifacts:
    spans = [(p.page_number, p.char_start, p.char_end) for p in a.pages]
    print(f"\n--- {a.source_key} [{a.artifact_id}, {a.mime_type}] pages={spans} needs_ocr={a.needs_ocr}")
    print(a.text[:300])
