"""BM25 keyword search: the half of hybrid retrieval the embedding model is bad at.

Embeddings blur exact tokens such as "03/14/2025", "$4,312.50" or a claim
number. The tokenizer keeps those compounds whole (and adds normalized forms:
no thousands separators, no leading zeros) so a query that names a date or an
amount finds the chunk that contains it.
"""

from __future__ import annotations

import math
import re
from collections import Counter

_COMPOUND = re.compile(r"[a-z0-9]+(?:[./,:-][a-z0-9]+)*")
_PART = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by for from has have in is it of on or that the this to was were with".split()
)


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for match in _COMPOUND.finditer(text.lower()):
        compound = match.group()
        parts = _PART.findall(compound)
        if len(parts) > 1:
            tokens.append(compound)
            if "," in compound:
                tokens.append(compound.replace(",", ""))  # 4,312.50 -> 4312.50
            if "/" in compound or "-" in compound:  # 03/04/2025 == 3/4/2025
                tokens.append("/".join(p.lstrip("0") or "0" for p in re.split(r"[/-]", compound)))
        for part in parts:
            if part not in _STOP:
                tokens.append(part)
    return tokens


class BM25:
    def __init__(self, documents: list[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self._docs = [Counter(tokenize(doc)) for doc in documents]
        self._lengths = [sum(c.values()) for c in self._docs]
        self._avg = (sum(self._lengths) / len(self._lengths)) if self._lengths else 0.0
        df: Counter[str] = Counter()
        for counts in self._docs:
            df.update(counts.keys())
        n = len(self._docs)
        self._idf = {term: math.log(1 + (n - f + 0.5) / (f + 0.5)) for term, f in df.items()}

    def scores(self, query: str) -> list[float]:
        terms = set(tokenize(query))
        out: list[float] = []
        for counts, length in zip(self._docs, self._lengths):
            score = 0.0
            norm = self.k1 * (1 - self.b + self.b * length / self._avg) if self._avg else self.k1
            for term in terms:
                tf = counts.get(term)
                if tf:
                    score += self._idf[term] * tf * (self.k1 + 1) / (tf + norm)
            out.append(score)
        return out
