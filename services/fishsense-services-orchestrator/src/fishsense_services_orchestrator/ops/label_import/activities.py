"""Import a Label Studio JSON export's labels into a tenant: plan, then apply
that plan.

New in v2 (2026-12-21; the owner: the 2025-01-29 Scripps Pier lure labels,
labeled on an old Label Studio and kept in the experiment's repository). The
labels are read as the sync reads them (``plan``). Here:

* refused, before anything is written, when the orchestrator is no member,
  a folder's model is not a labeled fish model, a folder's board is not a
  calibration target (or a folder names both), a task id the tenant holds is
  another capture's, or an export's project exists in hosted Label Studio:
  the sync reads a project it finds and would answer for these rows;
* the dry run reports frames that already hold a live label of a kind in
  another project (someone may label them again there) and labels the
  tenant already holds;
* an apply plans again, refuses a plan that is not the one reviewed, and
  writes, in one transaction, only what the tenant does not hold, as
  ``source = 'import'``.
"""

from __future__ import annotations

from typing import Any, Callable

from temporalio import activity
from temporalio.exceptions import ApplicationError

from fishsense_services_contracts import taxonomy
from fishsense_services_orchestrator.ops.label_import.contracts import (
    LabelImportReport,
    LabelImportRequest,
)
from fishsense_services_orchestrator.ops.label_import.plan import (
    LabelPlan,
    _image,
    frame_of,
    plan_labels,
)

__all__ = ["LabelImportActivities"]

PLAN_MISMATCH = "LabelImportPlanMismatch"
REFUSED = "LabelImportRefused"
KINDS = ("laser", "head_tail", "species")


def _refuse(message: str, kind: str = REFUSED) -> ApplicationError:
    return ApplicationError(message, type=kind, non_retryable=True)


class LabelImportActivities:
    def __init__(
        self, *, catalog: Any, label_studio_factory: Callable[[], Any]
    ) -> None:
        self._catalog = catalog
        self._label_studio_factory = label_studio_factory

    async def _plan(self, request: LabelImportRequest):
        tenant_id = await self._catalog.resolve_tenant(request.tenant)
        if tenant_id is None:
            raise _refuse(f"the orchestrator is not a member of {request.tenant!r}")
        unknown = sorted(
            set(request.folder_models.values()) - set(taxonomy.LABELED_FISH_MODELS)
        )
        if unknown:
            raise _refuse(f"{unknown} is not a labeled fish model")
        if request.folder_targets:
            targets = await self._catalog.calibration_target_names(tenant_id)
            unknown = sorted(set(request.folder_targets.values()) - targets)
            if unknown:
                raise _refuse(f"{unknown} is not a calibration target")
        paths = []
        for raw in [*request.head_tail_export, *request.laser_export]:
            frame = frame_of(
                _image(raw), request.image_url_prefix, request.dataset_path
            )
            if frame:
                paths.append(frame[1])
        captures = await self._catalog.captures_by_path(tenant_id, sorted(set(paths)))
        try:
            plan = plan_labels(
                head_tail=request.head_tail_export,
                laser=request.laser_export,
                image_url_prefix=request.image_url_prefix,
                dataset_path=request.dataset_path,
                captures=captures,
                folder_models=request.folder_models,
                folder_targets=request.folder_targets,
                top_three=request.top_three,
                rule=request.rule,
                source=request.source,
            )
        except ValueError as exc:
            raise _refuse(str(exc)) from exc

        held: dict[str, set[int]] = {}
        for kind in KINDS:
            labels = getattr(plan, kind)
            holders = await self._catalog.held_task_ids(
                tenant_id, kind, [l.ls_task_id for l in labels]
            )
            for label in labels:
                holder = holders.get(label.ls_task_id)
                if holder is not None and holder != label.capture_id:
                    raise _refuse(
                        f"{kind} task {label.ls_task_id} is held by another capture"
                        f" ({holder}), not {label.capture_id}"
                    )
            held[kind] = set(holders)

        projects = sorted({l.ls_project_id for k in KINDS for l in getattr(plan, k)})
        label_studio = self._label_studio_factory()
        for project in projects:
            if await label_studio.project_exists(project):
                raise _refuse(
                    f"project {project} exists in hosted Label Studio: the sync"
                    " would read it over the imported labels"
                )

        elsewhere: dict[str, dict[str, list[int]]] = {}
        for kind in KINDS:
            by_project: dict[int, list] = {}
            for label in getattr(plan, kind):
                by_project.setdefault(label.ls_project_id, []).append(label.capture_id)
            found: dict[str, list[int]] = {}
            for project, capture_ids in by_project.items():
                others = await self._catalog.live_in_other_projects(
                    tenant_id, kind, project, capture_ids
                )
                for capture, other_projects in others.items():
                    found[str(capture)] = sorted(other_projects)
            if found:
                elsewhere[kind] = found
        return tenant_id, plan, held, elsewhere

    @staticmethod
    def _report(plan: LabelPlan, held, elsewhere, applied: bool) -> LabelImportReport:
        return LabelImportReport(
            applied=applied,
            plan_sha256=plan.plan_sha256,
            planned={k: len(getattr(plan, k)) for k in KINDS},
            without_points=plan.without_points,
            by_folder=plan.by_folder,
            unmatched=plan.unmatched,
            live_elsewhere=elsewhere,
            already_imported={
                k: sum(l.ls_task_id in held[k] for l in getattr(plan, k)) for k in KINDS
            },
        )

    @activity.defn(name="plan_label_import")
    async def plan_label_import(self, request: LabelImportRequest) -> LabelImportReport:
        _, plan, held, elsewhere = await self._plan(request)
        return self._report(plan, held, elsewhere, applied=False)

    @activity.defn(name="import_label_studio_labels")
    async def import_label_studio_labels(
        self, request: LabelImportRequest, expected_plan_sha256: str
    ) -> LabelImportReport:
        tenant_id, plan, held, elsewhere = await self._plan(request)
        if plan.plan_sha256 != expected_plan_sha256:
            raise _refuse(
                "the plan has changed since it was reviewed: plan again", PLAN_MISMATCH
            )
        report = self._report(plan, held, elsewhere, applied=True)
        report.imported = await self._catalog.import_labels(
            tenant_id,
            **{
                k: [l for l in getattr(plan, k) if l.ls_task_id not in held[k]]
                for k in KINDS
            },
        )
        return report
