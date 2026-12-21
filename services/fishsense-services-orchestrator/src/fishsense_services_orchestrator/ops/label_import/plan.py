"""What a Label Studio export's import would write: pure, so the dry run and
the apply plan alike and the digest says so.

A task is read exactly as the sync reads it: ``task_from_export`` makes the
sync's ``LabelStudioTask`` of it, and ``head_tail_sync_from_task`` /
``laser_sync_from_task`` turn Label Studio's percentages into pixels by the
section's own frame size, as every synced label is. Nothing here moves a
point.

An image is a capture by its frame folder and file name: the export's URL,
past ``image_url_prefix``, is ``<folder>/<stem>.JPG``, and the capture is
stored at ``<dataset_path>/<folder>/<stem>.ORF``.

A frame folder may name the model it holds (``folder_models``), a rule an
owner stated (``rule``, required): each head/tail with points in that folder
gets a species label ``Fish Model, <model>``, top three when ``top_three``.
It rides on the head/tail task it was stated for, and its payload names the
rule, so it is never mistaken for a labeler's choice.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence
from urllib.parse import unquote

from fishsense_services_api.label_import_store import (
    ImportedHeadTail,
    ImportedLaser,
    ImportedSpecies,
)
from fishsense_services_orchestrator.headtail.labeling import head_tail_sync_from_task
from fishsense_services_orchestrator.labels.label_studio import (
    LabelStudioTask,
    _coerce_updated_at,
)
from fishsense_services_orchestrator.labels.sync import laser_sync_from_task

__all__ = ["LabelPlan", "frame_of", "plan_labels", "task_from_export"]

FISH_MODEL_BRANCH = "Fish Model"


def task_from_export(raw: Mapping[str, Any]) -> LabelStudioTask:
    """The sync's task, from one task of a JSON export. Its answered
    annotations only, as Label Studio counts them; no annotator, because an
    old instance's user ids are not hosted Label Studio's."""
    annotations = [
        a for a in raw.get("annotations") or [] if not a.get("was_cancelled")
    ]
    return LabelStudioTask(
        id=int(raw["id"]),
        annotator_id=None,
        annotations=annotations,
        is_labeled=bool(annotations),
        updated_at=_coerce_updated_at(raw.get("updated_at")),
        payload=dict(raw),
    )


def _image(raw: Mapping[str, Any]) -> str:
    (url,) = raw["data"].values()
    return url


def frame_of(
    url: str, image_url_prefix: str, dataset_path: str
) -> tuple[str, str] | None:
    """(frame folder, capture path) of an export image, or None when it is not
    ``<prefix><folder>/<file>``."""
    url = unquote(url)
    if not url.startswith(image_url_prefix):
        return None
    rest = url[len(image_url_prefix) :]
    folder, _, name = rest.rpartition("/")
    if not folder or "/" in folder or not name:
        return None
    stem = posixpath.splitext(name)[0]
    return folder, f"{dataset_path.rstrip('/')}/{folder}/{stem}.ORF"


@dataclass
class LabelPlan:
    laser: list[ImportedLaser] = field(default_factory=list)
    head_tail: list[ImportedHeadTail] = field(default_factory=list)
    species: list[ImportedSpecies] = field(default_factory=list)
    #: Export images that are no capture of the tenant: left out.
    unmatched: list[str] = field(default_factory=list)
    by_folder: dict[str, dict[str, int]] = field(default_factory=dict)
    #: Answered with no point: no laser dot, or "Is not a fish".
    without_points: dict[str, int] = field(default_factory=dict)
    plan_sha256: str = ""


def _digest(plan: LabelPlan) -> str:
    def rows(labels):
        return sorted(
            json.dumps(
                {k: (str(v) if isinstance(v, uuid.UUID) else v)
                 for k, v in vars(l).items()
                 if k not in ("ls_payload", "ls_updated_at")} |
                ({"rule": l.ls_payload.get("rule")} if isinstance(l, ImportedSpecies) else {}),
                sort_keys=True,
            )
            for l in labels
        )  # fmt: skip

    body = json.dumps(
        {"laser": rows(plan.laser), "head_tail": rows(plan.head_tail),
         "species": rows(plan.species)},  # fmt: skip
        sort_keys=True,
    )
    return hashlib.sha256(body.encode()).hexdigest()


def plan_labels(
    *,
    head_tail: Sequence[Mapping[str, Any]],
    laser: Sequence[Mapping[str, Any]],
    image_url_prefix: str,
    dataset_path: str,
    captures: Mapping[str, uuid.UUID],
    folder_models: Mapping[str, str],
    top_three: bool,
    rule: str | None,
    source: str,
) -> LabelPlan:
    if (folder_models or top_three) and not rule:
        raise ValueError(
            "labeling by folder (or top three) is a stated rule: say whose and when"
        )
    plan = LabelPlan()
    counts: dict[str, Counter] = defaultdict(Counter)
    without = Counter({"laser": 0, "head_tail": 0})

    def found(raw):
        url = _image(raw)
        frame = frame_of(url, image_url_prefix, dataset_path)
        capture = captures.get(frame[1]) if frame else None
        if capture is None:
            plan.unmatched.append(url)
            return None
        return frame[0], capture

    for raw in laser:
        hit = found(raw)
        if hit is None:
            continue
        folder, capture = hit
        sync = laser_sync_from_task(task_from_export(raw))
        plan.laser.append(ImportedLaser(
            capture_id=capture, ls_project_id=int(raw["project"]),
            ls_task_id=int(raw["id"]), completed=sync.completed, x=sync.x, y=sync.y,
            label=sync.label, ls_updated_at=sync.ls_updated_at,
            ls_payload={"source": source, "task": dict(raw)},
        ))  # fmt: skip
        counts[folder]["laser"] += 1
        without["laser"] += sync.x is None

    for raw in head_tail:
        hit = found(raw)
        if hit is None:
            continue
        folder, capture = hit
        sync = head_tail_sync_from_task(task_from_export(raw))
        project, task = int(raw["project"]), int(raw["id"])
        plan.head_tail.append(ImportedHeadTail(
            capture_id=capture, ls_project_id=project, ls_task_id=task,
            completed=sync.completed, head_x=sync.head_x, head_y=sync.head_y,
            tail_x=sync.tail_x, tail_y=sync.tail_y,
            ls_updated_at=sync.ls_updated_at,
            ls_payload={"source": source, "task": dict(raw)},
        ))  # fmt: skip
        counts[folder]["head_tail"] += 1
        has_points = sync.head_x is not None
        without["head_tail"] += not has_points
        model = folder_models.get(folder)
        if model and has_points:
            plan.species.append(ImportedSpecies(
                capture_id=capture, ls_project_id=project, ls_task_id=task,
                content_of_image=f"{FISH_MODEL_BRANCH}, {model}",
                top_three_photos_of_group=top_three,
                ls_payload={"rule": rule, "folder": folder, "model": model,
                            "top_three": top_three, "source": source,
                            "head_tail_task": task},
            ))  # fmt: skip
            counts[folder]["species"] += 1

    plan.by_folder = {f: dict(c) for f, c in counts.items()}
    plan.without_points = dict(without)
    plan.plan_sha256 = _digest(plan)
    return plan
