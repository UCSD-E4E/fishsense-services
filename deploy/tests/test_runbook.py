"""docs/cutover.md's lists are the code's.

The runbook pauses, deletes and unpauses schedules by id from two shell
lists. A list that drifts from the code pauses the wrong thing on the night --
or misses one, which then fires into the cutover.
"""

from __future__ import annotations

import re

from _deploy import REPO

RUNBOOK = (REPO / "docs" / "cutover.md").read_text()


def _shell_list(name: str) -> set[str]:
    match = re.search(rf'^{name}="([^"]*)"', RUNBOOK, re.M)
    assert match, f"docs/cutover.md defines no {name}"
    return set(match.group(1).split())


def test_the_runbooks_v2_schedules_are_the_ones_v2_ensures(monkeypatch):
    """With production's settings: BioCLIP's schedule is off (compose.yml)."""
    monkeypatch.setenv("FISHSENSE_SPECIES_PREDICTION_ENABLED", "false")
    from fishsense_services_orchestrator.ops.smoke import expected_schedule_ids

    assert _shell_list("V2_SCHEDULES") == expected_schedule_ids()


def test_the_runbooks_v1_schedules_are_the_ones_the_smoke_test_forbids():
    from fishsense_services_orchestrator.ops.smoke import V1_SCHEDULE_IDS

    listed = {f"{s}-workflow-schedule" for s in _shell_list("V1_SCHEDULES")}
    assert listed | {"fishsense-daily-db-backup"} == V1_SCHEDULE_IDS


def test_the_runbook_names_every_new_openbao_path():
    secrets = (REPO / "deploy" / "incus" / "secrets.nix").read_text()
    paths = set(re.findall(r"secret/data/tenants/fishsense/([a-z_/]+)", secrets))
    for path in paths:
        assert f"`{path}`" in RUNBOOK, path


def test_production_turns_bioclip_off_as_the_runbook_assumes():
    import yaml

    compose = yaml.safe_load((REPO / "deploy" / "incus" / "compose.yml").read_text())
    env = compose["services"]["orchestrator"]["environment"]
    assert env["FISHSENSE_SPECIES_PREDICTION_ENABLED"] == "false"


def test_production_runs_the_slate_detector_now_its_weights_are_pinned():
    """Its schedule needs the processor's FISHSENSE_SLATE_DETECTOR_* pin and
    the weights in model-weights. Both are in place (2026-10-06: weights
    verified in Garage, sha256 b8d377ba…cf78, 16,339,455 bytes; the pin in
    fishsense-processor-secrets), and the owner asked for every frame to be
    scored, so production runs it. Turning it off is a reviewed diff."""
    import yaml

    compose = yaml.safe_load((REPO / "deploy" / "incus" / "compose.yml").read_text())
    env = compose["services"]["orchestrator"]["environment"]
    assert env["FISHSENSE_SLATE_DETECTION_ENABLED"] == "true"


def test_the_runbooks_dc_passes_each_argument_through_whole(tmp_path):
    """2026-12-22: `retire-label-project --reason '... (plan e6d5041e)'`
    failed on the slot with a bash syntax error. The helper eval'ed its
    arguments with the compose command, so a quoted reason was split at its
    spaces and its parentheses parsed as shell. Run the runbook's own dc()
    against a stub systemctl and a fake docker that prints what it got."""
    import shutil
    import subprocess

    bash = shutil.which("bash")
    assert bash
    match = re.search(r"^dc\(\) \{\n.*?^\}", RUNBOOK, re.M | re.S)
    assert match, "docs/cutover.md defines no dc()"
    store = tmp_path / "nix" / "store" / "x-docker" / "bin"
    store.mkdir(parents=True)
    docker = store / "docker"
    docker.write_text('#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done\n')
    docker.chmod(0o755)
    # The function greps for /nix/store/...; point it at the fake one.
    function = match.group(0).replace("/nix/store/", f"{tmp_path}/nix/store/")
    script = (
        "systemctl() { echo 'argv[]=/bin/sh ; "
        f"{store}/docker compose --project-directory /var/lib/x -f "
        f"{tmp_path}/nix/store/y/compose.yml ; ignore_errors=no'; }}\n"
        f"{function}\n"
        "dc run --rm migrate fishsense-services-api "
        "--reason 'two words (plan e6d5041e)' \"\\$HOME\"\n"
    )
    out = subprocess.run(
        [bash, "-c", script], capture_output=True, text=True, check=False
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[-3:] == [
        "--reason",
        "two words (plan e6d5041e)",
        "$HOME",
    ]
    assert out.stdout.splitlines()[:5] == [
        "compose",
        "--project-directory",
        "/var/lib/x",
        "-f",
        f"{tmp_path}/nix/store/y/compose.yml",
    ]
