"""0091, the calib.io checkerboard (2026-12-20): the board used for the
2025-01-29 Scripps Pier laser calibration becomes a calibration target, at
its printed geometry; the downgrade removes it. Its own database: the
session's is at head and shared."""

from __future__ import annotations

import asyncio

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer

from fishsense_services_api import migrations

pytestmark = pytest.mark.integration

APP_ROLE = "fishsense_app"
NAME = "calib.io 18x25 30 mm"


async def _all(url, sql, **params):
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return (await conn.execute(text(sql), params)).all()
    finally:
        await engine.dispose()


async def test_0091_adds_the_calib_io_board_and_its_downgrade_removes_it():
    with PostgresContainer("postgres:17.10", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE ROLE {APP_ROLE} LOGIN PASSWORD 'x'"))
        await engine.dispose()
        await migrations.upgrade(url, app_role=APP_ROLE, revision="0091")

        rows = await _all(
            url,
            "SELECT interior_rows, interior_cols, pitch_x_m, pitch_y_m, notes "
            "FROM current_calibration_targets WHERE name = :name",
            name=NAME,
        )
        assert len(rows) == 1
        interior_rows, interior_cols, pitch_x, pitch_y, notes = rows[0]
        # 18 x 25 squares is 17 x 24 interior corners, which is what OpenCV
        # finds; the shorter side is rows, as on the E4E board (10 x 14).
        assert (interior_rows, interior_cols) == (17, 24)
        assert (pitch_x, pitch_y) == pytest.approx((0.030, 0.030))
        # The pitch is the printed label's, not a measurement: the row says so.
        assert "printed" in notes.lower() and "not measured" in notes.lower()

        await asyncio.to_thread(
            command.downgrade, migrations._config(url, APP_ROLE), "0090"
        )
        assert not await _all(
            url, "SELECT 1 FROM calibration_targets WHERE name = :name", name=NAME
        )
