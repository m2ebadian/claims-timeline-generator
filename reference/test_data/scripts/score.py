# Moved to eval/score.py. Kept so the old command still works; prefer
#   uv run python -m eval.score <answer_key.json> <model_reply.json>
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from eval.score import main  # noqa: E402

main()
