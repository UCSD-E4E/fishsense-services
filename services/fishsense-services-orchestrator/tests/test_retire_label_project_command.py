"""``ops.retire_label_project``: the API package's command, given what Label
Studio says is finished (2026-12-22, mission 553's 48 unsynced labels)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from fishsense_services_orchestrator.labels import label_studio
from fishsense_services_orchestrator.labels.label_studio import (
    LabelStudioClient,
    LabelStudioTask,
)
from fishsense_services_orchestrator.ops import retire_label_project as sut

NOON = datetime(2026, 12, 22, 12, tzinfo=UTC)


class _Client:
    async def list_tasks(self, project_id, *, beat):
        beat()  # nothing to heartbeat to: a command, not an activity
        return {
            316092: [
                LabelStudioTask(id=1, is_labeled=True, updated_at=NOON),
                LabelStudioTask(id=2, is_labeled=False, updated_at=NOON),
            ],
            316243: [],
        }[project_id]


async def test_only_finished_tasks_are_answered_and_every_project_is():
    answered = await sut.finished_tasks(_Client(), [316092, 316243])

    assert answered == {316092: {1: NOON}, 316243: {}}


async def test_the_command_is_the_apis_with_the_lookup(monkeypatch):
    seen = {}

    async def api_main(argv, *, finished_tasks):
        seen["argv"] = argv
        seen["finished"] = await finished_tasks([316092])
        return 1

    monkeypatch.setattr(sut, "api_main", api_main)
    monkeypatch.setattr(sut, "_client", _Client)

    assert await sut.main(["--kind", "laser", "--mission", "553"]) == 1
    assert seen["argv"] == ["retire-label-project", "--kind", "laser",
                            "--mission", "553"]  # fmt: skip
    assert seen["finished"] == {316092: {1: NOON}}


async def test_the_dry_runs_own_command_can_be_pasted_back(monkeypatch):
    """The dry run prints it with its leading ``retire-label-project``."""

    async def api_main(argv, **_):
        return argv.count("retire-label-project")

    monkeypatch.setattr(sut, "api_main", api_main)
    monkeypatch.setattr(sut, "_client", _Client)

    assert await sut.main(["retire-label-project", "--kind", "laser"]) == 1


async def test_a_slow_listing_outside_an_activity_does_not_heartbeat(monkeypatch):
    """`activity.heartbeat` raises outside an activity."""
    import time  # pylint: disable=import-outside-toplevel
    from types import SimpleNamespace  # pylint: disable=import-outside-toplevel

    monkeypatch.setattr(label_studio, "_LISTING_HEARTBEAT_INTERVAL_SECONDS", 0.01)

    def slow(project):
        time.sleep(0.1)
        return [SimpleNamespace(id=project, is_labeled=True, updated_at=NOON)]

    client = LabelStudioClient(SimpleNamespace(tasks=SimpleNamespace(list=slow)))

    assert await sut.finished_tasks(client, [7]) == {7: {7: NOON}}


def test_the_module_runs_as_a_command():
    with pytest.raises(SystemExit) as stopped:
        sut.run(["--help"])
    assert stopped.value.code == 0
