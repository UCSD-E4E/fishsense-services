"""Planning a Label Studio export's import (the owner, 2026-12-21: the
2025-01-29 Scripps Pier lure experiment's head/tail and laser labels).

The fixtures are four real tasks from that experiment's exports
(UCSD-E4E/fishsense-2025-01-29-shallow-lure-experiements@2c665e08:
``head_tail.json`` and ``project-34.json``). Pinned here:

* a task reads exactly as the sync reads it: Label Studio's percentages to
  pixels by the section's own frame size, "Is not a fish" as an answered task
  with no points, a task with no keypoint as an answered laser with no dot;
* an image is found by its frame folder and file name under the dataset;
* a frame folder's model comes from the stated rule, only for a head/tail
  with points, and says which rule;
* the plan's digest covers what would be written, and only that.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from fishsense_services_orchestrator.ops.label_import.plan import (
    frame_of,
    plan_labels,
    task_from_export,
)

TASKS = json.loads(
    (Path(__file__).parent / "fixtures" / "label_import_scripps_tasks.json").read_text()
)
PREFIX = (
    "https://e4e-nas.ucsd.edu:6021/label_studio/2025-01-29_fs_data/processed_lasers/"
)
ROOT = "/fishsense_data/2025.01.29.FishSense NIWC.Scripps Pier/ED-00"
RULE = "the owner, 2026-12-21: the folder name is the lure; all top three"
MODELS = {"Lure 1 Depth 1": "Green Stickbait", "Lure 1 Depth 2": "Green Stickbait"}
CAPTURES = {
    f"{ROOT}/Lure 1 Depth 1/P1290047.ORF": uuid.UUID(int=1),
    f"{ROOT}/Lure 1 Depth 2/P1290210.ORF": uuid.UUID(int=2),
    f"{ROOT}/Laser Calibration/P1290001.ORF": uuid.UUID(int=3),
}


def _plan(**changes):
    args = dict(
        head_tail=[TASKS["head_tail_points"], TASKS["head_tail_not_a_fish"]],
        laser=[TASKS["laser_point"], TASKS["laser_empty"]],
        image_url_prefix=PREFIX,
        dataset_path=ROOT,
        captures=CAPTURES,
        folder_models=MODELS,
        top_three=True,
        rule=RULE,
        source="repo@2c665e08",
    )
    return plan_labels(**{**args, **changes})


def test_a_task_reads_as_the_sync_reads_it():
    task = task_from_export(TASKS["head_tail_points"])

    assert task.id == TASKS["head_tail_points"]["id"]
    assert task.is_labeled
    assert task.annotator_id is None  # the old instance's users are not hosted's
    assert task.payload == TASKS["head_tail_points"]


def test_an_image_is_its_frame_folder_and_file_under_the_dataset():
    url = TASKS["head_tail_points"]["data"]["img"]

    assert frame_of(url, PREFIX, ROOT) == (
        "Lure 1 Depth 1",
        f"{ROOT}/Lure 1 Depth 1/P1290047.ORF",
    )
    assert frame_of("https://elsewhere/x/P1.JPG", PREFIX, ROOT) is None


def test_head_and_tail_are_the_sync_pixels_of_the_snout_and_fork():
    plan = _plan()

    points, not_a_fish = sorted(plan.head_tail, key=lambda l: l.head_x is None)
    result = TASKS["head_tail_points"]["annotations"][0]["result"]
    snout = next(r for r in result if r["value"]["keypointlabels"] == ["Snout"])
    fork = next(r for r in result if r["value"]["keypointlabels"] == ["Fork"])
    w, h = snout["original_width"], snout["original_height"]
    assert (points.head_x, points.head_y, points.tail_x, points.tail_y) == (
        snout["value"]["x"] * w / 100,
        snout["value"]["y"] * h / 100,
        fork["value"]["x"] * w / 100,
        fork["value"]["y"] * h / 100,
    )
    assert (points.ls_project_id, points.ls_task_id) == (
        36,
        TASKS["head_tail_points"]["id"],
    )
    assert points.capture_id == uuid.UUID(int=1) and points.completed
    assert not_a_fish.completed and not_a_fish.head_x is None
    assert not_a_fish.capture_id == uuid.UUID(int=3)


def test_a_laser_is_the_sync_pixels_and_an_empty_task_has_no_dot():
    plan = _plan()

    dot, empty = sorted(plan.laser, key=lambda l: l.x is None)
    section = TASKS["laser_point"]["annotations"][0]["result"][0]
    assert (dot.x, dot.y, dot.label) == (
        section["value"]["x"] * section["original_width"] / 100,
        section["value"]["y"] * section["original_height"] / 100,
        "laser",
    )
    assert dot.ls_project_id == 34
    assert empty.completed and empty.x is None and empty.capture_id == uuid.UUID(int=2)


def test_a_folder_model_labels_only_a_head_tail_with_points_and_names_its_rule():
    plan = _plan()

    (species,) = plan.species
    assert species.capture_id == uuid.UUID(int=1)
    assert species.content_of_image == "Fish Model, Green Stickbait"
    assert species.top_three_photos_of_group is True
    assert (species.ls_project_id, species.ls_task_id) == (
        36,
        TASKS["head_tail_points"]["id"],
    )
    assert species.ls_payload["rule"] == RULE
    assert species.ls_payload["folder"] == "Lure 1 Depth 1"


def test_counts_are_by_folder_and_an_image_with_no_capture_is_left_out():
    plan = _plan(captures={k: v for k, v in CAPTURES.items() if "Depth 2" not in k})

    assert plan.unmatched == [TASKS["laser_empty"]["data"]["img"]]
    assert plan.by_folder == {
        "Lure 1 Depth 1": {"laser": 1, "head_tail": 1, "species": 1},
        "Laser Calibration": {"head_tail": 1},
    }
    assert plan.without_points == {"laser": 0, "head_tail": 1}


def test_the_digest_covers_what_would_be_written():
    same = _plan().plan_sha256

    assert _plan().plan_sha256 == same
    assert _plan(top_three=False).plan_sha256 != same
    assert _plan(folder_models={}).plan_sha256 != same
    assert _plan(captures={**CAPTURES, "unused": uuid.UUID(int=9)}).plan_sha256 == same


def test_a_rule_must_be_stated_to_label_by_folder():
    with pytest.raises(ValueError, match="rule"):
        _plan(rule=None)
