"""Alembic migrations must produce exactly the schema the models describe.

Runs on SQLite, and also on PostgreSQL when TEST_POSTGRES_URL is set (CI does this), e.g.
TEST_POSTGRES_URL=postgresql+asyncpg://rag:rag@localhost:5432/rag_test
"""

import asyncio
import os

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from app import db


def _diff(url: str) -> list:
    async def run():
        engine = db.make_engine(url)
        async with engine.connect() as conn:
            diff = await conn.run_sync(
                lambda sync_conn: compare_metadata(MigrationContext.configure(sync_conn), db.Base.metadata)
            )
        await engine.dispose()
        return diff

    return asyncio.run(run())


def _tables(url: str) -> set[str]:
    async def run():
        engine = db.make_engine(url)
        async with engine.connect() as conn:
            names = await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names())
        await engine.dispose()
        return set(names)

    return asyncio.run(run())


@pytest.fixture(params=["sqlite", "postgres"])
def database_url(request, tmp_path):
    if request.param == "sqlite":
        return f"sqlite+aiosqlite:///{(tmp_path / 'm.db').as_posix()}"
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL not set")
    command.downgrade(db.alembic_config(url), "base")  # start from an empty schema
    return url


def test_migrations_match_models(database_url):
    asyncio.run(db.run_migrations(database_url))
    assert _diff(database_url) == []


def test_downgrade_and_upgrade_again(database_url):
    url = database_url
    cfg = db.alembic_config(url)
    command.upgrade(cfg, "head")
    assert {"users", "documents", "conversations", "messages"} <= _tables(url)
    command.downgrade(cfg, "base")
    assert _tables(url) == {"alembic_version"}
    command.upgrade(cfg, "head")
    assert _diff(url) == []
