"""Embedding providers.

* ``LocalHashEmbedder`` - deterministic, dependency-free feature-hashing embedder used
  in demo mode and tests. It captures lexical similarity (unigrams + bigrams with a
  small SRE synonym map) rather than deep semantics; see docs for the tradeoff.
* ``GeminiEmbedder`` - Google ``gemini-embedding-001`` with a fixed output
  dimensionality, used in AI mode.

Chunks store the embedding model name; search only compares vectors produced by the
same model, and switching models requires re-indexing (``POST /api/knowledge/reindex``).
"""
from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

from app.core.config import get_settings

TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.\-]*[a-z0-9]|[a-z0-9]")
SYNONYMS = {
    "oom": "memory", "oomkilled": "memory", "heap": "memory", "leak": "memory",
    "5xx": "error", "500": "error", "503": "error", "502": "error", "504": "timeout", "errors": "error",
    "timeouts": "timeout", "timed": "timeout", "slow": "latency", "latency": "latency",
    "pool": "connection", "connections": "connection", "deploy": "deployment", "deployed": "deployment",
    "release": "deployment", "rollout": "deployment", "rollback": "deployment",
    "lag": "backlog", "delayed": "backlog", "rebalance": "rebalancing", "cpu": "cpu", "throttling": "cpu",
    "packet": "network", "retransmits": "network", "retransmission": "network",
}
STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "with", "by", "at", "be", "it", "as", "from"}


class Embedder(Protocol):
    model_name: str
    dim: int

    def embed(self, texts: list[str], task: str = "document") -> list[list[float]]: ...


def tokenize(text: str) -> list[str]:
    tokens = []
    for tok in TOKEN_RE.findall(text.lower()):
        if tok in STOP:
            continue
        tokens.append(tok)
        if tok in SYNONYMS:
            tokens.append(SYNONYMS[tok])
        if "-" in tok:  # service names: also index the parts
            tokens.extend(p for p in tok.split("-") if p and p not in STOP)
    return tokens


class LocalHashEmbedder:
    def __init__(self, dim: int) -> None:
        self.dim = dim
        self.model_name = f"local-hash-v1-{dim}"

    def _vec(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        toks = tokenize(text)
        feats = toks + [f"{a}__{b}" for a, b in zip(toks, toks[1:])]
        counts: dict[str, int] = {}
        for f in feats:
            counts[f] = counts.get(f, 0) + 1
        for f, c in counts.items():
            h = hashlib.blake2b(f.encode(), digest_size=8).digest()
            idx = int.from_bytes(h[:4], "little") % self.dim
            sign = 1.0 if h[4] & 1 else -1.0
            weight = (1.0 + math.log(c)) * (0.6 if "__" in f else 1.0)
            vec[idx] += sign * weight
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed(self, texts: list[str], task: str = "document") -> list[list[float]]:
        return [self._vec(t) for t in texts]


class GeminiEmbedder:
    def __init__(self, api_key: str, model: str, dim: int) -> None:
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self.model_name = f"{model}-{dim}"
        self._model = model
        self.dim = dim

    def embed(self, texts: list[str], task: str = "document") -> list[list[float]]:
        from google.genai import types

        task_type = "RETRIEVAL_DOCUMENT" if task == "document" else "RETRIEVAL_QUERY"
        out: list[list[float]] = []
        for i in range(0, len(texts), 50):
            resp = self._client.models.embed_content(
                model=self._model,
                contents=texts[i : i + 50],
                config=types.EmbedContentConfig(task_type=task_type, output_dimensionality=self.dim),
            )
            for e in resp.embeddings:
                values = list(e.values)
                norm = math.sqrt(sum(v * v for v in values)) or 1.0  # truncated dims need re-normalising
                out.append([v / norm for v in values])
        return out


_embedder: Embedder | None = None


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        s = get_settings()
        if s.effective_mode == "ai":
            _embedder = GeminiEmbedder(s.gemini_api_key or "", s.gemini_embedding_model, s.embedding_dim)
        else:
            _embedder = LocalHashEmbedder(s.embedding_dim)
    return _embedder
