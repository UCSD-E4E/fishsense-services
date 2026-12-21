"""Operations, as a stage: checksum verification, path repair, the focal-length
backfill and regroup (on demand), and the hourly labeling-config reconcile.

The nightly backup and the NRP cert sync are also ops, but not stages: each is
its own process, with credentials the orchestrator must never hold (see
`ops.backup` and `ops.cert_sync`).
"""

from datetime import timedelta

from temporalio.client import ScheduleOverlapPolicy

from fishsense_services_api.capture_path_store import CapturePathCatalog
from fishsense_services_api.checksum_store import ChecksumCatalog
from fishsense_services_api.focal_length_store import FocalLengthCatalog
from fishsense_services_api.label_import_store import LabelImportCatalog
from fishsense_services_api.mobile_import_store import MobileImportCatalog
from fishsense_services_api.regroup_store import RegroupCatalog
from fishsense_services_contracts.object_store import ObjectStoreConnection
from fishsense_services_orchestrator.ingest.nas_frames import NasSettings
from fishsense_services_orchestrator.labels.label_studio import (
    LabelStudioClient,
    LabelStudioSettings,
)
from fishsense_services_orchestrator.ops.checksums.activities import (
    ChecksumActivities,
)
from fishsense_services_orchestrator.ops.checksums.workflows import (
    VerifyAllMissionsChecksumsWorkflow,
    VerifyMissionChecksumsWorkflow,
)
from fishsense_services_orchestrator.ops.labeling_configs.activities import (
    LabelingConfigActivities,
)
from fishsense_services_orchestrator.ops.labeling_configs.registry import (
    labeling_configs,
)
from fishsense_services_orchestrator.ops.labeling_configs.workflow import (
    ReconcileLabelingConfigsWorkflow,
)
from fishsense_services_orchestrator.ops.focal_lengths.activities import (
    FocalLengthActivities,
)
from fishsense_services_orchestrator.ops.focal_lengths.workflow import (
    BackfillFocalLengthsWorkflow,
)
from fishsense_services_orchestrator.ops.paths.activities import (
    PathRepairActivities,
)
from fishsense_services_orchestrator.ops.paths.workflow import (
    RepairMovedCapturePathsWorkflow,
)
from fishsense_services_orchestrator.ops.label_import.activities import (
    LabelImportActivities,
)
from fishsense_services_orchestrator.ops.label_import.workflow import (
    ImportLabelStudioExportWorkflow,
)
from fishsense_services_orchestrator.ops.mobile_import.activities import (
    FsmImportActivities,
)
from fishsense_services_orchestrator.ops.mobile_import.workflow import (
    ImportFsmExportWorkflow,
)
from fishsense_services_orchestrator.ops.regroup.activities import RegroupActivities
from fishsense_services_orchestrator.ops.regroup.workflow import RegroupMissionWorkflow
from fishsense_services_orchestrator.registry import Deps, ScheduledWorkflow, Stage
from fishsense_services_orchestrator.renders.settings import RenderSettings
from fishsense_services_orchestrator.renders.stage import tenant_stores


def _activities(deps: Deps):
    nas = NasSettings()
    checksums = ChecksumActivities(
        catalog=ChecksumCatalog(deps.engine, sub=deps.sub), nas_settings=nas
    )
    paths = PathRepairActivities(
        catalog=CapturePathCatalog(deps.engine, sub=deps.sub), nas_settings=nas
    )
    focal_lengths = FocalLengthActivities(
        catalog=FocalLengthCatalog(deps.engine, sub=deps.sub), nas_settings=nas
    )
    regroup = RegroupActivities(catalog=RegroupCatalog(deps.engine, sub=deps.sub))
    fsm_import = FsmImportActivities(
        catalog=MobileImportCatalog(deps.engine, sub=deps.sub),
        nas_settings=nas,
        stores=tenant_stores(RenderSettings(), ObjectStoreConnection()),
    )
    label_studio = LabelStudioSettings()
    reconcile = LabelingConfigActivities(
        label_studio_factory=lambda: LabelStudioClient.from_settings(label_studio),
        workspace=label_studio.workspace,
        # Discovered here, at the worker's start: a malformed declaration
        # fails the start, not a run.
        configs=labeling_configs(),
    )
    label_import = LabelImportActivities(
        catalog=LabelImportCatalog(deps.engine, sub=deps.sub),
        label_studio_factory=lambda: LabelStudioClient.from_settings(label_studio),
    )
    return [
        checksums.verify_mission_checksums,
        checksums.select_canonical_mission_numbers,
        reconcile.reconcile_labeling_configs,
        paths.repair_moved_capture_paths,
        focal_lengths.focal_length_missions,
        focal_lengths.read_mission_focal_lengths,
        regroup.regroup_mission,
        fsm_import.plan_fsm_import,
        fsm_import.import_fsm_captures,
        label_import.plan_label_import,
        label_import.import_label_studio_labels,
    ]


STAGE = Stage(
    name="ops",
    workflows=[
        VerifyMissionChecksumsWorkflow,
        VerifyAllMissionsChecksumsWorkflow,
        ReconcileLabelingConfigsWorkflow,
        RepairMovedCapturePathsWorkflow,
        BackfillFocalLengthsWorkflow,
        RegroupMissionWorkflow,
        ImportFsmExportWorkflow,
        ImportLabelStudioExportWorkflow,
    ],
    build_activities=_activities,
    schedules=[
        # v1's :25, after the populates (:12, :20) have created the hour's
        # projects. Skips on overlap: a slow pass must not stack.
        ScheduledWorkflow(
            schedule_id="reconcile-labeling-configs",
            workflow=ReconcileLabelingConfigsWorkflow,
            every=timedelta(hours=1),
            offset=timedelta(minutes=25),
            run_timeout=timedelta(minutes=30),
            overlap=ScheduleOverlapPolicy.SKIP,
        )
    ],
)
