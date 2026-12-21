"""Import a Label Studio JSON export's labels into a tenant: on demand.

New in v2 (2026-12-21; the owner: the 2025-01-29 Scripps Pier lure labels,
from an old Label Studio, into lab). A dry run unless told otherwise; an apply
names the plan it reviewed:

    # the plan: labels by kind and folder, unmatched images, frames labeled
    # in another project, labels already imported
    temporal workflow start --task-queue fishsense_orchestrator \\
        --type ImportLabelStudioExportWorkflow --workflow-id label-import-<name> \\
        --input-file request.json

    # import that plan
    ... --workflow-id label-import-<name>-apply \\
        --input-file request.json --input true --input '"<plan_sha256>"'

The request carries the exports' tasks inline, where their frames are, and
any stated rule (a folder's model, top three) with who stated it. The rules
are in `ops.label_import.plan` and `.activities`. A refused import (not a
member, an unknown model, a task id held by another capture, a project hosted
Label Studio has, a changed plan) is not retried.
"""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

with workflow.unsafe.imports_passed_through():
    import annotated_types  # noqa: F401  pylint: disable=unused-import
    import pydantic  # noqa: F401  pylint: disable=unused-import

    from fishsense_services_orchestrator.ops.label_import.contracts import (
        LabelImportReport,
        LabelImportRequest,
    )

__all__ = ["ImportLabelStudioExportWorkflow"]

_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=30),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(minutes=5),
    maximum_attempts=5,
    non_retryable_error_types=[
        "LabelImportRefused",
        "LabelImportPlanMismatch",
        "NotAMember",
    ],
)


@workflow.defn(name="ImportLabelStudioExportWorkflow")
class ImportLabelStudioExportWorkflow:
    # pylint: disable=too-few-public-methods
    """Plan (and, with ``apply`` and the reviewed digest, import) an export."""

    @workflow.run
    async def run(
        self,
        request: LabelImportRequest,
        apply: bool = False,
        expected_plan_sha256: str | None = None,
    ) -> LabelImportReport:
        if not apply:
            return await workflow.execute_activity(
                "plan_label_import",
                request,
                result_type=LabelImportReport,
                schedule_to_close_timeout=timedelta(minutes=30),
                retry_policy=_RETRY,
            )
        if not expected_plan_sha256:
            raise ApplicationError(
                "an apply names the plan it reviewed: pass its plan_sha256",
                type="LabelImportRefused",
                non_retryable=True,
            )
        return await workflow.execute_activity(
            "import_label_studio_labels",
            args=(request, expected_plan_sha256),
            result_type=LabelImportReport,
            schedule_to_close_timeout=timedelta(minutes=30),
            retry_policy=_RETRY,
        )
