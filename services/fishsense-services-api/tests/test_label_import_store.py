"""Labels imported from a Label Studio export (the owner, 2026-12-21: the
2025-01-29 Scripps Pier lure experiment's head/tail and laser labels).

Those labels were made in 2025, in the old self-hosted Label Studio, on JPEGs
undistorted with the very calibration v2 renders with. The orchestrator reads
the export with the sync's own parsers (``ops/label_import``) and this store
writes what it planned. Pinned here:

* an imported label is ``source = 'import'`` and keeps its Label Studio
  project and task, so every stage treats the frame as labeled, as a synced
  one; its coordinates are stored exactly as given;
* importing again changes nothing;
* a task id another capture already holds is refused, and nothing is written;
* the plan can find captures by path and see which already hold a live label
  of the same kind in another project;
* the catalog acts only as a member of the tenant.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from fishsense_services_api.label_import_store import (
    ImportedHeadTail,
    ImportedLaser,
    ImportedSpecies,
    LabelImportCatalog,
)
from fishsense_services_api.service_principal import NotAMember

ORCHESTRATOR = "service:orchestrator"
T0 = datetime(2025, 1, 29, 16, 20, tzinfo=UTC)
ROOT = "/fishsense_data/2025.01.29.FishSense NIWC.Scripps Pier/ED-00"
PAYLOAD = {"source": "repo@2c665e08 head_tail.json", "task": {"id": 139150}}


@pytest.fixture
async def tenants(seed_memberships):
    return await seed_memberships({ORCHESTRATOR: {"lab": "member"}})


@pytest.fixture
def catalog(app_engine):
    return LabelImportCatalog(app_engine, sub=ORCHESTRATOR)


async def _frames(owner_engine, tenant, n=2) -> list[uuid.UUID]:
    async with owner_engine.begin() as conn:
        mission = (
            await conn.execute(
                text(
                    "INSERT INTO missions (tenant_id, source_path, started_at) "
                    "VALUES (:t, :p, :at) RETURNING id"
                ),
                {"t": tenant, "p": f"{ROOT}/Lure 1 Depth 1", "at": T0},
            )
        ).scalar_one()
        ids = []
        for i in range(n):
            ids.append(
                (
                    await conn.execute(
                        text(
                            "INSERT INTO captures (tenant_id, mission_id, "
                            "source_path, captured_at, checksum, is_canonical) "
                            "VALUES (:t, :m, :p, :at, :sum, true) RETURNING id"
                        ),
                        {
                            "t": tenant,
                            "m": mission,
                            "p": f"{ROOT}/Lure 1 Depth 1/P12900{40 + i}.ORF",
                            "at": T0,
                            "sum": f"{i:032x}",
                        },
                    )
                ).scalar_one()
            )
    return ids


def _laser(capture, task=136743, x=1781.77, y=728.92):
    return ImportedLaser(
        capture_id=capture,
        ls_project_id=34,
        ls_task_id=task,
        completed=True,
        x=x,
        y=y,
        label="laser",
        ls_updated_at=T0,
        ls_payload=PAYLOAD,
    )


def _head_tail(capture, task=139150, points=(1779.0, 366.9, 1912.4, 1676.2)):
    head_x, head_y, tail_x, tail_y = points or (None,) * 4
    return ImportedHeadTail(
        capture_id=capture,
        ls_project_id=36,
        ls_task_id=task,
        completed=True,
        head_x=head_x,
        head_y=head_y,
        tail_x=tail_x,
        tail_y=tail_y,
        ls_updated_at=T0,
        ls_payload=PAYLOAD,
    )


def _species(capture, task=139150):
    return ImportedSpecies(
        capture_id=capture,
        ls_project_id=36,
        ls_task_id=task,
        content_of_image="Fish Model, Green Stickbait",
        top_three_photos_of_group=True,
        ls_payload={"rule": "the owner, 2026-12-21"},
    )


async def _rows(owner_engine, table, columns):
    async with owner_engine.connect() as conn:
        return (
            await conn.execute(text(f"SELECT {columns} FROM {table} ORDER BY number"))
        ).all()


async def test_imported_labels_keep_their_task_and_points_exactly(
    tenants, catalog, owner_engine
):
    capture, _ = await _frames(owner_engine, tenants["lab"])

    done = await catalog.import_labels(
        tenants["lab"],
        laser=[_laser(capture)],
        head_tail=[_head_tail(capture)],
        species=[_species(capture)],
    )

    assert done == {"laser": 1, "head_tail": 1, "species": 1}
    (laser,) = await _rows(
        owner_engine,
        "laser_labels",
        "source, ls_project_id, ls_task_id, completed, superseded, x, y, label, "
        "ls_labeler_id, ls_payload",
    )
    assert tuple(laser) == (
        "import", 34, 136743, True, False, 1781.77, 728.92, "laser", None, PAYLOAD
    )  # fmt: skip
    (head_tail,) = await _rows(
        owner_engine,
        "head_tail_labels",
        "source, ls_project_id, ls_task_id, completed, head_x, head_y, tail_x, tail_y",
    )
    assert tuple(head_tail) == ("import", 36, 139150, True, 1779.0, 366.9, 1912.4, 1676.2)  # fmt: skip
    (species,) = await _rows(
        owner_engine,
        "species_labels",
        "source, ls_project_id, ls_task_id, completed, content_of_image, "
        "top_three_photos_of_group",
    )
    assert tuple(species) == (
        "import", 36, 139150, True, "Fish Model, Green Stickbait", True
    )  # fmt: skip


async def test_a_not_a_fish_answer_is_a_completed_label_with_no_points(
    tenants, catalog, owner_engine
):
    """As sync records it: the task was answered, with no keypoints."""
    capture, _ = await _frames(owner_engine, tenants["lab"])

    await catalog.import_labels(
        tenants["lab"], laser=[], head_tail=[_head_tail(capture, points=None)],
        species=[],
    )  # fmt: skip

    (row,) = await _rows(owner_engine, "head_tail_labels", "completed, head_x, tail_y")
    assert tuple(row) == (True, None, None)


async def test_importing_again_changes_nothing(tenants, catalog, owner_engine):
    capture, _ = await _frames(owner_engine, tenants["lab"])
    labels = dict(laser=[_laser(capture)], head_tail=[_head_tail(capture)],
                  species=[_species(capture)])  # fmt: skip
    await catalog.import_labels(tenants["lab"], **labels)

    again = await catalog.import_labels(tenants["lab"], **labels)

    assert again == {"laser": 0, "head_tail": 0, "species": 0}
    for table in ("laser_labels", "head_tail_labels", "species_labels"):
        assert len(await _rows(owner_engine, table, "id")) == 1


async def test_a_task_another_capture_holds_is_refused_and_nothing_is_written(
    tenants, catalog, owner_engine
):
    first, second = await _frames(owner_engine, tenants["lab"])
    await catalog.import_labels(
        tenants["lab"], laser=[_laser(first)], head_tail=[], species=[]
    )

    with pytest.raises(IntegrityError):
        # The second frame's head/tail is fine; its laser reuses the first
        # frame's task. All or nothing: the head/tail is not written either.
        await catalog.import_labels(
            tenants["lab"],
            laser=[_laser(second, task=136743)],
            head_tail=[_head_tail(second)],
            species=[],
        )

    assert len(await _rows(owner_engine, "laser_labels", "id")) == 1
    assert not await _rows(owner_engine, "head_tail_labels", "id")


async def test_the_plan_finds_captures_by_path(tenants, catalog, owner_engine):
    first, second = await _frames(owner_engine, tenants["lab"])

    found = await catalog.captures_by_path(
        tenants["lab"],
        [f"{ROOT}/Lure 1 Depth 1/P1290040.ORF", f"{ROOT}/Lure 1 Depth 1/P1290041.ORF",
         f"{ROOT}/Lure 1 Depth 1/P1299999.ORF"],
    )  # fmt: skip

    assert found == {
        f"{ROOT}/Lure 1 Depth 1/P1290040.ORF": first,
        f"{ROOT}/Lure 1 Depth 1/P1290041.ORF": second,
    }


async def test_the_plan_sees_task_ids_already_held(tenants, catalog, owner_engine):
    capture, _ = await _frames(owner_engine, tenants["lab"])
    await catalog.import_labels(
        tenants["lab"], laser=[_laser(capture)], head_tail=[], species=[]
    )

    held = await catalog.held_task_ids(tenants["lab"], "laser", [136743, 1])

    assert held == {136743: capture}


async def test_the_plan_sees_live_labels_in_other_projects(
    tenants, catalog, owner_engine
):
    """Mission 544's frames already have pending hosted laser tasks."""
    first, second = await _frames(owner_engine, tenants["lab"])
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO laser_labels (tenant_id, capture_id, source, "
                "ls_project_id, ls_task_id) VALUES (:t, :c, 'human', 315853, 9)"
            ),
            {"t": tenants["lab"], "c": first},
        )

    elsewhere = await catalog.live_in_other_projects(
        tenants["lab"], "laser", 34, [first, second]
    )

    assert elsewhere == {first: [315853]}


async def test_the_catalog_acts_only_as_a_member(owner_engine, app_engine, tenants):
    async with owner_engine.begin() as conn:
        other = (
            await conn.execute(
                text("INSERT INTO tenants (slug, name) VALUES ('reef', 'reef') "
                     "RETURNING id")  # fmt: skip
            )
        ).scalar_one()
    catalog = LabelImportCatalog(app_engine, sub=ORCHESTRATOR)

    with pytest.raises(NotAMember):
        await catalog.captures_by_path(other, [f"{ROOT}/x.ORF"])


async def test_the_plan_reads_the_calibration_targets_by_name(tenants, catalog):
    """A folder's board must be a target that exists (0093 seeds this one)."""
    names = await catalog.calibration_target_names(tenants["lab"])

    assert "calib.io 18x25 30 mm" in names
