# Moved to eval/make_cases_csv.py. Kept so the old command still works; prefer
#   uv run --with pdfplumber python -m eval.make_cases_csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from eval.make_cases_csv import main  # noqa: E402

main()
