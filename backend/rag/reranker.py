"""Reranking of fused retrieval results.

Default: a transparent heuristic combining query-term coverage (with synonym
normalisation), fused rank and vector similarity, with a small boost for the
latest revision of a notice. If MAILMIND_RERANKER_MODEL names a
sentence-transformers cross-encoder, it is used instead.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import TYPE_CHECKING

from config import get_settings
from backend.utils.logging_config import get_logger

if TYPE_CHECKING:
    from backend.rag.hybrid_retriever import RetrievedChunk

log = get_logger("reranker")
UPDATE = re.compile(r"\b(revised|postponed|extended|rescheduled|cancelled|updated|moved)\b", re.I)


@lru_cache
def _cross_encoder():
    name = get_settings().reranker_model
    if not name:
        return None
    try:
        from sentence_transformers import CrossEncoder
        return CrossEncoder(name)
    except Exception as exc:  # pragma: no cover
        log.warning("Cross-encoder unavailable (%s); using heuristic reranker", exc)
        return None


QUERY_NOISE = {"find", "show", "email", "emails", "mail", "mails", "containing", "contains", "message", "messages", "tell",
               "about", "say", "said", "mentioned", "any", "which", "what", "did", "does", "my", "me", "list", "give",
               "announce", "announced", "college", "inbox", "received", "get", "know", "need"}


def coverage(query: str, text: str) -> float:
    """Share of query terms present in the text: exact match = 1, synonym-only match = 0.5."""
    from backend.rag.embeddings import SYNONYMS
    from backend.utils.text import tokenize
    q = [t for t in dict.fromkeys(tokenize(query)) if t not in QUERY_NOISE]
    if not q:
        return 0.0
    raw = set(tokenize(text))
    normed = {SYNONYMS.get(t, t) for t in raw}
    score = 0.0
    for t in q:
        if t in raw:
            score += 1.0
        elif SYNONYMS.get(t, t) in normed:
            score += 0.5
    return score / len(q)


def rerank(query: str, items: list["RetrievedChunk"]) -> list["RetrievedChunk"]:
    if not items:
        return []
    ce = _cross_encoder()
    if ce is not None:
        scores = ce.predict([(query, f"{i.metadata.get('subject', '')}\n{i.body}") for i in items])
        for i, s in zip(items, scores):
            i.score = float(s)
            i.coverage = coverage(query, f"{i.metadata.get('subject', '')} {i.body}")
        return sorted(items, key=lambda i: -i.score)
    max_rrf = max(i.rrf for i in items) or 1.0
    wants_update = bool(re.search(r"\b(change|changed|update|updated|revised|latest|postpone|extend|new date)\b", query, re.I))
    for i in items:
        cov = coverage(query, f"{i.metadata.get('subject', '')} {i.body}")
        i.coverage = cov
        i.score = 0.5 * cov + 0.3 * (i.rrf / max_rrf) + 0.2 * max(0.0, i.vector_score)
        if UPDATE.search(f"{i.metadata.get('subject', '')} {i.body}"):
            i.score += 0.08 if wants_update else 0.02
    return sorted(items, key=lambda i: -i.score)
