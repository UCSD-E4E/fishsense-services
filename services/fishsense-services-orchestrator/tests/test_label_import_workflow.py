"""The Label Studio export import workflow: on demand, a dry run unless told,
and an apply names the plan it reviewed (the command is in the workflow's
docstring)."""

from __future__ import annotations

import uuid

import pytest
from fishsense_services_contracts.temporal import DATA_CONVERTER
from temporalio import activity
from temporalio.client import WorkflowFailureError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from fishsense_services_orchestrator.ops.label_import.contracts import (
    LabelImportReport,
    LabelImportRequest,
)
from fishsense_services_orchestrator.ops.label_import.workflow import (
    ImportLabelStudioExportWorkflow,
)

QUEUE = "test-label-import"
REQUEST = LabelImportRequest(
    tenant="lab", dataset_path="/d", image_url_prefix="https://x/", source="test"
)


def _report(applied: bool) -> LabelImportReport:
    return LabelImportReport(applied=applied, plan_sha256="a" * 64, planned={},
                             without_points={}, by_folder={}, unmatched=[],
                             live_elsewhere={}, already_imported={})  # fmt: skip


async def _execute(args):
    calls: list[tuple] = []

    @activity.defn(name="plan_label_import")
    async def plan(request: LabelImportRequest) -> LabelImportReport:
        calls.append(("plan", request.tenant))
        return _report(False)

    @activity.defn(name="import_label_studio_labels")
    async def apply(request: LabelImportRequest, expected: str) -> LabelImportReport:
        calls.append(("import", request.tenant, expected))
        return _report(True)

    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=DATA_CONVERTER
    ) as env:
        async with Worker(env.client, task_queue=QUEUE,
                          workflows=[ImportLabelStudioExportWorkflow],
                          activities=[plan, apply]):  # fmt: skip
            report = await env.client.execute_workflow(
                ImportLabelStudioExportWorkflow.run, args=args,
                id=f"{QUEUE}-{uuid.uuid4()}", task_queue=QUEUE,
            )  # fmt: skip
    return report, calls


async def test_the_request_alone_is_a_dry_run():
    report, calls = await _execute((REQUEST,))

    assert calls == [("plan", "lab")]
    assert report.applied is False


async def test_apply_passes_the_reviewed_plan():
    report, calls = await _execute((REQUEST, True, "b" * 64))

    assert calls == [("import", "lab", "b" * 64)]
    assert report.applied is True


async def test_apply_without_a_reviewed_plan_is_refused():
    with pytest.raises(WorkflowFailureError):
        await _execute((REQUEST, True))
