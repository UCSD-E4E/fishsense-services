"""Retiring a mission's laser, species or head/tail Label Studio project::

    docker compose ... run --rm --entrypoint python smoke \\
        -m fishsense_services_orchestrator.ops.retire_label_project \\
        --kind laser --tenant lab --mission 553 --reason '...'

A dry run by default; it prints the command that writes the plan, whose words
go after the module's name again.

The command, its plan and its writes are the API package's
(``slate_project_retirement``); only this package can ask Label Studio which
tasks are finished. A retired project is not synced, so a label finished there
and not synced yet would never arrive: on 2026-12-22 a dry run called mission
553's 48 finished laser labels unfinished placeholders.

Runs on the orchestrator's image with the owner's DSN: the ``smoke`` service
has both.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Sequence

from fishsense_services_api.cli import main as api_main
from fishsense_services_api.slate_project_retirement import FinishedTasks
from fishsense_services_orchestrator.labels.label_studio import (
    LabelStudioClient,
    LabelStudioSettings,
)

__all__ = ["finished_tasks", "main", "run"]

COMMAND = "retire-label-project"


def _no_heartbeat() -> None:
    """A command has no activity to heartbeat."""


async def finished_tasks(
    client: LabelStudioClient, project_ids: Sequence[int]
) -> FinishedTasks:
    """Per project, its finished tasks (what the sync calls completed) and
    when each last changed. A project that can't be listed raises."""
    return {
        project_id: {
            task.id: task.updated_at
            for task in await client.list_tasks(project_id, beat=_no_heartbeat)
            if task.is_labeled
        }
        for project_id in project_ids
    }


def _client() -> LabelStudioClient:
    return LabelStudioClient.from_settings(LabelStudioSettings())


async def main(argv: Sequence[str]) -> int:
    words = list(argv)
    if words[:1] == [COMMAND]:
        words = words[1:]

    async def lookup(project_ids: Sequence[int]) -> FinishedTasks:
        return await finished_tasks(_client(), project_ids)

    return await api_main([COMMAND, *words], finished_tasks=lookup)


def run(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(main(sys.argv[1:] if argv is None else argv)))


if __name__ == "__main__":
    run()
