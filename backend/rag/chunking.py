"""Sentence-aware chunking that keeps email ids and metadata on every chunk."""
from __future__ import annotations

from dataclasses import dataclass

from config import get_settings
from backend.rag.document_processor import EmailDocument
from backend.utils.text import split_sentences


@dataclass
class Chunk:
    chunk_id: str
    email_id: int
    index: int
    text: str  # header + chunk body (what gets embedded / BM25-indexed)
    body: str  # chunk body only (what gets quoted as evidence)
    metadata: dict


def chunk_document(doc: EmailDocument, size: int | None = None, overlap: int | None = None) -> list[Chunk]:
    s = get_settings()
    size = size or s.chunk_size
    overlap = overlap if overlap is not None else s.chunk_overlap
    sentences = split_sentences(doc.body) or [doc.body or "(empty email)"]
    chunks: list[list[str]] = []
    cur: list[str] = []
    cur_len = 0
    for sent in sentences:
        if cur and cur_len + len(sent) > size:
            chunks.append(cur)
            # carry over trailing sentences up to `overlap` characters
            carry, carry_len = [], 0
            for prev in reversed(cur):
                if carry_len + len(prev) > overlap:
                    break
                carry.insert(0, prev)
                carry_len += len(prev)
            cur, cur_len = carry, carry_len
        cur.append(sent)
        cur_len += len(sent)
    if cur:
        chunks.append(cur)
    out = []
    for i, sents in enumerate(chunks):
        body = "\n".join(sents)
        meta = dict(doc.metadata, chunk_index=i)
        out.append(Chunk(chunk_id=f"u{doc.user_id}-e{doc.email_id}-c{i}", email_id=doc.email_id, index=i,
                         text=f"{doc.header}\n\n{body}", body=body, metadata=meta))
    return out
