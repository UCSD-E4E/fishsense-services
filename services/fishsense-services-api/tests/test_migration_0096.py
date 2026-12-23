"""0096, the sheet margins of a checkerboard: what fishsense-core 4.4.0's board
fit needs beyond the corner grid. The two boards in production get theirs on
the rows they already have, because a new version would expire every refusal
recorded against the board and re-offer those missions. Its own database: the
session's is at head and shared."""

from __future__ import annotations

import asyncio

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer

from fishsense_services_api import migrations

pytestmark = pytest.mark.integration

APP_ROLE = "fishsense_app"
E4E, CALIB_IO = "E4E Checkerboard", "calib.io 18x25 30 mm"
MARGINS = (
    "SELECT margin_left_m, margin_top_m, margin_right_m, margin_bottom_m, notes "
    "FROM calibration_targets WHERE name = :name"
)


async def _all(url, sql, **params):
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return (await conn.execute(text(sql), params)).all()
    finally:
        await engine.dispose()


async def _run(url, sql, **params):
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(sql), params)
    finally:
        await engine.dispose()


async def test_0096_gives_both_boards_their_margins_on_the_rows_they_have():
    with PostgresContainer("postgres:17.10", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        await _run(url, f"CREATE ROLE {APP_ROLE} LOGIN PASSWORD 'x'")
        await migrations.upgrade(url, app_role=APP_ROLE, revision="0095")
        # The E4E board came from the v1 copy, not a migration.
        await _run(
            url,
            "INSERT INTO calibration_targets (name, interior_rows, interior_cols, "
            "pitch_x_m, pitch_y_m, notes) VALUES (:n, 10, 14, 0.04217, 0.04217, 'kept')",
            n=E4E,
        )
        before = await _all(url, "SELECT id, name FROM calibration_targets ORDER BY id")

        await migrations.upgrade(url, app_role=APP_ROLE, revision="0096")

        assert (
            await _all(url, "SELECT id, name FROM calibration_targets ORDER BY id")
            == before
        )
        (e4e,) = await _all(url, MARGINS, name=E4E)
        assert tuple(e4e)[:4] == pytest.approx((0.045, 0.121, 0.032, 0.117))
        assert e4e.notes.startswith("kept") and "margin" in e4e.notes.lower()
        (calib,) = await _all(url, MARGINS, name=CALIB_IO)
        assert tuple(calib)[:4] == pytest.approx((0.027, 0.028, 0.027, 0.034))

        # All four or none: three margins describe no sheet.
        with pytest.raises(IntegrityError, match="margins_together"):
            await _run(
                url,
                "INSERT INTO calibration_targets (name, interior_rows, "
                "interior_cols, pitch_x_m, pitch_y_m, margin_left_m) "
                "VALUES ('half', 3, 4, 0.03, 0.03, 0.01)",
            )

        await asyncio.to_thread(
            command.downgrade, migrations._config(url, APP_ROLE), "0095"
        )
        ((notes,),) = await _all(
            url, "SELECT notes FROM calibration_targets WHERE name = :name", name=E4E
        )
        assert notes == "kept"
