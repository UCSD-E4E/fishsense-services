"""The production compose (deploy/incus/compose.yml): the invariants the slot
depends on and nothing else would catch before a converge.

Each test names the failure it prevents. Most are ones v1 had in production
(fishsense-lite deploy/incus/*: its comments cite the outages), a few are v2's
own credential rules (PLAN.md §9.10: the API never holds the owner's DSN, and
the orchestrator never the backup's).
"""

from __future__ import annotations

import re

import pytest

from _deploy import (
    GHCR,
    IMAGES,
    INCUS,
    REPO,
    TENANT_RUN,
    VERSION,
    WORKDIR_NIX,
    compose,
    converged_services,
    env_files,
    environment,
    image_version,
    mounts,
    reload_list,
    renders,
    service_env,
    services,
    volumes,
)

V2_DATABASE = "fishsense_services"
V1_DATABASE = "fishsense"


# --- images ---------------------------------------------------------------------


def test_nothing_is_built_on_the_slot():
    """The slot runs released images; a `build:` would compile on a 6-vCPU box
    with a 20 GB disk, from whatever the flake checked out."""
    assert [n for n, s in services().items() if "build" in s] == []


def test_every_image_is_pinned():
    """A floating tag redeploys whatever was pushed last, on any recreate --
    and the composeStack force-recreates the whole stack on every changed
    converge (krg-infra #459)."""
    for name, service in services().items():
        image = service["image"]
        repo, _, tag = image.rpartition(":")
        assert repo and tag and "/" not in tag, f"{name}: {image} has no tag"
        assert tag != "latest", f"{name}: {image} floats"


def test_v2s_images_are_pinned_by_release_version():
    """As v1 pins (fishsense-lite deploy/incus/compose.yml): by `vX.Y.Z`, which
    promote.yml retags from the release commit's SHA image."""
    ours = {
        name: s["image"]
        for name, s in services().items()
        if s["image"].startswith(GHCR)
    }
    assert ours, "no v2 image in the production compose"
    for name, image in ours.items():
        assert image.split("/")[-1].split(":")[0] in IMAGES, f"{name}: {image}"
        assert VERSION.match(image_version(image) or ""), f"{name}: {image}"


def test_one_release_versions_every_v2_image_and_the_processor():
    """One release version for the monorepo (release-please-config.json): an
    API from one release beside an orchestrator from another is a combination
    nobody tested. The processor's tag, which the orchestrator applies on NRP,
    is the orchestrator's own release (nrp/scaling.py `release_image_tag`), so
    it is not pinned here at all: a pin here could only drift from it (review
    of v0.6.1)."""
    versions = {
        image_version(s["image"])
        for s in services().values()
        if image_version(s["image"])
    }

    assert len(versions) == 1, versions
    assert "FISHSENSE_NRP_IMAGE_TAG" not in environment(services()["orchestrator"])


def test_the_images_the_compose_runs_are_the_ones_ci_builds():
    ran = {
        s["image"].split("/")[-1].split(":")[0]
        for s in services().values()
        if s["image"].startswith(GHCR)
    }
    assert ran == {
        "fishsense-services-api",
        "fishsense-services-orchestrator",
        "fishsense-services-backup",
        "fishsense-services-web",
    }


# --- state carried over from v1 ---------------------------------------------------


def test_postgres_is_v1s_container_on_v1s_volume():
    """Decision 3: the same instance. The compose project is `fishsense` in
    both (the composeStack's project directory, /var/lib/krg/fishsense), so a
    volume key names the same docker volume v1 wrote: `pgdata` IS v1's
    `fishsense_pgdata`. Renamed, the converge would start an EMPTY cluster and
    the migration would find no v1 database."""
    postgres = services()["postgres"]

    assert postgres["image"] == "postgres:17.10"
    assert ("pgdata", "/var/lib/postgresql/data") in volumes(postgres)
    assert "pgdata" in compose()["volumes"]


def test_the_interior_network_keeps_v1s_name():
    """pg_hba.conf admits the roles by the bridge's address range; the same
    network keeps the same range."""
    assert list(compose()["networks"]) == ["interior"]


def test_no_initdb_scripts_on_an_existing_cluster():
    """initdb runs only on an empty data directory, which production never has
    (v1's pg_volumes/scripts/README.md). v2's roles come from the bootstrap
    one-shot instead, on every converge."""
    targets = [t for _, t in volumes(services()["postgres"])]
    assert "/docker-entrypoint-initdb.d" not in targets


# --- ordering ----------------------------------------------------------------------


def _waits_for(service: dict, other: str, condition: str) -> bool:
    depends = service.get("depends_on") or {}
    return (
        isinstance(depends, dict)
        and depends.get(other, {}).get("condition") == condition
    )


def test_migrate_runs_after_the_bootstrap():
    """The owner role and the database are the bootstrap's; migrating before
    them fails on the first converge after the switch."""
    assert _waits_for(
        services()["migrate"], "db-bootstrap", "service_completed_successfully"
    )
    assert _waits_for(services()["db-bootstrap"], "postgres", "service_healthy")


@pytest.mark.parametrize("name", ["api", "orchestrator", "backup"])
def test_the_database_users_start_only_on_a_migrated_schema(name):
    """A failed migration must leave the old containers down, not new code on
    an old schema. `service_completed_successfully` fails the converge, and
    krg's stack unit goes red."""
    assert _waits_for(services()[name], "migrate", "service_completed_successfully")


@pytest.mark.parametrize(
    "name",
    ["db-bootstrap", "migrate", "nrp-temporal-cert-sync", "nrp-processor-secret-sync"],
)
def test_one_shots_are_not_restarted(name):
    assert services()[name].get("restart") == "no"


def test_the_bootstrap_runs_as_the_admin_role():
    """Creating a BYPASSRLS role takes a superuser (PLAN.md §6.4: migrate-v1
    needs one): the container's `postgres`, never an app credential."""
    env = service_env(services()["db-bootstrap"])
    assert env["PGUSER"] == "postgres"
    assert env["PGPASSWORD"]


def test_the_bootstrap_script_is_mounted_from_the_repo():
    bootstrap = services()["db-bootstrap"]
    source = dict(volumes(bootstrap))
    assert "./db_bootstrap" in source
    assert (INCUS / "db_bootstrap" / "bootstrap.sh").is_file()


# --- Temporal and NRP ---------------------------------------------------------------


def test_the_reload_list_is_exactly_the_services_that_mount_the_temporal_cert():
    """The 2026-08-17 outage (fishsense-lite flake.nix): a worker keeps the
    leaf it connected with, so a rotation reaches only the services
    `temporal.reload` restarts. A service that mounts the cert and is missing
    from the list holds an expired leaf ~7 days later; one listed that doesn't
    exist makes the hook's `docker compose restart` fail."""
    mounting = {
        n
        for n, s in converged_services().items()
        if mounts(s, f"{TENANT_RUN}/temporal")
    }
    assert set(reload_list()) == mounting
    assert mounting == {"orchestrator", "backup", "nrp-temporal-cert-sync"}


def test_nothing_in_the_reload_list_hides_behind_a_profile():
    """The hook runs `docker compose restart <svc>` with no --profile: a
    profiled service is unknown to it."""
    for name in reload_list():
        assert name in services(), name
        assert not services()[name].get("profiles"), name


def test_every_env_path_under_run_tenant_is_mounted():
    """A settings path that isn't mounted fails at startup (the orchestrator
    reads its cert when it connects), or worse, reads as "absent"."""
    for name, service in services().items():
        for key, value in service_env(service).items():
            if value.startswith(TENANT_RUN + "/"):
                directory = value.rsplit("/", 1)[0]
                assert mounts(service, directory), f"{name}: {key}={value}"


def test_the_orchestrator_stands_the_processor_up_on_nrp():
    """Decision 5. Without a kubeconfig path the wakes are no-ops and no stage
    that needs the processor runs -- silently, as v1's GC'd Deployments did
    for five days."""
    env = environment(services()["orchestrator"])
    assert env["FISHSENSE_NRP_KUBECONFIG_PATH"] == f"{TENANT_RUN}/nrp/kubeconfig"
    assert env["FISHSENSE_NRP_NAMESPACE"] == "e4e-fishsense"
    # The manifests are the image's own (Dockerfile: /app/deploy/nrp).
    assert "FISHSENSE_NRP_MANIFEST_DIR" not in env


def test_the_cert_sync_forwards_the_orchestrators_own_leaf_to_its_cluster():
    orchestrator = environment(services()["orchestrator"])
    sync = services()["nrp-temporal-cert-sync"]
    env = environment(sync)
    for key in (
        "FISHSENSE_TEMPORAL_CLIENT_CERT",
        "FISHSENSE_TEMPORAL_CLIENT_PRIVATE_KEY",
        "FISHSENSE_TEMPORAL_SERVER_ROOT_CA_CERT",
        "FISHSENSE_NRP_KUBECONFIG_PATH",
        "FISHSENSE_NRP_NAMESPACE",
    ):
        assert env[key] == orchestrator[key], key
    assert sync["image"] == services()["orchestrator"]["image"]
    assert sync["command"][-1] == "fishsense_services_orchestrator.ops.cert_sync"


def test_the_processor_secret_sync_keeps_the_processors_secret_on_its_cluster():
    """2026-10-15: the slot keeps `fishsense-processor-secrets` (and the
    weights it pins) on every converge, as the cert sync keeps the Temporal
    leaf: the orchestrator's image, cluster and NRP identity, and its own
    render of the two Garage keys the processor is given."""
    orchestrator = environment(services()["orchestrator"])
    sync = services()["nrp-processor-secret-sync"]
    env = environment(sync)
    for key in ("FISHSENSE_NRP_KUBECONFIG_PATH", "FISHSENSE_NRP_NAMESPACE"):
        assert env[key] == orchestrator[key], key
    assert sync["image"] == services()["orchestrator"]["image"]
    assert sync["command"][-1] == (
        "fishsense_services_orchestrator.ops.processor_secret_sync"
    )
    assert f"{TENANT_RUN}/secrets/processor-secret-sync.env" in env_files(sync)
    # Only the sync holds the model-weights key on the slot.
    holders = {
        name
        for name, service in services().items()
        if f"{TENANT_RUN}/secrets/processor-secret-sync.env" in env_files(service)
    }
    assert holders == {"nrp-processor-secret-sync"}


def test_the_cert_sync_timer_restarts_the_compose_container():
    """cert-sync-timer.nix re-runs the one-shot by container name; compose
    must give it that name, or the timer starts nothing."""
    name = services()["nrp-temporal-cert-sync"]["container_name"]
    timer = (INCUS / "cert-sync-timer.nix").read_text()
    assert f"start --attach {name}" in timer


def test_the_cert_sync_timer_requires_the_stack():
    """The container exists only while fishsense.service is up, and After=
    alone orders nothing the timer didn't queue itself. Without Requires= a
    boot-time catch-up run raced (and, when the stack never started, failed on)
    a missing container: 2026-12-19."""
    timer = (INCUS / "cert-sync-timer.nix").read_text()
    assert 'requires = ["fishsense.service"];' in timer
    assert 'after = ["fishsense.service"];' in timer


# --- secrets --------------------------------------------------------------------------


def test_every_env_file_is_a_render_and_every_render_is_used():
    """vault-agent is fail-closed on a referenced path but compose is
    fail-closed on a missing env_file: both have to agree, file by file."""
    used = set()
    for name, service in services().items():
        for path in env_files(service):
            if path.startswith(TENANT_RUN):
                assert path in renders(), f"{name}: {path} is rendered by nothing"
                used.add(path)
    rendered_env_files = {d for d in renders() if d.endswith(".env")}
    assert rendered_env_files == used


def test_only_optional_renders_are_soft():
    """Soft (errorOnMissingKey=false) means "render empty": right for what the
    stack runs without -- the NRP kubeconfig (v1 secrets.nix), and the mobile
    client and the tenant stores, which krg-infra seeds after this deploys
    (docs/handoff/krg-infra): until then the API accepts web tokens only and
    no tenant can sync. Their absence must not take down the fishsense.vm
    cert and with it the whole slot. Wrong for anything the stack needs to
    start, which must fail closed."""
    soft = {d for d, r in renders().items() if r.soft}
    assert soft == {
        f"{TENANT_RUN}/nrp/kubeconfig",
        f"{TENANT_RUN}/secrets/api-mobile.env",
        f"{TENANT_RUN}/object-stores/stores.json",
    }


def test_no_secret_is_committed_in_the_compose():
    """Anything that looks like a credential comes from a render. Paths to a
    render (a cert, a key file) are fine."""
    secretish = re.compile(
        r"PASSWORD|SECRET|TOKEN|API_KEY|ACCESS_KEY|DATABASE_URL|AUTH_SECRET"
    )
    for name, service in services().items():
        for key, value in environment(service).items():
            if secretish.search(key) and not value.startswith(TENANT_RUN):
                pytest.fail(f"{name}: {key} is set in the compose, not rendered")


def test_every_rendered_value_comes_from_openbao():
    """A render line whose value is literal is a committed secret."""
    for render in renders().values():
        for name, template in render.variables.items():
            assert "{{" in template, f"{render.destination}: {name} is literal"
            assert render.sources[name], f"{render.destination}: {name} reads no field"


def test_every_database_url_render_escapes_the_password():
    """A password is interpolated into a URL: `@`, `/` or `:` in it would
    re-parse the DSN. `urlquery` escapes them (and the seeds are hex anyway,
    docs/cutover.md)."""
    for render in renders().values():
        for name, template in render.variables.items():
            if name.endswith("DATABASE_URL"):
                assert re.search(r"\{\{[^}]*\|\s*urlquery\s*\}\}", template), name


# --- who holds which credential -----------------------------------------------------


def _holders(variable: str) -> set[str]:
    return {n for n, s in services().items() if variable in service_env(s)}


def test_only_the_migrations_hold_the_owners_dsn():
    """PLAN.md §9.10: the API runs as the app role and is never configured
    with the owner's DSN (settings.MigrationSettings). The smoke test reads the
    schema as the owner, as `migrate` does, and is run by hand."""
    assert _holders("FISHSENSE_MIGRATION_DATABASE_URL") == {"migrate", "smoke"}


def test_only_the_backup_holds_the_backup_credential():
    """The backup role bypasses RLS and reads every tenant; the orchestrator
    must never hold it (ops/backup/settings.py). The bootstrap sets it."""
    assert _holders("FISHSENSE_BACKUP_DATABASE_PASSWORD") == {"backup"}


def test_the_web_holds_no_database_credential():
    """It is the internet-facing process; it reaches data only through the API."""
    env = service_env(services()["web"])
    assert not [k for k in env if "DATABASE" in k or k.startswith("FISHSENSE_NAS")]


def test_the_runtime_roles_and_databases():
    api = service_env(services()["api"])["FISHSENSE_DATABASE_URL"]
    orchestrator = service_env(services()["orchestrator"])["FISHSENSE_DATABASE_URL"]
    migrate = service_env(services()["migrate"])

    assert api == orchestrator
    assert re.fullmatch(rf"postgresql\+asyncpg://fishsense_app:[^@]+@postgres:5432/{V2_DATABASE}", api)  # fmt: skip
    assert re.fullmatch(
        rf"postgresql\+psycopg://fishsense_owner:[^@]+@postgres:5432/{V2_DATABASE}",
        migrate["FISHSENSE_MIGRATION_DATABASE_URL"],
    )
    # migrate-v1 reads v1's database read-only: as the backup role, which holds
    # pg_read_all_data and writes nothing -- v1's database is never modified.
    assert re.fullmatch(
        rf"postgresql\+psycopg://fishsense_backup:[^@]+@postgres:5432/{V1_DATABASE}",
        migrate["FISHSENSE_V1_DATABASE_URL"],
    )


def test_the_api_accepts_the_webs_tokens():
    """The web's access tokens carry its client id as `aud`; the API must list
    it (decision 7: OIDC audiences for web), and trust the issuer that signs
    them."""
    api = renders()[f"{TENANT_RUN}/secrets/api.env"].sources
    web = renders()[f"{TENANT_RUN}/secrets/web.env"].sources
    assert api["FISHSENSE_OIDC_AUDIENCES"] == web["AUTH_AUTHENTIK_ID"]
    assert api["FISHSENSE_OIDC_ISSUER"] == web["AUTH_AUTHENTIK_ISSUER"]


def test_the_api_accepts_the_mobile_clients_tokens():
    """The mobile app is its own Authentik application (a public client),
    so its own issuer, with its client id as the audience (PLAN.md §9.6)."""
    api = services()["api"]
    mobile = renders()[f"{TENANT_RUN}/secrets/api-mobile.env"]

    assert f"{TENANT_RUN}/secrets/api-mobile.env" in env_files(api)
    assert mobile.sources["FISHSENSE_OIDC_MOBILE_ISSUER"] == [
        ("oidc/mobile", "issuer_url")
    ]
    assert mobile.sources["FISHSENSE_OIDC_MOBILE_AUDIENCES"] == [
        ("oidc/mobile", "client_id")
    ]


def test_a_half_seeded_mobile_client_renders_nothing():
    """The mobile render is soft, so a secret holding only one of its keys
    rendered one variable and "<no value>" for the other, and the API refused
    to start (review of v0.6.1). Both render together or neither does."""
    mobile = renders()[f"{TENANT_RUN}/secrets/api-mobile.env"]

    assert mobile.soft
    assert "{{ if and .Data.data.issuer_url .Data.data.client_id }}" in mobile.contents


def test_the_orchestrator_presigns_renders_in_each_tenants_own_store():
    """Renders live in the tenant's bucket (2026-10-19), and only the API and
    the orchestrator hold the tenant stores: the orchestrator presigns each
    render's PUT for the processor and checks what was stored. The same file
    as the API's, mounted the same way; presigned for the public endpoint the
    processor reaches."""
    orchestrator = services()["orchestrator"]
    env = service_env(orchestrator)

    assert (f"{TENANT_RUN}/object-stores", f"{TENANT_RUN}/object-stores") in volumes(
        orchestrator
    )
    assert (
        env["FISHSENSE_TENANT_STORES_FILE"] == f"{TENANT_RUN}/object-stores/stores.json"
    )
    assert env["FISHSENSE_OBJECT_STORE_PUBLIC_URL"] == "https://s3.e4e.ucsd.edu"
    assert "0" in [str(g) for g in orchestrator.get("group_add", [])]
    # Renders run on demand until enabled: a reviewed diff here.
    assert env["FISHSENSE_RENDERS_ENABLED"] == "false"


def test_the_shadow_calibration_ships_off():
    """The shadow size-constancy calibration (docs/shadow-size-constancy.md)
    runs only when the author enables it, and the backfill is the author's
    call: explicit here, so turning it on is a reviewed diff."""
    env = service_env(services()["orchestrator"])
    assert env["FISHSENSE_SHADOW_CALIBRATION_ENABLED"] == "false"


def test_the_slate_pose_calibration_is_on():
    """The slate-pose calibration (0078/0079) answers with its error bar for
    every mission with a slate template. Its read-only validation on all 143
    of them (2026-10-27: 102 answers, 16 of the 17 with a human calibration
    within two bars) was reviewed and the owner turned it on: explicit here,
    so turning it off again is a reviewed diff."""
    env = service_env(services()["orchestrator"])
    assert env["FISHSENSE_AUTOMATIC_RESULTS_SLATE_POSE_ENABLED"] == "true"


def test_the_api_reads_each_tenants_own_store():
    """Bucket-per-tenant (PLAN.md §9.11): the API presigns each tenant's
    uploads with that tenant's key, from the stores krg-infra provisions. The
    render is root-only, so the API reads it as group 0 (as the orchestrator
    reads its renders); only that directory is mounted, not the other
    services' secrets."""
    api = services()["api"]
    env = service_env(api)
    stores = renders()[f"{TENANT_RUN}/object-stores/stores.json"]

    # krg-infra #566: a platform-derived secret, under its `generated` glob.
    assert "secret/data/tenants/fishsense/generated/object_stores" in stores.contents
    assert ".Data.data.stores_json" in stores.contents
    assert (f"{TENANT_RUN}/object-stores", f"{TENANT_RUN}/object-stores") in volumes(
        api
    )
    assert not mounts(api, f"{TENANT_RUN}/secrets")
    assert (
        env["FISHSENSE_TENANT_STORES_FILE"] == f"{TENANT_RUN}/object-stores/stores.json"
    )
    assert (
        env["FISHSENSE_OBJECT_STORE_ENDPOINT_URL"]
        == env["FISHSENSE_OBJECT_STORE_PUBLIC_URL"]
    )
    assert "0" in [str(g) for g in api.get("group_add", [])]


# --- the backup ------------------------------------------------------------------------


def test_the_backup_dumps_v2_v1s_archive_and_superset():
    """Decision 8: v2's backup replaces v1's backup-worker, and v1's database
    is the rollback's and the archive's."""
    env = environment(services()["backup"])
    import json

    assert set(json.loads(env["FISHSENSE_BACKUP_DATABASES"])) == {
        V2_DATABASE,
        V1_DATABASE,
        "superset",
    }


def test_the_backup_writes_where_v1s_pruning_cannot_reach():
    """v1's dumps live at {root}/fishsense/*.dump under v1's root, and both
    backups keep 14 per folder. Sharing v1's root, v2's dump of the `fishsense`
    database would land in v1's folder and v2's prune would delete v1's last
    pre-cutover dumps: the rollback's insurance."""
    env = environment(services()["backup"])
    assert (
        env["FISHSENSE_BACKUP_NAS_ROOT_PATH"]
        != "/fishsense_process_work/database_backups"
    )
    assert env["FISHSENSE_BACKUP_DATABASE_USER"] == "fishsense_backup"


# --- the working directory -------------------------------------------------------------


def test_every_relative_bind_is_linked_into_the_working_directory():
    """compose resolves `./x` against /var/lib/krg/fishsense, not the store;
    workdir.nix links each there. A forgotten one is silent: docker creates the
    missing source as an EMPTY directory (v1 workdir.nix, nrp_cert_sync)."""
    linked = set(re.findall(r"/var/lib/krg/fishsense/(\S+)", WORKDIR_NIX.read_text()))
    for name, service in services().items():
        sources = [s for s, _ in volumes(service)] + env_files(service)
        for source in sources:
            if source.startswith("./"):
                top = source[2:].split("/")[0]
                assert top in linked, f"{name}: {source} is not linked"
                assert (INCUS / top).exists(), f"{name}: {source} is not committed"


def test_compose_env_is_linked_as_the_project_env():
    """`.env` in the project directory is how compose learns COMPOSE_PROFILES."""
    assert re.search(
        r"/var/lib/krg/fishsense/\.env\s.*compose\.env", WORKDIR_NIX.read_text()
    )


# --- routing -----------------------------------------------------------------------------


def _dynamic() -> dict:
    import yaml

    return yaml.safe_load((INCUS / "traefik-dynamic.yml").read_text())


def test_the_two_hosts_route_to_the_two_services():
    http = _dynamic()["http"]
    hosts = {
        re.search(r"Host\(`([^`]+)`\)", r["rule"]).group(1): r["service"]
        for r in http["routers"].values()
    }
    assert hosts == {
        "fishsense.e4e.ucsd.edu": "web",
        "api.fishsense.e4e.ucsd.edu": "api",
    }
    for name, backend in http["services"].items():
        url = backend["loadBalancer"]["servers"][0]["url"]
        host, port = re.fullmatch(r"http://([a-z-_]+):(\d+)", url).groups()
        assert host in services(), f"{name} -> {host}: no such service"
        assert port in [str(p) for p in services()[host].get("expose", [])], url


def test_the_api_route_has_no_forward_auth():
    """v2's API validates bearer tokens itself (auth.TokenValidator). v1's
    forwardAuth outpost in front of it would 302 every API client to a login
    page; it and its outpost are gone."""
    http = _dynamic()["http"]
    assert "middlewares" not in http
    assert all("middlewares" not in r for r in http["routers"].values())
    assert "authentik-outpost" not in services()


def test_every_route_serves_the_vault_agent_cert():
    tls = _dynamic()["tls"]
    cert = tls["stores"]["default"]["defaultCertificate"]["certFile"]
    assert cert == "/etc/traefik/tls/fishsense.vm.crt"
    assert (f"{TENANT_RUN}/tls", "/etc/traefik/tls") in volumes(services()["traefik"])


# --- superset ------------------------------------------------------------------------------


def test_superset_is_retired():
    """Retired 2026-10-23: no sign-in since 2026-10-02, and per-tenant
    analytics live in the portal (RLS gives Superset's one role one tenant).
    Its `superset` database stays, dumped by the backup, as the archive."""
    names = set(services())
    assert not {n for n in names if "superset" in n or n == "valkey"}
    assert not {"superset_home", "valkey_data"} & set(compose()["volumes"])
    assert "superset" not in (INCUS / "compose.env").read_text().lower()
    secrets = (INCUS / "secrets.nix").read_text()
    assert "superset.env" not in secrets
    assert ".Data.data.analytics_password" not in secrets  # no render reads it
    assert not re.search(r"L\+ \S*superset", (INCUS / "workdir.nix").read_text())
    assert not (INCUS / "superset_volumes").exists()


def test_the_smoke_test_runs_only_when_asked():
    assert services()["smoke"].get("profiles") == ["ops"]
    assert services()["smoke"]["image"] == services()["orchestrator"]["image"]


# --- reading the platform's renders ------------------------------------------------

#: Platform renders under /run/tenant that a v2 service mounts. vault-agent writes
#: them 0640 root:root in 0750/0755 dirs (krg-infra nix/modules/services/
#: vault-agent.nix defaults; the Temporal key is 0640 in tenant.nix).
ROOT_GROUP_RENDERS = ("temporal", "nrp")


def _v2_image(service: dict) -> bool:
    return service.get("image", "").startswith(f"{GHCR}/fishsense-services-")


@pytest.mark.parametrize("render", ROOT_GROUP_RENDERS)
def test_every_v2_service_that_mounts_a_root_render_can_read_it(render):
    """v2's images run as uid 10001 (Dockerfile `USER app`), and the platform
    writes the Temporal key and the NRP kubeconfig readable by root's group
    only. v1's workers ran as root, so it never mattered; v2's would fail to
    reach Temporal and NRP on the slot (krg-infra's cutover review, 2026-10-01).
    Joining group 0 reads them without running as root."""
    mounting = {
        n: s
        for n, s in services().items()
        if mounts(s, f"{TENANT_RUN}/{render}") and _v2_image(s)
    }
    assert mounting, f"nothing mounts /run/tenant/{render}"
    for name, service in mounting.items():
        assert "0" in [str(g) for g in service.get("group_add", [])], name


def test_no_v2_service_runs_as_root():
    """Group 0 is the whole grant: the services still run as uid 10001."""
    for name, service in services().items():
        if _v2_image(service):
            assert str(service.get("user", "")) not in ("0", "root"), name


def test_the_web_service_account_is_the_one_the_platform_writes():
    """krg-infra #550 creates `svc-fishsense-web` and writes its app password to
    `tenants/fishsense/oidc/web-service-account` -- `oidc/` being the only tenant
    prefix tofu may write. Rendering it from there leaves the owner nothing to
    copy, and nothing to fall out of step when the platform rotates it."""
    web = [
        r for r in renders().values() if "FISHSENSE_API_SERVICE_USERNAME" in r.variables
    ]
    assert len(web) == 1
    paths = {path for sources in web[0].sources.values() for path, _ in sources}
    assert "oidc/web-service-account" in paths
    assert not any("web_service_account" in (p or "") for p in paths)


def test_every_nas_client_signs_in_to_smb_on_the_krg_domain():
    """The NAS client prefers SMB (FileStation alone broke the NAS under v1),
    and builds its SMB login from the FileStation username. That username is
    the bare `svc_fishsense`, which FileStation accepts but SMB checks against
    the NAS's *local* accounts: every probe failed, and three failures in a
    day had the NAS block krg-nat -- every tenant's address -- on 2026-10-07.
    The domain is set beside it, for SMB alone."""
    nas_clients = {
        name: environment(service)
        for name, service in services().items()
        if "FISHSENSE_NAS_URL" in environment(service)
    }
    assert set(nas_clients) == {"orchestrator", "backup"}
    for name, env in nas_clients.items():
        assert env.get("SYNOLOGY_FS_SMB_DOMAIN") == "KRG", name


def test_the_migrations_name_the_orchestrator_as_it_names_itself():
    """`add-tenant` and `serve-tenants` run in `migrate` and make the
    orchestrator a member of every tenant (the owner, 2026-10-21). They must
    name the same subject the orchestrator signs in as, or the grant would go
    to nobody."""
    env = {name: service_env(s) for name, s in services().items()}

    assert env["migrate"]["FISHSENSE_ORCHESTRATOR_SUB"] == (
        env["orchestrator"]["FISHSENSE_ORCHESTRATOR_SUB"]
    )
