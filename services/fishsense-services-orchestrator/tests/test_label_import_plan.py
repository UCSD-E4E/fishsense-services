"""Planning a Label Studio export's import (the owner, 2026-12-21: the
2025-01-29 Scripps Pier lure experiment's head/tail and laser labels).

The fixtures are four real tasks from that experiment's exports
(UCSD-E4E/fishsense-2025-01-29-shallow-lure-experiements@2c665e08:
``head_tail.json`` and ``project-34.json``). Pinned here:

* a task reads exactly as the sync reads it: Label Studio's percentages to
  pixels by the section's own frame size, "Is not a fish" as an answered task
  with no points, a task with no keypoint as an answered laser with no dot;
* an image is found by its frame folder and file name under the dataset;
* a frame folder's model comes from the stated rule, for every head/tail
  answered in it, and says which rule; only one with points is top three (the
  owner, 2026-12-21: "Is not a fish" frames are their lure, not top three);
* a frame folder's calibration target labels each of its head/tail frames
  with the board, the species step's own choice (the owner, 2026-12-21);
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
LURES = {**MODELS, "Lure 9 Depth 3": "Clear Shrimp"}
BOARD = {"Laser Calibration": "calib.io 18x25 30 mm"}
CAPTURES = {
    f"{ROOT}/Lure 1 Depth 1/P1290047.ORF": uuid.UUID(int=1),
    f"{ROOT}/Lure 1 Depth 2/P1290210.ORF": uuid.UUID(int=2),
    f"{ROOT}/Laser Calibration/P1290001.ORF": uuid.UUID(int=3),
    f"{ROOT}/Lure 9 Depth 3/P1290786.ORF": uuid.UUID(int=4),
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


def test_a_folder_model_labels_its_head_tail_frames_and_names_its_rule():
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


def test_a_lure_frame_that_is_not_a_fish_is_its_lure_but_not_top_three():
    plan = _plan(
        head_tail=[TASKS["head_tail_points"], TASKS["head_tail_lure_not_a_fish"]],
        folder_models=LURES,
    )

    by_capture = {s.capture_id: s for s in plan.species}
    shrimp = by_capture[uuid.UUID(int=4)]
    assert shrimp.content_of_image == "Fish Model, Clear Shrimp"
    assert shrimp.top_three_photos_of_group is False
    assert shrimp.ls_payload["top_three"] is False
    assert shrimp.ls_task_id == TASKS["head_tail_lure_not_a_fish"]["id"]
    assert by_capture[uuid.UUID(int=1)].top_three_photos_of_group is True


def test_a_folder_target_labels_its_frames_with_the_board():
    plan = _plan(folder_targets=BOARD)

    board = next(s for s in plan.species if s.capture_id == uuid.UUID(int=3))
    assert board.content_of_image == "Calibration Targets, calib.io 18x25 30 mm"
    assert board.top_three_photos_of_group is False
    assert board.ls_task_id == TASKS["head_tail_not_a_fish"]["id"]
    assert board.ls_payload["target"] == "calib.io 18x25 30 mm"
    assert board.ls_payload["rule"] == RULE


def test_a_folder_names_a_model_or_a_target_not_both():
    with pytest.raises(ValueError, match="both"):
        _plan(folder_targets={"Lure 1 Depth 1": "calib.io 18x25 30 mm"})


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
    assert _plan(folder_targets=BOARD).plan_sha256 != same
    assert _plan(captures={**CAPTURES, "unused": uuid.UUID(int=9)}).plan_sha256 == same


def test_a_rule_must_be_stated_to_label_by_folder():
    with pytest.raises(ValueError, match="rule"):
        _plan(rule=None)
    with pytest.raises(ValueError, match="rule"):
        _plan(rule=None, folder_models={}, top_three=False, folder_targets=BOARD)
