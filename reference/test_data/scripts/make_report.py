# Moved to eval/make_report.py. Kept so the old command still works; prefer
#   uv run python -m eval.make_report
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from eval.make_report import main  # noqa: E402

main()
