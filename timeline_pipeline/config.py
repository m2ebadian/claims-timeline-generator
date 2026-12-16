"""Model names, thresholds and paths. Secrets come from env vars, never from this file."""
import os
from pathlib import Path

PROMPT_VERSION = os.getenv("TIMELINE_PROMPT_VERSION", "extract_v3")  # a file in prompts/; v3 again since #7: v4 lost recall on Level 4
EXTRACTION_MODEL = os.getenv("TIMELINE_EXTRACTION_MODEL", "unset")  # chosen in D2
# D3. Both are served through OpenRouter, so slugs carry the provider prefix.
EMBEDDING_MODEL = os.getenv("TIMELINE_EMBEDDING_MODEL", "openai/text-embedding-3-small")
# No default: confirm the exact Voyage slug on openrouter.ai before setting it.
RERANK_MODEL = os.getenv("TIMELINE_RERANK_MODEL", "unset")
EMBEDDING_DIMENSIONS = 1536  # text-embedding-3-small; the Pinecone index has to match
EMBEDDING_CACHE_DIR =Path(os.getenv("TIMELINE_EMBEDDING_CACHE_DIR", ".cache/embeddings"))
CHROMA_MODE = os.getenv("CHROMA_MODE", "local")  # "local" (PersistentClient) | "cloud"

# SG-3 retrieval. Changing the chunk settings changes chunk ids; re-index to clear the old ones.
PINECONE_INDEX_NAME = os.getenv("PINECONE_INDEX_NAME", "claims-sg3-demo")
CHUNK_SIZE_TOKENS = 256
CHUNK_OVERLAP_TOKENS = 32

GROUNDING_MIN_RATIO = 90  # SG-4: fuzzy partial-ratio threshold for excerpt grounding
# SG-4 pipeline runs: date events from another document when exactly one anchor matches, and
# fold undated restatements into the one dated event they describe (see assembly/folding.py)
AUTO_ANCHOR_LINKS = os.getenv("TIMELINE_AUTO_ANCHOR_LINKS", "1") != "0"
FOLD_UNDATED = os.getenv("TIMELINE_FOLD_UNDATED", "1") != "0"
# and merge reworded duplicates of one event from different documents (assembly/restatements.py)
MERGE_RESTATEMENTS = os.getenv("TIMELINE_MERGE_RESTATEMENTS", "1") != "0"
# and set aside undated template sentences repeated across documents (assembly/boilerplate.py)
SET_ASIDE_BOILERPLATE = os.getenv("TIMELINE_SET_ASIDE_BOILERPLATE", "1") != "0"
# and merge disagreeing accounts of one loss / payment / estimate, flagged contradiction (assembly/conflicting.py)
FLAG_CONTRADICTIONS = os.getenv("TIMELINE_FLAG_CONTRADICTIONS", "1") != "0"
# and report assigned work a follow-up doubts and no document confirms, report only (assembly/unconfirmed.py)
CHECK_UNCONFIRMED = os.getenv("TIMELINE_CHECK_UNCONFIRMED", "1") != "0"

# SG-5 verification: doubtful events (contradiction, ungrounded, or confidence below the
# threshold) are checked by a second model call against passages retrieved from the case.
# Off unless asked for (--verify, TIMELINE_VERIFY=1, API {"verify": true}): it costs model calls.
VERIFY = os.getenv("TIMELINE_VERIFY", "0") == "1"
VERIFY_PROMPT_VERSION = "verify_v1"
VERIFY_BELOW_CONFIDENCE = float(os.getenv("TIMELINE_VERIFY_BELOW", "0.5"))
VERIFY_TOP_K = 8
# optional reranker for verification (--rerank, TIMELINE_VERIFY_RERANK=1): search this many passages,
# keep the reranker's best few. Model: TIMELINE_RERANK_MODEL, e.g. mongodb/rerank-2.5-lite
VERIFY_RERANK = os.getenv("TIMELINE_VERIFY_RERANK", "0") == "1"
VERIFY_RERANK_CANDIDATES = 20
VERIFY_RERANK_TOP_K = 5

# SG-2 extraction. Temperature stays at 0 so re-runs and cached answers agree.
EXTRACTION_TEMPERATURE = float(os.getenv("TIMELINE_EXTRACTION_TEMPERATURE", "0"))
MAX_OUTPUT_TOKENS = int(os.getenv("TIMELINE_MAX_OUTPUT_TOKENS", "8000"))
OPENROUTER_BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
# hash(text + prompt version + model + temperature) -> response; re-runs cost nothing
CACHE_DIR = Path(os.getenv("TIMELINE_CACHE_DIR", ".cache/extraction"))
