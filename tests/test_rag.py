from backend.rag.answer_generator import NO_ANSWER, extractive_answer
from backend.rag.chunking import chunk_document
from backend.rag.document_processor import to_document
from backend.rag.hybrid_retriever import HybridRetriever, RetrievalFilters
from tests.conftest import by_mid


def _top_mids(repo, q, k=3, **f):
    res = HybridRetriever(repo).retrieve(q, RetrievalFilters(**f) if f else None, k=k)
    return [repo.get_email(r.email_id).gmail_message_id for r in res]


def test_chunks_keep_metadata(repo):
    e = by_mid(repo, "demo-030")
    chunks = chunk_document(to_document(e), size=200, overlap=50)
    assert len(chunks) > 1
    assert all(c.metadata["email_id"] == e.id and c.metadata["subject"] == e.subject for c in chunks)


def test_retrieval_finds_relevant_email(repo):
    assert "demo-030" in _top_mids(repo, "documents required for placement registration")
    assert "demo-008" in _top_mids(repo, "tuition fee payment due date", k=3)
    assert "demo-021" in _top_mids(repo, "end semester examination timetable", k=3)


def test_metadata_filter(repo):
    mids = _top_mids(repo, "interview", k=5, categories=["Placement and Internship"])
    assert mids and all(repo.get_email_by_message_id(m).category == "Placement and Internship" for m in mids)


def test_spam_excluded_by_default(repo):
    assert "demo-013" not in _top_mids(repo, "lottery prize winner", k=5)


def test_no_answer_when_unsupported(repo):
    res = HybridRetriever(repo).retrieve("What is the capital of France?")
    assert extractive_answer("What is the capital of France?", res).answer == NO_ANSWER


def test_answer_has_citations(repo):
    q = "What are the eligibility criteria for the Infosys drive?"
    ans = extractive_answer(q, HybridRetriever(repo).retrieve(q))
    assert ans.citations and any(c.subject.startswith("Infosys") for c in ans.citations)
    assert "6.5" in ans.answer


def test_vector_store_failure_falls_back_to_bm25(repo, monkeypatch):
    r = HybridRetriever(repo)
    def broken(*a, **k):
        raise RuntimeError("chroma down")
    monkeypatch.setattr(r.store, "query", broken)
    res = r.retrieve("hostel room allotment form")
    assert res and repo.get_email(res[0].email_id).gmail_message_id == "demo-038"
    assert "vector" not in res[0].sources


def test_user_isolation_in_retrieval(repo):
    from backend.database.connection import session_scope
    from backend.database.repository import Repository, get_or_create_user
    with session_scope() as s:
        other = get_or_create_user(s, "other@example.com", "Other")
        res = HybridRetriever(Repository(s, other.id)).retrieve("DBMS assignment deadline")
        assert res == []


def test_in_memory_store_rebuilt_after_restart(repo, monkeypatch):
    """The packaged app may run without ChromaDB; its in-memory index must be rebuilt from the database."""
    from backend.rag import hybrid_retriever, vector_store
    mem = vector_store.InMemoryVectorStore()
    monkeypatch.setattr(hybrid_retriever, "get_vector_store", lambda uid: mem)
    r = HybridRetriever(repo)
    assert mem.count() > 0
    hits = r.retrieve("documents required for placement registration", k=3)
    assert any("vector" in h.sources for h in hits)
