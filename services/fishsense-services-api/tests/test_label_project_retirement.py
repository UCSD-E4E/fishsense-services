"""Retiring a mission's laser, species or head/tail Label Studio project on
purpose (0092; the owner, 2026-12-21).

After the Scripps Pier label import, species populate made hosted projects
for frames the import had answered (315961, 315963-315964) or was about to
(315962, 315965-315966). The slate retirement now takes a ``kind``. Pinned
here, beyond what ``test_slate_project_retirement`` pins for slates:

* only the mission's live projects of that kind are retired, with their
  placeholders in that kind's table;
* a placeholder whose frame has no other live label of the kind would be
  drawn into a new project by the next populate: the plan names those frames,
  and is refused unless the operator allows it;
* a template is a slate's: clearing one with another kind is refused;
* the retired project is no longer one the sync reads.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from _slate_calibration_seed import (
    _one,
    capture,
    device_with_camera,
    ls_project,
    mission,
    next_task,
    tenant,
)
from fishsense_services_api.db import tenant_transaction
from fishsense_services_api.label_sync_store import label_studio_projects
from fishsense_services_api.slate_project_retirement import (
    ProjectRetirementRefused,
    apply_project_retirement,
    live_project_ids,
    plan_project_retirement,
)

REASON = "the import answered these frames (owner, 2026-12-21)"


NOON = datetime(2026, 12, 22, 12, tzinfo=UTC)


async def _species(engine, lab, frame, *, project, completed, source="human"):
    return await _one(
        engine,
        "INSERT INTO species_labels (tenant_id, capture_id, source, ls_project_id, "
        "ls_task_id, completed, content_of_image) VALUES (:t, :c, :s, :p, :k, "
        ":done, :content) RETURNING id",
        t=lab, c=frame, s=source, p=project, k=next_task(), done=completed,
        content="Fish Model, Clear Shrimp" if completed else None,
    )  # fmt: skip


async def _seeded(owner_engine, *, imported: bool = True):
    """A lure mission: a species project of two placeholders, each frame also
    answered by an import (project 36), and a laser project left alone."""
    lab = await tenant(owner_engine)
    device, _ = await device_with_camera(owner_engine, lab)
    m = await mission(owner_engine, lab, device=device)
    await ls_project(owner_engine, lab, m, 315963, kind="species", title="#554 Species")
    await ls_project(owner_engine, lab, m, 315959, kind="laser", title="#554 Laser")
    placeholders = []
    for _ in range(2):
        frame = await capture(owner_engine, lab, m)
        placeholders.append(
            await _species(owner_engine, lab, frame, project=315963, completed=False)
        )
        if imported:
            await _species(owner_engine, lab, frame, project=36, completed=True,
                           source="import")  # fmt: skip
    async with owner_engine.connect() as conn:
        number = (await conn.execute(text("SELECT number FROM missions WHERE id = :m"),
                                     {"m": m})).scalar_one()  # fmt: skip
    return lab, number, placeholders


async def _plan(engine, lab, number, **options):
    async with tenant_transaction(engine, lab) as conn:
        return await plan_project_retirement(
            conn, lab, number, REASON, kind="species",
            **{"clear_template": False, "finished": {315963: {}}, **options},
        )  # fmt: skip


async def test_a_species_project_is_retired_and_its_placeholders_superseded(
    owner_engine,
):
    lab, number, placeholders = await _seeded(owner_engine)

    plan = await _plan(owner_engine, lab, number)
    (project,) = plan.projects
    assert (project.ls_project_id, project.title) == (315963, "#554 Species")
    assert sorted(project.placeholders) == sorted(placeholders)
    assert project.requeued == ()

    async with tenant_transaction(owner_engine, lab) as conn:
        applied = await apply_project_retirement(
            conn, lab, number, REASON, kind="species", clear_template=False,
            expect=plan.fingerprint, finished={315963: {}},
        )  # fmt: skip

    assert (applied.projects, applied.placeholders) == (1, 2)
    async with owner_engine.connect() as conn:
        rows = (await conn.execute(text(
            "SELECT ls_project_id, retired_reason FROM label_studio_projects "
            "WHERE retired_at IS NOT NULL"))).all()  # fmt: skip
        superseded = (await conn.execute(text(
            "SELECT count(*) FROM species_labels WHERE superseded "
            "AND superseded_reason = :r"), {"r": REASON})).scalar_one()  # fmt: skip
        imported = (await conn.execute(text(
            "SELECT count(*) FROM species_labels WHERE source = 'import' "
            "AND NOT superseded"))).scalar_one()  # fmt: skip
    assert rows == [(315963, REASON)]  # the laser project is left alone
    assert (superseded, imported) == (2, 2)
    async with tenant_transaction(owner_engine, lab) as conn:
        assert 315963 not in await label_studio_projects(conn, lab, "species")


async def test_a_frame_the_next_populate_would_draw_again_is_refused(owner_engine):
    lab, number, placeholders = await _seeded(owner_engine, imported=False)

    with pytest.raises(ProjectRetirementRefused, match="queue"):
        await _plan(owner_engine, lab, number)

    plan = await _plan(owner_engine, lab, number, allow_requeue=True)
    (project,) = plan.projects
    assert len(project.requeued) == 2


async def test_a_template_is_cleared_only_with_a_slate_project(owner_engine):
    lab, number, _ = await _seeded(owner_engine)

    with pytest.raises(ProjectRetirementRefused, match="slate"):
        await _plan(owner_engine, lab, number, clear_template=True)


async def test_a_kind_with_no_live_project_is_refused(owner_engine):
    lab, number, _ = await _seeded(owner_engine)

    with pytest.raises(ProjectRetirementRefused, match="head_tail"):
        async with tenant_transaction(owner_engine, lab) as conn:
            await plan_project_retirement(
                conn, lab, number, REASON, kind="head_tail", clear_template=False
            )


async def _task(engine, table, label):
    return await _one(engine, f"SELECT ls_task_id FROM {table} WHERE id = :i", i=label)


@pytest.mark.parametrize("kind", ["laser", "head_tail"])
async def test_a_laser_or_head_tail_placeholder_says_why(owner_engine, kind):
    """2026-12-22: only species was tested. The laser and head/tail tables
    took their reasons from a fixed list, so mission 553's plan, reviewed and
    approved, failed on its first placeholder."""
    lab, number, _ = await _seeded(owner_engine)
    table = f"{kind}_labels"
    async with owner_engine.begin() as conn:
        found = (await conn.execute(text(
            "SELECT id FROM missions WHERE number = :n"), {"n": number})).scalar_one()  # fmt: skip
        frame = (await conn.execute(text(
            "SELECT id FROM captures WHERE mission_id = :m LIMIT 1"), {"m": found})).scalar_one()  # fmt: skip
    project = 315959
    if kind == "head_tail":
        project = 316091
        await ls_project(owner_engine, lab, found, project, kind=kind, title="#553")
    label = await _one(
        owner_engine,
        f"INSERT INTO {table} (tenant_id, capture_id, source, ls_project_id, "
        "ls_task_id, completed) VALUES (:t, :c, 'human', :p, :k, false) RETURNING id",
        t=lab, c=frame, p=project, k=next_task(),
    )  # fmt: skip
    options = {
        "kind": kind, "clear_template": False, "allow_requeue": True,
        "finished": {project: {}},
    }  # fmt: skip

    async with tenant_transaction(owner_engine, lab) as conn:
        plan = await plan_project_retirement(conn, lab, number, REASON, **options)
    async with tenant_transaction(owner_engine, lab) as conn:
        await apply_project_retirement(
            conn, lab, number, REASON, expect=plan.fingerprint, **options
        )

    assert await _one(owner_engine, f"SELECT superseded_reason FROM {table} "
                      "WHERE id = :i AND superseded", i=label) == REASON  # fmt: skip


async def test_a_label_finished_but_not_synced_is_refused(owner_engine):
    """2026-12-22: mission 553 had 48 laser labels finished in Label Studio
    and none in the database. A retired project is not synced, so retiring it
    would have left them behind for good."""
    lab, number, (label, _) = await _seeded(owner_engine)
    task = await _task(owner_engine, "species_labels", label)

    with pytest.raises(ProjectRetirementRefused, match="1 .*not synced"):
        await _plan(owner_engine, lab, number, finished={315963: {task: NOON}})


async def test_an_answer_edited_since_its_sync_is_refused(owner_engine):
    """A finished label is kept live, so its latest answer has to be in."""
    lab, number, (label, _) = await _seeded(owner_engine)
    task = await _task(owner_engine, "species_labels", label)
    await _one(
        owner_engine,
        "UPDATE species_labels SET completed = true, ls_updated_at = :at "
        "WHERE id = :i RETURNING id",
        i=label, at=NOON,
    )  # fmt: skip

    synced = await _plan(owner_engine, lab, number, allow_completed=True,
                         finished={315963: {task: NOON}})  # fmt: skip
    assert len(synced.projects[0].completed) == 1
    with pytest.raises(ProjectRetirementRefused, match="1 .*not synced"):
        await _plan(owner_engine, lab, number, allow_completed=True,
                    finished={315963: {task: NOON + timedelta(minutes=1)}})  # fmt: skip


@pytest.mark.parametrize("finished", [None, {}])
async def test_a_plan_that_did_not_ask_label_studio_is_refused(owner_engine, finished):
    lab, number, _ = await _seeded(owner_engine)

    with pytest.raises(ProjectRetirementRefused, match="Label Studio"):
        await _plan(owner_engine, lab, number, finished=finished)


async def test_the_projects_to_ask_label_studio_about(owner_engine):
    lab, number, _ = await _seeded(owner_engine)

    async with tenant_transaction(owner_engine, lab) as conn:
        assert await live_project_ids(conn, lab, number, "species") == [315963]
        assert await live_project_ids(conn, lab, number, "head_tail") == []
