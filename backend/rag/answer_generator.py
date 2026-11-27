"""Grounded answer generation with citations.

Two generators share the same contract (answer + citations, grounded in the
retrieved emails only):

* LLM generator: sources are numbered and wrapped as untrusted data; the model
  must cite [n]. Answers without valid citations are discarded.
* Extractive generator (no LLM needed): selects the sentences from the
  retrieved emails that best answer the question and quotes them with their
  source. It can only repeat what the emails say, so it cannot hallucinate.

If retrieval finds nothing relevant, the answer says so explicitly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from config import get_settings
from backend.llm.client import LLMUnavailable, get_llm, wrap_untrusted
from backend.rag.hybrid_retriever import RetrievedChunk, norm_tokens
from backend.rag.reranker import coverage
from backend.schemas.agent_schema import Citation
from backend.utils import clock
from backend.utils.text import split_sentences, truncate

NO_ANSWER = "I could not find any email that supports an answer to this question."
WHEN_Q = re.compile(r"\b(when|date|deadline|due|last date|time|schedule|by when)\b", re.I)
DATE_IN = re.compile(r"\b(\d{1,2}\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*|tomorrow|today|next \w+|\d{1,2}:\d{2}|\d{1,2}/\d{1,2})", re.I)
UPDATE = re.compile(r"\b(revised|postponed|extended|rescheduled|cancelled|moved|updated)\b", re.I)


@dataclass
class GroundedAnswer:
    answer: str
    citations: list[Citation] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    grounded: bool = True
    generator: str = "extractive"


def _citation(c: RetrievedChunk, snippet: str = "") -> Citation:
    m = c.metadata
    received = m.get("received_at", "")
    try:
        from datetime import datetime
        received = clock.fmt(datetime.fromisoformat(received))
    except (ValueError, TypeError):
        pass
    return Citation(email_id=int(m["email_id"]), subject=m.get("subject", ""), sender=m.get("sender", ""),
                    received_at=received, snippet=truncate(snippet or c.body, 240), score=round(c.score, 3))


def _is_relevant(c: RetrievedChunk) -> bool:
    """A chunk supports an answer only if it shares real terms with the question, or (with neural
    embeddings) is semantically very close. Rank position alone is never enough."""
    from backend.rag.embeddings import HashingEmbedder, get_embedder
    neural = not isinstance(get_embedder(), HashingEmbedder)
    return c.coverage >= 0.3 or (neural and c.vector_score >= 0.55)


def relevant(chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
    if not chunks:
        return []
    thr = get_settings().min_relevance
    good = [c for c in chunks if _is_relevant(c) and c.score >= thr]
    if not good:
        return []
    best = good[0].score
    return [c for c in good if c.score >= best * 0.55]


def extractive_answer(question: str, chunks: list[RetrievedChunk], max_points: int = 5) -> GroundedAnswer:
    chunks = relevant(chunks)
    if not chunks:
        return GroundedAnswer(NO_ANSWER, grounded=True)
    q = set(norm_tokens(question))
    wants_date = bool(WHEN_Q.search(question))
    picks: list[tuple[float, RetrievedChunk, str]] = []
    for rank, c in enumerate(chunks):
        sents = split_sentences(c.body)
        scored = []
        for s in sents:
            toks = set(norm_tokens(s))
            cov = coverage(question, s)
            score = cov + 0.5 * c.score - 0.03 * rank
            # a heading such as "Eligibility criteria:" that matches the question introduces the answer list
            if cov > 0 and s.rstrip().endswith(":"):
                score += 0.2
            is_list_item = bool(re.match(r"^\s*([-*\u2022]|\d+[.)])\s+", s))
            if wants_date and DATE_IN.search(s):
                score += 0.35
            if UPDATE.search(s):
                score += 0.1
            if len(s) < 20 or re.match(r"^(dear|hi|hello|regards|best)\b", s, re.I) or \
                    (len(s.split()) < 6 and not DATE_IN.search(s) and not s.rstrip().endswith(":")
                     and not (is_list_item and cov > 0)):
                score -= 1
            scored.append((score, s))
        scored.sort(key=lambda x: -x[0])
        for sc, s in scored[:2 if rank == 0 else 1]:
            if sc > 0.15:
                picks.append((sc, c, s))
    if not picks:
        return GroundedAnswer(NO_ANSWER, grounded=True)
    picks.sort(key=lambda x: -x[0])
    picks = picks[:max_points]
    # when notices were revised, present newest first and say so
    wants_update = bool(re.search(r"\b(change|changed|update|updated|revised|latest|postpone|extend|new date|cancel)", question, re.I))
    has_update = wants_update and any(UPDATE.search(c.metadata.get("subject", "") + " " + s) for _, c, s in picks)
    if has_update:
        picks.sort(key=lambda x: -x[1].metadata.get("received_ts", 0))
    # a sentence that introduces a list ("Documents required:") is useless without the list itself
    expanded = []
    for sc, c, s in picks:
        if s.rstrip().endswith(":"):
            sents = split_sentences(c.body)
            idx = sents.index(s) if s in sents else -1
            items = []
            for nxt in sents[idx + 1: idx + 10] if idx >= 0 else []:
                if re.match(r"^\s*(?:[-•*]|\d+[.)])\s*", nxt):
                    items.append(re.sub(r"^\s*(?:[-•*]|\d+[.)])\s*", "", nxt))
                else:
                    break
            if items:
                s = s + " " + "; ".join(items)
        expanded.append((sc, c, s))
    picks = expanded
    citations: list[Citation] = []
    seen: dict[int, int] = {}
    lines = []
    for _, c, s in picks:
        eid = int(c.metadata["email_id"])
        if eid not in seen:
            citations.append(_citation(c, s))
            seen[eid] = len(citations)
        n = seen[eid]
        lines.append(f"- {s} [{n}]")
    intro = "Here is what your emails say"
    if has_update:
        intro += " (the most recent update is listed first; earlier notices are kept for reference)"
    return GroundedAnswer(intro + ":\n" + "\n".join(lines), citations, [s for _, _, s in picks], True, "extractive")


def llm_answer(question: str, chunks: list[RetrievedChunk], history: Optional[list[tuple[str, str]]] = None,
               extra_context: str = "") -> Optional[GroundedAnswer]:
    llm = get_llm()
    chunks = relevant(chunks)
    if not llm.available() or not chunks:
        return None
    sources = []
    for i, c in enumerate(chunks, 1):
        m = c.metadata
        sources.append(wrap_untrusted(f"[{i}] Subject: {m.get('subject')}\nFrom: {m.get('sender')}\n"
                                      f"Date: {m.get('received_at')}\n{c.body}", f'source="{i}"'))
    hist = "\n".join(f"{r}: {t}" for r, t in (history or [])[-6:])
    prompt = (f"Today is {clock.fmt(clock.now())}.\nConversation so far:\n{hist}\n\n" if hist else
              f"Today is {clock.fmt(clock.now())}.\n")
    prompt += (f"Structured data from MailMind tools:\n{extra_context}\n\n" if extra_context else "")
    prompt += "Sources:\n" + "\n\n".join(sources) + f"\n\nQuestion: {question}"
    try:
        text = llm.chat(
            "Answer the question using ONLY the sources. Cite every fact with [n]. If sources disagree, show both with "
            "their dates and prefer the latest notice. If the answer is not in the sources, reply exactly: "
            f"'{NO_ANSWER}'. Be concise (max 6 bullet points).", prompt, max_tokens=500)
    except LLMUnavailable:
        return None
    if NO_ANSWER.lower()[:30] in text.lower():
        return GroundedAnswer(NO_ANSWER, generator=f"llm:{llm.name}")
    cited = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text) if 1 <= int(n) <= len(chunks)})
    if not cited:
        return None  # ungrounded answer -> caller falls back to extractive
    citations = [_citation(chunks[n - 1]) for n in cited]
    # renumber [n] to the order of citations shown
    mapping = {old: new for new, old in enumerate(cited, 1)}
    text = re.sub(r"\[(\d+)\]", lambda m: f"[{mapping.get(int(m.group(1)), '?')}]", text)
    return GroundedAnswer(text.strip(), citations, [c.snippet for c in citations], True, f"llm:{llm.name}")


def generate_answer(question: str, chunks: list[RetrievedChunk], history=None, extra_context: str = "") -> GroundedAnswer:
    ans = llm_answer(question, chunks, history, extra_context)
    return ans or extractive_answer(question, chunks)
