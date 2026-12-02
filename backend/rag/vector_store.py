"""Vector store: ChromaDB (persistent, per-user collection) with an in-memory fallback.

Each user gets a separate collection, so vector search can never return another
user's emails. If ChromaDB fails (missing package, corrupted directory), the
in-memory store keeps the app working and the failure is logged.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from config import get_settings
from backend.rag.embeddings import Embedder, cosine, get_embedder
from backend.utils.logging_config import get_logger

log = get_logger("vector_store")


class VectorStoreError(RuntimeError):
    pass


class InMemoryVectorStore:
    backend = "memory"

    def __init__(self):
        self._data: dict[str, tuple[list[float], str, dict]] = {}

    def upsert(self, ids, embeddings, documents, metadatas) -> None:
        for i, e, d, m in zip(ids, embeddings, documents, metadatas):
            self._data[i] = (e, d, m)

    def delete_email(self, email_id: int) -> None:
        for k in [k for k, v in self._data.items() if v[2].get("email_id") == email_id]:
            del self._data[k]

    def query(self, embedding: list[float], k: int, where: Optional[dict] = None) -> list[tuple[str, float, str, dict]]:
        rows = []
        for cid, (e, d, m) in self._data.items():
            if where and not _match(m, where):
                continue
            rows.append((cid, cosine(embedding, e), d, m))
        rows.sort(key=lambda r: -r[1])
        return rows[:k]

    def count(self) -> int:
        return len(self._data)

    def reset(self) -> None:
        self._data.clear()


def _match(meta: dict, where: dict) -> bool:
    for key, cond in where.items():
        if key == "$and":
            if not all(_match(meta, c) for c in cond):
                return False
            continue
        val = meta.get(key)
        if isinstance(cond, dict):
            for op, ref in cond.items():
                if op == "$in" and val not in ref:
                    return False
                if op == "$nin" and val in ref:
                    return False
                if op == "$gte" and not (val is not None and val >= ref):
                    return False
                if op == "$lte" and not (val is not None and val <= ref):
                    return False
                if op == "$eq" and val != ref:
                    return False
        elif val != cond:
            return False
    return True


class ChromaVectorStore:
    backend = "chromadb"

    def __init__(self, user_id: int, embedder: Embedder):
        import chromadb  # local import keeps the package optional
        from chromadb.config import Settings as ChromaSettings

        s = get_settings()
        s.chroma_dir.mkdir(parents=True, exist_ok=True)
        self.client = chromadb.PersistentClient(path=str(s.chroma_dir), settings=ChromaSettings(anonymized_telemetry=False))
        name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"mailmind_u{user_id}_{embedder.name}")[:60]
        self.col = self.client.get_or_create_collection(name=name, metadata={"hnsw:space": "cosine"}, embedding_function=None)

    def upsert(self, ids, embeddings, documents, metadatas) -> None:
        self.col.upsert(ids=ids, embeddings=embeddings, documents=documents, metadatas=metadatas)

    def delete_email(self, email_id: int) -> None:
        self.col.delete(where={"email_id": email_id})

    def query(self, embedding: list[float], k: int, where: Optional[dict] = None) -> list[tuple[str, float, str, dict]]:
        n = self.col.count()
        if n == 0:
            return []
        res = self.col.query(query_embeddings=[embedding], n_results=min(k, n), where=where or None,
                             include=["documents", "metadatas", "distances"])
        out = []
        for cid, dist, doc, meta in zip(res["ids"][0], res["distances"][0], res["documents"][0], res["metadatas"][0]):
            out.append((cid, 1.0 - float(dist), doc, meta))
        return out

    def count(self) -> int:
        return self.col.count()

    def reset(self) -> None:
        name = self.col.name
        self.client.delete_collection(name)
        self.col = self.client.get_or_create_collection(name=name, metadata={"hnsw:space": "cosine"}, embedding_function=None)


_stores: dict[tuple[int, str], Any] = {}


def get_vector_store(user_id: int):
    emb = get_embedder()
    key = (user_id, emb.name)
    if key not in _stores:
        try:
            _stores[key] = ChromaVectorStore(user_id, emb)
        except Exception as exc:  # pragma: no cover - depends on environment
            log.error("ChromaDB unavailable (%s); falling back to in-memory vector store", exc)
            _stores[key] = InMemoryVectorStore()
    return _stores[key]


def drop_vector_store(user_id: int) -> None:
    """Delete a user's vector collection entirely (account deletion)."""
    for key in [k for k in _stores if k[0] == user_id]:
        _stores.pop(key)
    try:
        store = ChromaVectorStore(user_id, get_embedder())  # opens (or creates) the user's collection
        store.client.delete_collection(store.col.name)
    except Exception as exc:  # chroma unavailable: nothing persistent to delete
        log.debug("No persistent vector collection removed for user %s: %s", user_id, type(exc).__name__)


def reset_vector_stores() -> None:
    _stores.clear()
