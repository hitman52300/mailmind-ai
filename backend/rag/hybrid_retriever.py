"""Hybrid retrieval: vector similarity (ChromaDB) + BM25 keyword search + metadata filters,
merged with Reciprocal Rank Fusion and then reranked."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from rank_bm25 import BM25Okapi

from config import get_settings
from backend.database.models import Email, EmailChunk
from backend.database.repository import Repository
from backend.rag.chunking import Chunk, chunk_document
from backend.rag.document_processor import to_document
from backend.rag.embeddings import SYNONYMS, get_embedder
from backend.rag.reranker import rerank
from backend.rag.vector_store import VectorStoreError, get_vector_store
from backend.utils.logging_config import get_logger
from backend.utils.text import tokenize

log = get_logger("retriever")


@dataclass
class RetrievalFilters:
    date_from: Optional[datetime] = None
    date_to: Optional[datetime] = None
    categories: Optional[list[str]] = None
    exclude_security: list[str] = field(default_factory=lambda: ["Spam", "Phishing"])
    sender: Optional[str] = None


@dataclass
class RetrievedChunk:
    chunk_id: str
    email_id: int
    text: str
    body: str
    metadata: dict
    vector_score: float = 0.0
    bm25_score: float = 0.0
    rrf: float = 0.0
    score: float = 0.0
    coverage: float = 0.0
    sources: list[str] = field(default_factory=list)


def norm_tokens(text: str) -> list[str]:
    return [SYNONYMS.get(t, t) for t in tokenize(text)]


_bm25_cache: dict[int, tuple[tuple[int, int], BM25Okapi, list[EmailChunk]]] = {}


def _where(f: RetrievalFilters) -> Optional[dict]:
    conds = []
    if f.date_from:
        conds.append({"received_ts": {"$gte": int(f.date_from.timestamp())}})
    if f.date_to:
        conds.append({"received_ts": {"$lte": int(f.date_to.timestamp())}})
    if f.categories:
        conds.append({"category": {"$in": list(f.categories)}})
    if f.exclude_security:
        conds.append({"security": {"$nin": list(f.exclude_security)}})
    if not conds:
        return None
    return conds[0] if len(conds) == 1 else {"$and": conds}


def _passes(meta: dict, f: RetrievalFilters) -> bool:
    ts = meta.get("received_ts", 0)
    if f.date_from and ts < int(f.date_from.timestamp()):
        return False
    if f.date_to and ts > int(f.date_to.timestamp()):
        return False
    if f.categories and meta.get("category") not in f.categories:
        return False
    if f.exclude_security and meta.get("security") in f.exclude_security:
        return False
    if f.sender and f.sender.lower() not in (meta.get("sender") or "").lower():
        return False
    return True


class HybridRetriever:
    def __init__(self, repo: Repository):
        self.repo = repo
        self.user_id = repo.user_id
        self.embedder = get_embedder()
        self.store = get_vector_store(self.user_id)
        self._rehydrate_if_empty()

    def _rehydrate_if_empty(self) -> None:
        """A non-persistent store (in-memory fallback) starts empty after a restart: re-embed stored emails."""
        try:
            if self.store.count() > 0:
                return
            ids = sorted({c.email_id for c in self.repo.list_chunks()})
            for eid in ids:
                email = self.repo.get_email(eid)
                if email is None:
                    continue
                chunks = chunk_document(to_document(email))
                self.store.upsert(ids=[c.chunk_id for c in chunks], embeddings=self.embedder.embed([c.text for c in chunks]),
                                  documents=[c.body for c in chunks], metadatas=[c.metadata for c in chunks])
            if ids:
                log.info("Rebuilt vector index for %d emails", len(ids))
        except Exception as exc:
            log.error("Could not rebuild vector index: %s (keyword search still works)", exc)

    # ------------------------------------------------------------- indexing
    def index_email(self, email: Email) -> list[Chunk]:
        chunks = chunk_document(to_document(email))
        try:
            self.store.delete_email(email.id)
            self.store.upsert(ids=[c.chunk_id for c in chunks], embeddings=self.embedder.embed([c.text for c in chunks]),
                              documents=[c.body for c in chunks], metadatas=[c.metadata for c in chunks])
        except Exception as exc:
            log.error("Vector indexing failed for email %s: %s (BM25 index still updated)", email.id, exc)
        self.repo.replace_chunks(email.id, [
            EmailChunk(email_id=email.id, chunk_index=c.index, chunk_text=c.text, chunk_metadata=c.metadata,
                       embedding_reference=f"{self.store.backend}:{c.chunk_id}") for c in chunks])
        _bm25_cache.pop(self.user_id, None)
        return chunks

    def update_metadata(self, email: Email) -> None:
        """Re-index after user corrections (category / security overrides)."""
        self.index_email(email)

    # ------------------------------------------------------------ retrieval
    def _bm25(self) -> tuple[Optional[BM25Okapi], list[EmailChunk]]:
        chunks = self.repo.list_chunks()
        key = (len(chunks), chunks[-1].id if chunks else 0)
        cached = _bm25_cache.get(self.user_id)
        if cached and cached[0] == key:
            return cached[1], cached[2]
        if not chunks:
            return None, []
        bm = BM25Okapi([norm_tokens(c.chunk_text) or ["_"] for c in chunks])
        _bm25_cache[self.user_id] = (key, bm, chunks)
        return bm, chunks

    def retrieve(self, query: str, filters: Optional[RetrievalFilters] = None, k: Optional[int] = None) -> list[RetrievedChunk]:
        f = filters or RetrievalFilters()
        k = k or get_settings().retrieval_top_k
        pool = max(k * 4, 20)
        results: dict[str, RetrievedChunk] = {}

        # 1) vector search
        try:
            qvec = self.embedder.embed([query])[0]
            for rank, (cid, sim, doc, meta) in enumerate(self.store.query(qvec, pool, _where(f))):
                if not _passes(meta, f):
                    continue
                r = results.setdefault(cid, RetrievedChunk(cid, int(meta["email_id"]), doc, doc, meta))
                r.vector_score = sim
                r.rrf += 1.0 / (60 + rank)
                r.sources.append("vector")
        except (VectorStoreError, Exception) as exc:  # vector DB failure: degrade to keyword search
            log.error("Vector search failed, using BM25 only: %s", exc)

        # 2) BM25 keyword search
        bm, chunks = self._bm25()
        if bm is not None:
            qtok = norm_tokens(query)
            scores = bm.get_scores(qtok) if qtok else []
            order = sorted(range(len(chunks)), key=lambda i: -scores[i])[:pool] if len(scores) else []
            rank = 0
            for i in order:
                if scores[i] <= 0:
                    break
                c = chunks[i]
                meta = c.chunk_metadata
                if not _passes(meta, f):
                    continue
                cid = (c.embedding_reference.split(":", 1)[-1]) or f"u{self.user_id}-e{c.email_id}-c{c.chunk_index}"
                body = c.chunk_text.split("\n\n", 1)[-1]
                r = results.setdefault(cid, RetrievedChunk(cid, c.email_id, body, body, meta))
                r.bm25_score = float(scores[i])
                r.rrf += 1.0 / (60 + rank)
                r.sources.append("bm25")
                rank += 1

        ranked = rerank(query, list(results.values()))
        # keep at most 2 chunks per email
        per_email: dict[int, int] = {}
        out = []
        for r in ranked:
            if per_email.get(r.email_id, 0) >= 2:
                continue
            per_email[r.email_id] = per_email.get(r.email_id, 0) + 1
            out.append(r)
            if len(out) >= k:
                break
        return out
