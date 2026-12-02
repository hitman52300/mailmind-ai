"""Embedding backends.

* ``SentenceTransformerEmbedder``: real semantic embeddings (default model
  all-MiniLM-L6-v2) when ``sentence-transformers`` is installed.
* ``HashingEmbedder``: deterministic, dependency-free fallback. It hashes word
  unigrams, bigrams and character trigrams into a fixed-size vector and applies
  a small synonym map so related terms ("exam"/"examination", "due"/"deadline")
  land close together. It is weaker than a neural model but keeps the vector
  search path fully functional offline and in tests.
"""
from __future__ import annotations

import hashlib
import math
import re
from functools import lru_cache
from typing import Protocol

from config import get_settings
from backend.utils.logging_config import get_logger

log = get_logger("embeddings")

SYNONYMS = {
    "exam": "examination", "exams": "examination", "examinations": "examination", "test": "examination",
    "viva": "examination", "midterm": "examination", "timetable": "schedule",
    "due": "deadline", "last": "deadline", "deadlines": "deadline", "closes": "deadline", "before": "deadline",
    "submit": "submission", "submitted": "submission", "submissions": "submission",
    "assignments": "assignment", "homework": "assignment", "lab": "assignment",
    "internship": "placement", "internships": "placement", "intern": "placement", "job": "placement",
    "jobs": "placement", "recruitment": "placement", "drive": "placement", "hiring": "placement",
    "company": "companies", "interview": "interview", "interviews": "interview", "shortlisted": "interview",
    "fee": "payment", "fees": "payment", "pay": "payment", "paid": "payment", "fine": "payment",
    "workshop": "event", "workshops": "event", "seminar": "event", "lecture": "event", "talk": "event",
    "hackathon": "event", "fest": "event", "meeting": "meeting", "meetings": "meeting", "review": "meeting",
    "documents": "document", "certificate": "document", "certificates": "document", "resume": "document",
    "register": "registration", "registrations": "registration", "registering": "registration", "apply": "registration",
    "application": "registration", "applications": "registration",
    "postponed": "changed", "extended": "changed", "revised": "changed", "rescheduled": "changed", "cancelled": "changed",
    "updated": "changed", "moved": "changed", "eligibility": "eligibility", "eligible": "eligibility", "criteria": "eligibility",
}


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    def __init__(self, dim: int = 768):
        self.dim = dim
        self.name = f"hashing-{dim}"

    def _features(self, text: str) -> dict[str, float]:
        words = re.findall(r"[a-z0-9]+", text.lower())
        norm = [SYNONYMS.get(w, w) for w in words if len(w) > 1]
        feats: dict[str, float] = {}
        for w in norm:
            feats["w:" + w] = feats.get("w:" + w, 0) + 1.0
        for a, b in zip(norm, norm[1:]):
            feats[f"b:{a}_{b}"] = feats.get(f"b:{a}_{b}", 0) + 0.7
        for w in norm:
            padded = f"#{w}#"
            for i in range(len(padded) - 2):
                k = "c:" + padded[i:i + 3]
                feats[k] = feats.get(k, 0) + 0.15
        return feats

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            vec = [0.0] * self.dim
            for feat, val in self._features(t).items():
                h = int.from_bytes(hashlib.md5(feat.encode(), usedforsecurity=False).digest()[:8], "little")
                idx, sign = h % self.dim, (1.0 if (h >> 63) & 1 else -1.0)
                vec[idx] += sign * (1 + math.log(val)) if val >= 1 else sign * val
            n = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / n for v in vec])
        return out


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer  # optional dependency

        self.model = SentenceTransformer(model_name)
        self.dim = int(self.model.get_sentence_embedding_dimension())
        self.name = model_name

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self.model.encode(texts, normalize_embeddings=True, show_progress_bar=False).tolist()


@lru_cache
def get_embedder() -> Embedder:
    s = get_settings()
    if s.embedding_backend in ("auto", "sentence-transformers"):
        try:
            emb = SentenceTransformerEmbedder(s.embedding_model)
            log.info("Using sentence-transformers embeddings: %s", s.embedding_model)
            return emb
        except Exception as exc:  # ImportError, download failure, etc.
            if s.embedding_backend == "sentence-transformers":
                raise
            log.warning("sentence-transformers unavailable (%s); using hashing embedder", type(exc).__name__)
    return HashingEmbedder()


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))
