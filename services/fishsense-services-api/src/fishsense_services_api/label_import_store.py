"""Labels imported from a Label Studio export by an operator (the owner,
2026-12-21).

The first is the 2025-01-29 Scripps Pier lure experiment (UCSD-E4E/fishsense-
2025-01-29-shallow-lure-experiements): its head/tail and laser labels were
made in the old self-hosted Label Studio, on JPEGs undistorted with
``fsl-07d-lens-raw.pkg``, which is v2's FSL-07 calibration exactly, so the
points are already in our renders' pixels. The orchestrator
(``ops/label_import``) reads the export with the sync's own parsers and this
catalog writes what it planned.

An imported label is ``source = 'import'``. It keeps the export's Label Studio
project and task, so every stage treats the frame as labeled, exactly as a
synced one: stage 0.1 skips a capture whose laser label has a project, and
head/tail populate skips one with a completed live label. The sync only reads
projects that exist in hosted Label Studio, so an old instance's project is
never synced over it (the plan refuses one that exists). Coordinates are
written exactly as given, never adjusted.

The old instance's labeler ids are not hosted Label Studio's, so
``ls_labeler_id`` stays NULL; the export's own task is kept in ``ls_payload``.

All or nothing: one transaction, and a task id another capture already holds
fails it. A label already imported for its (capture, project) is skipped, so
importing again changes nothing.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fishsense_services_api.service_principal import ServicePrincipal

__all__ = [
    "ImportedHeadTail",
    "ImportedLaser",
    "ImportedSpecies",
    "LabelImportCatalog",
]

_TABLES = {
    "laser": "laser_labels",
    "head_tail": "head_tail_labels",
    "species": "species_labels",
}


@dataclass(frozen=True)
class ImportedLaser:
    capture_id: uuid.UUID
    ls_project_id: int
    ls_task_id: int
    completed: bool
    #: In pixels, as the export gave them; None for a task with no keypoint.
    x: float | None
    y: float | None
    label: str | None
    ls_updated_at: datetime | None
    ls_payload: dict[str, Any]


@dataclass(frozen=True)
class ImportedHeadTail:
    capture_id: uuid.UUID
    ls_project_id: int
    ls_task_id: int
    completed: bool
    #: Snout and Fork in pixels: all four, or all None ("Is not a fish").
    head_x: float | None
    head_y: float | None
    tail_x: float | None
    tail_y: float | None
    ls_updated_at: datetime | None
    ls_payload: dict[str, Any]


@dataclass(frozen=True)
class ImportedSpecies:
    """A species label from a rule an owner stated, not a labeler's choice;
    ``ls_payload`` says which rule. It rides on the task it was stated for."""

    capture_id: uuid.UUID
    ls_project_id: int
    ls_task_id: int
    content_of_image: str
    top_three_photos_of_group: bool
    ls_payload: dict[str, Any]


async def _insert(conn: AsyncConnection, table: str, columns: dict) -> bool:
    """One imported label; False when its (capture, project) already has one."""
    names = ", ".join(columns)
    values = ", ".join(
        f"CAST(:{c} AS jsonb)" if c == "ls_payload" else f":{c}" for c in columns
    )
    result = await conn.execute(
        text(f"""
            INSERT INTO {table} (source, {names})
            VALUES ('import', {values})
            ON CONFLICT (tenant_id, capture_id, ls_project_id) DO NOTHING
            """),
        {**columns, "ls_payload": json.dumps(columns["ls_payload"])},
    )
    return result.rowcount > 0


class LabelImportCatalog(ServicePrincipal):
    """The orchestrator's label import, as a member of the tenant."""

    async def captures_by_path(
        self, tenant_id: uuid.UUID, paths: Sequence[str]
    ) -> dict[str, uuid.UUID]:
        """Those of ``paths`` a capture of the tenant is stored at."""
        async with self._tenant(tenant_id) as conn:
            rows = await conn.execute(
                text("""
                    SELECT source_path, id FROM captures
                    WHERE tenant_id = :t AND source_path = ANY(:paths)
                    """),
                {"t": tenant_id, "paths": list(paths)},
            )
            return {r.source_path: r.id for r in rows}

    async def calibration_target_names(self, tenant_id: uuid.UUID) -> set[str]:
        """Every calibration target's current name: a folder's board must be
        one, or the species label it gets would name nothing."""
        async with self._tenant(tenant_id) as conn:
            rows = await conn.execute(
                text("SELECT name FROM current_calibration_targets")
            )
            return set(rows.scalars())

    async def held_task_ids(
        self, tenant_id: uuid.UUID, kind: str, task_ids: Sequence[int]
    ) -> dict[int, uuid.UUID]:
        """Those of ``task_ids`` a label of ``kind`` already holds, and its
        capture: one already imported, or another instance's task by the
        same number."""
        async with self._tenant(tenant_id) as conn:
            rows = await conn.execute(
                text(f"""
                    SELECT ls_task_id, capture_id FROM {_TABLES[kind]}
                    WHERE tenant_id = :t AND ls_task_id = ANY(:ids)
                    """),
                {"t": tenant_id, "ids": list(task_ids)},
            )
            return {r.ls_task_id: r.capture_id for r in rows}

    async def live_in_other_projects(
        self,
        tenant_id: uuid.UUID,
        kind: str,
        ls_project_id: int,
        capture_ids: Sequence[uuid.UUID],
    ) -> dict[uuid.UUID, list[int]]:
        """Those of ``capture_ids`` with a live label of ``kind`` in another
        project, and its projects: a frame someone may label again."""
        async with self._tenant(tenant_id) as conn:
            rows = await conn.execute(
                text(f"""
                    SELECT capture_id,
                           array_agg(DISTINCT ls_project_id ORDER BY ls_project_id)
                               AS projects
                    FROM {_TABLES[kind]}
                    WHERE tenant_id = :t AND capture_id = ANY(:ids)
                      AND NOT superseded AND ls_project_id IS DISTINCT FROM :p
                    GROUP BY capture_id
                    """),
                {"t": tenant_id, "ids": list(capture_ids), "p": ls_project_id},
            )
            return {r.capture_id: list(r.projects) for r in rows}

    async def import_labels(
        self,
        tenant_id: uuid.UUID,
        *,
        laser: Sequence[ImportedLaser],
        head_tail: Sequence[ImportedHeadTail],
        species: Sequence[ImportedSpecies],
    ) -> dict[str, int]:
        """Write them all, or none; the count written of each kind."""
        done = {"laser": 0, "head_tail": 0, "species": 0}
        async with self._tenant(tenant_id) as conn:
            for label in laser:
                done["laser"] += await _insert(conn, "laser_labels", {
                    "tenant_id": tenant_id, "capture_id": label.capture_id,
                    "ls_project_id": label.ls_project_id,
                    "ls_task_id": label.ls_task_id, "completed": label.completed,
                    "x": label.x, "y": label.y, "label": label.label,
                    "ls_updated_at": label.ls_updated_at,
                    "ls_payload": label.ls_payload,
                })  # fmt: skip
            for label in head_tail:
                done["head_tail"] += await _insert(conn, "head_tail_labels", {
                    "tenant_id": tenant_id, "capture_id": label.capture_id,
                    "ls_project_id": label.ls_project_id,
                    "ls_task_id": label.ls_task_id, "completed": label.completed,
                    "head_x": label.head_x, "head_y": label.head_y,
                    "tail_x": label.tail_x, "tail_y": label.tail_y,
                    "ls_updated_at": label.ls_updated_at,
                    "ls_payload": label.ls_payload,
                })  # fmt: skip
            for label in species:
                done["species"] += await _insert(conn, "species_labels", {
                    "tenant_id": tenant_id, "capture_id": label.capture_id,
                    "ls_project_id": label.ls_project_id,
                    "ls_task_id": label.ls_task_id, "completed": True,
                    "content_of_image": label.content_of_image,
                    "top_three_photos_of_group": label.top_three_photos_of_group,
                    "ls_payload": label.ls_payload,
                })  # fmt: skip
        return done
