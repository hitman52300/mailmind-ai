"""Test configuration: isolated temp database / vector store, no LLM (deterministic engines)."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="mailmind-test-"))
os.environ.update({
    "MAILMIND_MODE": "demo",
    "MAILMIND_LLM_PROVIDER": "none",
    "MAILMIND_DATABASE_URL": os.environ.get("MAILMIND_TEST_DATABASE_URL") or f"sqlite:///{(_TMP / 'test.db').as_posix()}",
    "MAILMIND_CHROMA_DIR": str(_TMP / "chroma"),
    "MAILMIND_EMBEDDING_BACKEND": os.environ.get("MAILMIND_EMBEDDING_BACKEND", "hashing"),
    "MAILMIND_LOG_DIR": str(_TMP / "logs"),
    "MAILMIND_TOKEN_ENCRYPTION_KEY": "Wj_4wfv8PjrRaJ5NruaXQw9KJ3c5FTtBpqLfDr7mprs=",
    "MAILMIND_SECRET_KEY": "test-secret",
    # tests create many demo accounts quickly; the demo limits have their own test
    "MAILMIND_DEMO_LOGINS_PER_IP_PER_MINUTE": "100000",
    "MAILMIND_DEMO_LOGINS_PER_MINUTE": "100000",
})
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from backend.database.connection import init_db, session_scope  # noqa: E402
from backend.database.repository import Repository  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _db():
    init_db()
    yield
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(scope="session")
def demo_user() -> int:
    from backend.services.app_service import MailMindService
    return MailMindService.demo_login(load=True)


@pytest.fixture()
def repo(demo_user):
    with session_scope() as s:
        yield Repository(s, demo_user)


@pytest.fixture(scope="session")
def labels() -> dict:
    from backend.services.email_ingestion import load_demo_dataset
    return {e["id"]: e["labels"] for e in load_demo_dataset()["emails"]}


def by_mid(repo, mid):
    return repo.get_email_by_message_id(mid)
