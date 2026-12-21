"""0094, the Scripps Pier lures (2026-12-21): the four lures of the
2025-01-29 shallow-lure experiment become fish models with known lengths,
each saying what its length spans; the downgrade removes them. Its own
database: the session's is at head and shared."""

from __future__ import annotations

import asyncio

import pytest
from alembic import command
from fishsense_services_contracts import taxonomy
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer

from fishsense_services_api import migrations

pytestmark = pytest.mark.integration

APP_ROLE = "fishsense_app"
LURES = {
    "Green Stickbait": 0.154,
    "Gold Minnow": 0.107,
    "Blue Swimbait": 0.092,
    "Clear Shrimp": 0.036,
}


async def _all(url, sql, **params):
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return (await conn.execute(text(sql), params)).all()
    finally:
        await engine.dispose()


async def test_0094_adds_the_lures_and_its_downgrade_removes_them():
    with PostgresContainer("postgres:17.10", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE ROLE {APP_ROLE} LOGIN PASSWORD 'x'"))
        await engine.dispose()
        await migrations.upgrade(url, app_role=APP_ROLE, revision="0094")

        models = await _all(
            url,
            "SELECT name FROM fish_models WHERE name = ANY(:names)",
            names=list(LURES),
        )
        assert {name for (name,) in models} == set(LURES)
        rows = await _all(
            url,
            "SELECT name, known_length_m, is_provisional, notes "
            "FROM current_fish_model_references WHERE name = ANY(:names)",
            names=list(LURES),
        )
        assert {r.name: r.known_length_m for r in rows} == pytest.approx(LURES)
        for row in rows:
            assert not row.is_provisional
            # A labeler's head and tail must land where the length was read.
            assert "spans" in row.notes.lower(), row.name

        await asyncio.to_thread(
            command.downgrade, migrations._config(url, APP_ROLE), "0093"
        )
        assert not await _all(
            url,
            "SELECT 1 FROM fish_model_references WHERE name = ANY(:names)",
            names=list(LURES),
        )
        assert not await _all(
            url,
            "SELECT 1 FROM fish_models WHERE name = ANY(:names)",
            names=list(LURES),
        )


def test_every_lure_is_a_labeled_fish_model():
    """A reference row nobody can label is graded by nobody: the lures must
    be in the shared list the species XML is held to."""
    assert set(LURES) <= set(taxonomy.LABELED_FISH_MODELS)
