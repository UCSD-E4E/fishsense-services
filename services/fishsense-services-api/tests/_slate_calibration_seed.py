"""Seeding for the slate and calibration stores' tests, as the schema owner.

The v1 suites these port seeded SQLite through SQLModel objects; v2's stores
run raw SQL under RLS, so they are tested on real Postgres and seeded here the
way an admin would, as the owner. Reference rows (slate templates, calibration
targets) are global and are not truncated between tests, so their names are
made unique.
"""

from __future__ import annotations

import itertools
import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

T0 = datetime(2026, 9, 1, tzinfo=UTC)
K = [[2855.29, 0.0, 2031.79], [0.0, 2881.07, 1447.69], [0.0, 0.0, 1.0]]
DISTORTION = [0.1, -0.2, 0.0, 0.0, 0.05]
TEMPLATE_POINTS = [[0.0, 0.0], [2400.0, 0.0], [0.0, 3000.0], [2400.0, 3000.0]]
#: 10.4 cm -- where every sound calibration in the fleet sits.
GOOD_POSITION = [0.0624, 0.0832, 0.0]
#: 2.35 cm -- dive 522's real fitted baseline, the worst of the eight.
BAD_POSITION = [0.0141, 0.0188, 0.0]
AXIS = [0.0, 0.0, 1.0]
SLATE_MARKER = "Slate, Laser on slate"

_tasks = itertools.count(1)


def next_task() -> int:
    """A Label Studio task id no other label in the session holds."""
    return next(_tasks)


async def _one(engine, sql: str, **params):
    async with engine.begin() as conn:
        return (await conn.execute(text(sql), params)).scalar_one()


async def run(engine, sql: str, **params) -> None:
    async with engine.begin() as conn:
        await conn.execute(text(sql), params)


async def tenant(engine, slug: str = "lab") -> uuid.UUID:
    return await _one(
        engine, "INSERT INTO tenants (slug, name) VALUES (:s, :s) RETURNING id", s=slug
    )


async def device_with_camera(
    engine, tenant_id, *, matrix=K, distortion=DISTORTION
) -> tuple[uuid.UUID, uuid.UUID]:
    device = await _one(
        engine,
        "INSERT INTO devices (tenant_id, kind, serial) VALUES (:t, 'lite', :s) "
        "RETURNING id",
        t=tenant_id,
        s=f"TG6-{uuid.uuid4()}",
    )
    calibration = await _one(
        engine,
        "INSERT INTO camera_calibrations (tenant_id, device_id, camera_matrix, "
        "distortion_coefficients) VALUES (:t, :d, :m, :k) RETURNING id",
        t=tenant_id,
        d=device,
        m=json.dumps(matrix),
        k=json.dumps(distortion),
    )
    return device, calibration


async def slate_template(
    engine,
    *,
    dpi: int | None = 300,
    reference_points=TEMPLATE_POINTS,
    source_path: str | None = "slates/H-Slate.pdf",
) -> uuid.UUID:
    return await _one(
        engine,
        "INSERT INTO slate_templates (name, dpi, source_path, reference_points) "
        "VALUES (:n, :dpi, :p, :r) RETURNING id",
        n=f"H-Slate {uuid.uuid4()}",
        dpi=dpi,
        p=source_path,
        r=json.dumps(reference_points),
    )


async def calibration_target(
    engine,
    *,
    name: str | None = None,
    rows: int = 10,
    cols: int = 14,
    pitch_x_m: float = 0.042,
    pitch_y_m: float = 0.042,
    margins: tuple[float, float, float, float] | None = (0.045, 0.121, 0.032, 0.117),
    valid_from: datetime = T0,
) -> uuid.UUID:
    left, top, right, bottom = margins or (None,) * 4
    return await _one(
        engine,
        "INSERT INTO calibration_targets (name, interior_rows, interior_cols, "
        "pitch_x_m, pitch_y_m, margin_left_m, margin_top_m, margin_right_m, "
        "margin_bottom_m, valid_from) "
        "VALUES (:n, :r, :c, :px, :py, :ml, :mt, :mr, :mb, :v) RETURNING id",
        ml=left,
        mt=top,
        mr=right,
        mb=bottom,
        n=name or f"E4E Checkerboard {uuid.uuid4()}",
        r=rows,
        c=cols,
        px=pitch_x_m,
        py=pitch_y_m,
        v=valid_from,
    )


async def mission(
    engine,
    tenant_id,
    *,
    priority: str = "high",
    slate=None,
    target=None,
    device=None,
    source=None,
    created_at: datetime | None = None,
    name: str | None = None,
    v1_id: int | None = None,
) -> uuid.UUID:
    return await _one(
        engine,
        "INSERT INTO missions (tenant_id, source_path, name, started_at, priority, "
        "slate_template_id, calibration_target_id, device_id, "
        "calibration_source_mission_id, created_at, v1_id, port, port_source) "
        "VALUES (:t, :p, :n, :at, :pr, :s, :g, :dev, :src, coalesce(:c, now()), "
        # Behind the corrective optic, as every production mission is (2b-2).
        ":v1, 'corrective_optic', 'operator') RETURNING id",
        t=tenant_id,
        p=f"/dives/{uuid.uuid4()}",
        n=name,
        at=T0,
        pr=priority,
        s=slate,
        g=target,
        dev=device,
        src=source,
        c=created_at,
        v1=v1_id,
    )


async def capture(
    engine,
    tenant_id,
    mission_id,
    *,
    canonical: bool = True,
    checksum: str | None = None,
    v1_id: int | None = None,
    captured_at: datetime = T0,
) -> uuid.UUID:
    return await _one(
        engine,
        "INSERT INTO captures (tenant_id, mission_id, source_path, captured_at, "
        "checksum, is_canonical, v1_id) VALUES (:t, :d, :p, :at, :k, :c, :v1) "
        "RETURNING id",
        t=tenant_id,
        d=mission_id,
        p=f"/frames/{uuid.uuid4()}.ORF",
        at=captured_at,
        k=checksum or uuid.uuid4().hex,
        c=canonical,
        v1=v1_id,
    )


async def species(
    engine,
    tenant_id,
    capture_id,
    *,
    content: str | None = SLATE_MARKER,
    superseded: bool = False,
    project: int | None = 70,
) -> uuid.UUID:
    return await _one(
        engine,
        "INSERT INTO species_labels (tenant_id, capture_id, source, ls_project_id, "
        "ls_task_id, completed, superseded, content_of_image) VALUES (:t, :c, "
        "'human', :p, :k, true, :s, :content) RETURNING id",
        t=tenant_id,
        c=capture_id,
        p=project,
        k=next_task() if project is not None else None,
        s=superseded,
        content=content,
    )


async def slate_label(
    engine,
    tenant_id,
    capture_id,
    *,
    project: int | None = 66,
    task: int | None = None,
    completed: bool = False,
    superseded: bool = False,
    needs_reprocess: bool = False,
    reference_points=None,
    skipped_points=None,
    ls_updated_at: datetime | None = None,
    source: str = "human",
    detected_by: uuid.UUID | None = None,
    superseded_reason: str | None = None,
) -> uuid.UUID:
    """`detected_by`: the slate presence prediction that queued the frame;
    `superseded_reason`: why it was retired on purpose (0077), which
    supersedes it."""
    return await _one(
        engine,
        "INSERT INTO slate_labels (tenant_id, capture_id, source, ls_project_id, "
        "ls_task_id, completed, superseded, superseded_reason, needs_reprocess, "
        "reference_points, skipped_points, ls_updated_at, "
        "slate_presence_prediction_id) VALUES (:t, :c, :src, :p, :k, :done, "
        ":gone, :why, :flag, :refs, :skip, :at, :detected) RETURNING id",
        detected=detected_by,
        t=tenant_id,
        c=capture_id,
        src=source,
        p=project,
        k=(task or next_task()) if project is not None else None,
        done=completed,
        gone=superseded or superseded_reason is not None,
        why=superseded_reason,
        flag=needs_reprocess,
        refs=None if reference_points is None else json.dumps(reference_points),
        skip=None if skipped_points is None else json.dumps(skipped_points),
        at=ls_updated_at,
    )


async def laser_label(
    engine,
    tenant_id,
    capture_id,
    *,
    x: float | None = 100.0,
    y: float | None = 200.0,
    superseded: bool = False,
    completed: bool = True,
    ls_updated_at: datetime | None = None,
    project: int | None = 73,
    v1_id: int | None = None,
) -> uuid.UUID:
    return await _one(
        engine,
        "INSERT INTO laser_labels (tenant_id, capture_id, source, ls_project_id, "
        "ls_task_id, completed, superseded, x, y, ls_updated_at, v1_id) VALUES "
        "(:t, :c, 'human', :p, :k, :done, :gone, :x, :y, :at, :v1) RETURNING id",
        t=tenant_id,
        c=capture_id,
        p=project,
        k=next_task() if project is not None else None,
        done=completed,
        gone=superseded,
        x=x,
        y=y,
        at=ls_updated_at,
        v1=v1_id,
    )


async def laser_calibration(
    engine,
    tenant_id,
    mission_id,
    *,
    outcome: str = "accepted",
    position=GOOD_POSITION,
    producer: str | None = "slate",
    refusal_reason: str | None = None,
    inputs_as_of: datetime | None = None,
    slate_template_id=None,
    calibration_target_id=None,
    v1_refusal_dive_id: int | None = None,
) -> uuid.UUID:
    accepted = outcome == "accepted"
    return await _one(
        engine,
        "INSERT INTO laser_calibrations (tenant_id, mission_id, producer, outcome, "
        "laser_position, laser_axis, refusal_reason, inputs_as_of, "
        "slate_template_id, calibration_target_id, v1_refusal_dive_id) VALUES "
        "(:t, :d, :p, :o, :pos, :axis, :r, :at, :s, :g, :v1) RETURNING id",
        t=tenant_id,
        d=mission_id,
        p=producer,
        o=outcome,
        pos=json.dumps(position) if accepted else None,
        axis=json.dumps(AXIS) if accepted else None,
        r=None if accepted else (refusal_reason or "implausible baseline"),
        at=inputs_as_of,
        s=slate_template_id,
        g=calibration_target_id,
        v1=v1_refusal_dive_id,
    )


def later(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


async def slate_presence(
    engine,
    tenant_id,
    capture_id,
    *,
    probability: float | None = 0.97,
    model_version: int = 1,
    **columns,
) -> uuid.UUID:
    """A slate detector prediction, with version 1's provenance; None is an
    abstention (`decode_failed`). `columns` override any column."""
    values = {
        "tenant_id": tenant_id,
        "capture_id": capture_id,
        "status": "decode_failed" if probability is None else "predicted",
        "probability": probability,
        "model_name": "slate-detector",
        "model_version": model_version,
        "weights_sha256": PRESENCE_SHA,
        "core_version": "4.1.0",
        "processor_version": "0.1.2",
        "decode_config": "production",
        "rectified": True,
        "input_width": 1024,
        "input_height": 768,
        "render": json.dumps({"decode_config": "production", "tta": "hflip"}),
        "predicted_at": T0,
        **columns,
    }
    names = ", ".join(values)
    params = ", ".join(
        "CAST(:render AS jsonb)" if name == "render" else f":{name}" for name in values
    )
    return await _one(
        engine,
        f"INSERT INTO slate_presence_predictions ({names}) VALUES ({params}) "
        "RETURNING id",
        **values,
    )


PRESENCE_SHA = "b8d377ba22d155e7056a5e9ae747fdd0970c7c73dee981bbee17d95c8156cf78"


async def zoom(engine, capture_id, focal_length_mm: float = 18.0) -> None:
    """The frame was shot zoomed in (EXIF 0x920A, 0069): its intrinsics are
    not the camera calibration's, which is at the TG-6's 4.5 mm wide end."""
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE captures SET focal_length_mm = :f WHERE id = :c"),
            {"f": focal_length_mm, "c": capture_id},
        )


async def beam_moved_after(engine, capture_id) -> None:
    """The laser moved after this frame (0073): its mission's frames captured
    later belong to another aim."""
    async with engine.begin() as conn:
        await conn.execute(
            text("""
                INSERT INTO mission_beam_moves (tenant_id, mission_id, moved_after,
                                                moved_before, detector_version)
                SELECT tenant_id, mission_id, captured_at,
                       captured_at + interval '1 second', 'test'
                FROM captures WHERE id = :c
                """),
            {"c": capture_id},
        )


async def ls_project(
    engine,
    tenant_id,
    mission_id,
    ls_project_id: int,
    *,
    kind: str = "slate",
    title: str | None = None,
    retired_reason: str | None = None,
) -> None:
    """A recorded Label Studio project (0020); `retired_reason` retires it
    (0092)."""
    await run(
        engine,
        "INSERT INTO label_studio_projects (tenant_id, mission_id, kind, "
        "ls_project_id, title, retired_at, retired_reason) VALUES (:t, :m, :k, "
        ":p, :title, CASE WHEN CAST(:why AS text) IS NULL THEN NULL "
        "ELSE now() END, :why)",
        t=tenant_id,
        m=mission_id,
        k=kind,
        p=ls_project_id,
        title=title if title is not None else f"Reef #{ls_project_id} - Slate",
        why=retired_reason,
    )
