"""0097: a laser or head/tail label's superseded_reason is any words, not one of
a fixed list (a retired project's placeholders, 2026-12-22), but never blank;
the downgrade puts the lists back. Its own database: the session's is at head
and shared."""

from __future__ import annotations

# Alembic's own config, for the downgrade.
# pylint: disable=protected-access

import asyncio

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer

from fishsense_services_api import migrations

pytestmark = pytest.mark.integration

APP_ROLE = "fishsense_app"


async def _checks(url: str) -> dict[str, str]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return dict((await conn.execute(text("""
                SELECT conrelid::regclass::text, pg_get_constraintdef(oid)
                FROM pg_constraint
                WHERE conname IN ('laser_labels_superseded_reason_check',
                                  'head_tail_labels_superseded_reason_check')
                """))).all())  # fmt: skip
    finally:
        await engine.dispose()


async def test_0097_frees_the_reason_and_the_downgrade_restores_the_lists():
    with PostgresContainer("postgres:17.10", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE ROLE {APP_ROLE} LOGIN PASSWORD 'x'"))
        await engine.dispose()

        await migrations.upgrade(url, app_role=APP_ROLE, revision="0096")
        before = await _checks(url)
        assert "validator_3sigma" in before["laser_labels"]
        assert "'review'" in before["head_tail_labels"]

        await migrations.upgrade(url, app_role=APP_ROLE, revision="0097")
        after = await _checks(url)
        assert set(after) == {"laser_labels", "head_tail_labels"}
        for check in after.values():
            assert "btrim(superseded_reason)" in check and "review" not in check

        await asyncio.to_thread(
            command.downgrade, migrations._config(url, APP_ROLE), "0096"
        )
        assert await _checks(url) == before
