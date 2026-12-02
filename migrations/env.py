"""Alembic environment: uses MailMind's settings and ORM metadata."""
from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from config import get_settings
from backend.database.connection import normalize_url
from backend.database.models import Base

target_metadata = Base.metadata


def render_item(type_, obj, autogen_context):  # noqa: ANN001
    """Render MailMind's UTCDateTime (a DateTime wrapper) as plain sa.DateTime in migration files."""
    if type_ == "type" and type(obj).__name__ == "UTCDateTime":
        return "sa.DateTime()"
    return False


def _url() -> str:
    return normalize_url(get_settings().database_url)


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True,
                      render_as_batch=True, compare_type=True, render_item=render_item)
    with context.begin_transaction():
        context.run_migrations()


def _run(connection) -> None:  # noqa: ANN001
    # render_as_batch lets ALTER TABLE migrations work on SQLite too
    context.configure(connection=connection, target_metadata=target_metadata,
                      render_as_batch=True, compare_type=True, render_item=render_item)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    external = context.config.attributes.get("connection")
    if external is not None:  # called from the app (backend.database.connection.migrate)
        _run(external)
        return
    url = _url()
    if url.startswith("sqlite:///"):
        from pathlib import Path
        Path(url.replace("sqlite:///", "")).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        _run(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
