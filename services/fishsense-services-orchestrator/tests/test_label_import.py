"""The Label Studio export import's activities (the owner, 2026-12-21).

Pinned here, with a fake catalog and Label Studio:

* the dry run writes nothing and reports by folder, unmatched images, frames
  with live labels elsewhere, and labels already imported;
* the import is refused, before anything is written, when the orchestrator is
  no member, a folder's model is not a labeled fish model, a task id is held
  by another capture, or an export's project exists in hosted Label Studio
  (the sync would read it over the imported labels);
* an apply writes only the plan it names, and only what is not already there.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment

from fishsense_services_orchestrator.ops.label_import.activities import (
    LabelImportActivities,
)
from fishsense_services_orchestrator.ops.label_import.contracts import (
    LabelImportRequest,
)

TASKS = json.loads(
    (Path(__file__).parent / "fixtures" / "label_import_scripps_tasks.json").read_text()
)
PREFIX = (
    "https://e4e-nas.ucsd.edu:6021/label_studio/2025-01-29_fs_data/processed_lasers/"
)
ROOT = "/fishsense_data/2025.01.29.FishSense NIWC.Scripps Pier/ED-00"
LAB = uuid.UUID(int=100)
CAPTURES = {
    f"{ROOT}/Lure 1 Depth 1/P1290047.ORF": uuid.UUID(int=1),
    f"{ROOT}/Lure 1 Depth 2/P1290210.ORF": uuid.UUID(int=2),
    f"{ROOT}/Laser Calibration/P1290001.ORF": uuid.UUID(int=3),
}


class FakeCatalog:
    def __init__(self, *, member=True, held=None, elsewhere=None):
        self.member = member
        self.held = held or {}
        self.elsewhere = elsewhere or {}
        self.written = None

    async def calibration_target_names(self, tenant_id):
        return {"calib.io 18x25 30 mm", "E4E Checkerboard"}

    async def resolve_tenant(self, slug):
        return LAB if self.member and slug == "lab" else None

    async def captures_by_path(self, tenant_id, paths):
        return {p: CAPTURES[p] for p in paths if p in CAPTURES}

    async def held_task_ids(self, tenant_id, kind, task_ids):
        return {t: c for (k, t), c in self.held.items() if k == kind and t in task_ids}

    async def live_in_other_projects(self, tenant_id, kind, project, capture_ids):
        return {c: p for (k, c), p in self.elsewhere.items() if k == kind}

    async def import_labels(self, tenant_id, *, laser, head_tail, species):
        self.written = {"laser": laser, "head_tail": head_tail, "species": species}
        return {k: len(v) for k, v in self.written.items()}


class FakeLabelStudio:
    def __init__(self, existing=()):
        self.existing = set(existing)

    async def project_exists(self, project_id):
        return project_id in self.existing


def _request(**changes):
    args = dict(
        tenant="lab",
        dataset_path=ROOT,
        image_url_prefix=PREFIX,
        source="repo@2c665e08",
        head_tail_export=[TASKS["head_tail_points"], TASKS["head_tail_not_a_fish"]],
        laser_export=[TASKS["laser_point"], TASKS["laser_empty"]],
        folder_models={"Lure 1 Depth 1": "Green Stickbait"},
        top_three=True,
        rule="the owner, 2026-12-21",
    )
    return LabelImportRequest(**{**args, **changes})


def _activities(catalog=None, ls=None):
    catalog = catalog or FakeCatalog()
    ls = ls or FakeLabelStudio()
    return catalog, LabelImportActivities(
        catalog=catalog, label_studio_factory=lambda: ls
    )


async def _plan(acts, request=None):
    return await ActivityEnvironment().run(
        acts.plan_label_import, request or _request()
    )


async def test_a_dry_run_writes_nothing_and_reports_the_plan():
    held = {("laser", TASKS["laser_point"]["id"]): uuid.UUID(int=1)}
    elsewhere = {("laser", uuid.UUID(int=3)): [315853]}
    catalog, acts = _activities(FakeCatalog(held=held, elsewhere=elsewhere))

    report = await _plan(acts)

    assert not report.applied and catalog.written is None
    assert report.planned == {"laser": 2, "head_tail": 2, "species": 1}
    assert report.without_points == {"laser": 1, "head_tail": 1}
    assert report.by_folder["Lure 1 Depth 1"] == {
        "laser": 1,
        "head_tail": 1,
        "species": 1,
    }
    assert report.unmatched == []
    assert report.live_elsewhere == {"laser": {str(uuid.UUID(int=3)): [315853]}}
    assert report.already_imported == {"laser": 1, "head_tail": 0, "species": 0}


@pytest.mark.parametrize(
    "why, catalog, ls, request_changes",
    [
        ("not a member", FakeCatalog(member=False), None, {}),
        ("not a labeled fish model", None, None,
         {"folder_models": {"Lure 1 Depth 1": "Goldfish"}}),
        ("not a calibration target", None, None,
         {"folder_targets": {"Laser Calibration": "calib.io 18x25 31 mm"}}),
        ("both", None, None,
         {"folder_targets": {"Lure 1 Depth 1": "calib.io 18x25 30 mm"}}),
        ("held by another capture",
         FakeCatalog(held={("head_tail", TASKS["head_tail_points"]["id"]): uuid.UUID(int=9)}),
         None, {}),
        ("exists in hosted Label Studio", None, FakeLabelStudio(existing={36}), {}),
    ],
)  # fmt: skip
async def test_an_import_is_refused_before_anything_is_written(
    why, catalog, ls, request_changes
):
    catalog, acts = _activities(catalog, ls)

    with pytest.raises(ApplicationError, match=why) as refused:
        await _plan(acts, _request(**request_changes))

    assert refused.value.non_retryable and catalog.written is None


async def test_an_apply_writes_only_the_plan_it_names():
    catalog, acts = _activities()
    plan = await _plan(acts)

    with pytest.raises(ApplicationError, match="changed"):
        await ActivityEnvironment().run(
            acts.import_label_studio_labels, _request(), "0" * 64
        )
    assert catalog.written is None

    report = await ActivityEnvironment().run(
        acts.import_label_studio_labels, _request(), plan.plan_sha256
    )
    assert report.applied and report.imported == {
        "laser": 2,
        "head_tail": 2,
        "species": 1,
    }
    assert [l.ls_task_id for l in catalog.written["species"]] == [
        TASKS["head_tail_points"]["id"]
    ]


async def test_an_apply_skips_what_is_already_there():
    held = {("laser", TASKS["laser_point"]["id"]): uuid.UUID(int=1)}
    catalog, acts = _activities(FakeCatalog(held=held))
    plan = await _plan(acts)

    await ActivityEnvironment().run(
        acts.import_label_studio_labels, _request(), plan.plan_sha256
    )

    assert [l.ls_task_id for l in catalog.written["laser"]] == [
        TASKS["laser_empty"]["id"]
    ]


async def test_a_folder_target_labels_its_frames_with_the_board():
    catalog, acts = _activities()
    request = _request(folder_targets={"Laser Calibration": "calib.io 18x25 30 mm"})
    plan = await _plan(acts, request)

    assert plan.by_folder["Laser Calibration"]["species"] == 1
    await ActivityEnvironment().run(
        acts.import_label_studio_labels, request, plan.plan_sha256
    )
    contents = sorted(l.content_of_image for l in catalog.written["species"])
    assert contents == [
        "Calibration Targets, calib.io 18x25 30 mm",
        "Fish Model, Green Stickbait",
    ]
