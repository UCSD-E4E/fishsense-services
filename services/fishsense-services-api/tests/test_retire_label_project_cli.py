"""``fishsense-services-api retire-label-project --kind``: a laser, species or
head/tail project, dry run by default (0092; the Scripps Pier species
projects, 2026-12-21).

The same tool as ``retire-slate-project``, which a kind other than slate
reaches through this command; the dry run prints the frames the next
populate would queue again, and the command that writes the plan.
"""

import re
import shlex

import pytest

from fishsense_services_api.cli import main
from test_label_project_retirement import REASON, _seeded
from test_slate_project_retirement import _rows


@pytest.fixture
def as_owner(owner_url, monkeypatch) -> None:
    monkeypatch.setenv("FISHSENSE_MIGRATION_DATABASE_URL", owner_url)


def _args(number, *more):
    return ["retire-label-project", "--kind", "species", "--tenant", "lab",
            "--mission", str(number), "--reason", REASON, *more]  # fmt: skip


async def test_a_dry_run_then_the_reviewed_plan(owner_engine, as_owner, capsys):
    _, number, _ = await _seeded(owner_engine)

    assert await main(_args(number)) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "retire 1 species project(s)" in out
    assert "project 315963" in out and "2 placeholder(s) superseded" in out
    assert "0 requeued" in out
    command = re.search(r"to write exactly this plan: (.+)", out).group(1)
    words = shlex.split(command)
    assert words[:3] == ["retire-label-project", "--kind", "species"]
    assert await _rows(owner_engine, "SELECT 1 FROM label_studio_projects "
                       "WHERE retired_at IS NOT NULL") == []  # fmt: skip

    assert await main(words) == 0
    out = capsys.readouterr().out
    assert "retired 1 species project(s)" in out
    assert "superseded 2 placeholder(s)" in out


async def test_a_requeue_is_refused_until_allowed(owner_engine, as_owner, capsys):
    _, number, _ = await _seeded(owner_engine, imported=False)

    assert await main(_args(number)) == 1
    assert "queue them again" in capsys.readouterr().err

    assert await main(_args(number, "--allow-requeue")) == 0
    out = capsys.readouterr().out
    assert "2 requeued" in out and "--allow-requeue" in out


async def test_a_template_is_not_offered(owner_engine, as_owner, capsys):
    _, number, _ = await _seeded(owner_engine)

    with pytest.raises(SystemExit):
        await main(_args(number, "--clear-template"))
