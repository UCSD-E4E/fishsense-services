"""What a Label Studio export's import is asked to do, and the report an
operator reads (the owner, 2026-12-21). A dry run unless ``apply``; an apply
names the plan it reviewed (``plan_sha256``)."""

from __future__ import annotations

from typing import Any, Dict, List

from pydantic import BaseModel, Field

__all__ = ["LabelImportReport", "LabelImportRequest"]


class LabelImportRequest(BaseModel):
    #: The tenant's slug; the orchestrator must be one of its members.
    tenant: str
    #: The folder the export's frame folders are in, as captures store it.
    dataset_path: str
    #: The export's image URLs up to the frame folder.
    image_url_prefix: str
    #: Where the export came from (repository@commit, file); every label
    #: carries it.
    source: str = Field(min_length=1)
    #: The exports' tasks, as Label Studio's JSON export wrote them.
    head_tail_export: List[Dict[str, Any]] = Field(default_factory=list)
    laser_export: List[Dict[str, Any]] = Field(default_factory=list)
    #: A stated rule: the model each frame folder holds. Each head/tail
    #: answered in such a folder gets a species label of it.
    folder_models: Dict[str, str] = Field(default_factory=dict)
    #: A stated rule: the calibration target each frame folder holds. Each
    #: head/tail in such a folder gets a species label of the board.
    folder_targets: Dict[str, str] = Field(default_factory=dict)
    #: A stated rule: those species labels are top three of their group (only
    #: a head/tail with points; never a board).
    top_three: bool = False
    #: Who stated the rules, and when. Required with either.
    rule: str | None = None


class LabelImportReport(BaseModel):
    #: False: a dry run, which wrote nothing.
    applied: bool
    #: Pass this back to apply this plan, and only this plan.
    plan_sha256: str
    #: Labels the plan holds, by kind.
    planned: Dict[str, int]
    #: Of those, answered with no point: no laser dot, or "Is not a fish".
    without_points: Dict[str, int]
    #: By frame folder, labels by kind.
    by_folder: Dict[str, Dict[str, int]]
    #: Export images that are no capture of the tenant: left out.
    unmatched: List[str]
    #: By kind, frames that already hold a live label of that kind in
    #: another Label Studio project: someone may label them again there.
    live_elsewhere: Dict[str, Dict[str, List[int]]]
    #: By kind, labels the tenant already holds (an earlier import).
    already_imported: Dict[str, int]
    #: Apply only: written now, by kind.
    imported: Dict[str, int] = Field(default_factory=dict)
