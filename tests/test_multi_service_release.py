"""The release of the API and agent together, and its database and configuration gates.

Uses the fake Docker of test_digest_deployment. The same paths were run against
real Docker, PostgreSQL and a registry (docs/HW3-M2-INTEGRATION.md).
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

import scripts.deploy_release as release
from scripts.deploy_release import (
    DeploymentConfig,
    DeploymentError,
    finalize_release,
    rebaseline_release,
    record_external_failure,
    recover_release,
)
from tests import test_digest_deployment as base
from tests.test_digest_deployment import (
    AGENT_DATABASE_URL,
    APP_DATABASE_URL,
    B_REFERENCE,
    B_SHA,
    REFERENCE,
    SHA,
    FakeDockerRunner,
    host_deploy,
    release_b,
    succeeds,
)

ROOT = Path(__file__).parent.parent
deployment = base.deployment


def read(config: DeploymentConfig, name: str) -> dict:
    return json.loads((config.state_dir / name).read_text())


def replaced(runner: FakeDockerRunner, since: int = 0) -> list[list[str]]:
    return [c for c in runner.commands[since:] if {"up", "stop", "rm"} & set(c)]


def first_install(deployment: DeploymentConfig) -> FakeDockerRunner:
    runner = FakeDockerRunner()
    runner.container_kind = "absent"
    host_deploy(deployment, runner)
    finalize_release(deployment, runner=runner)
    return runner


# --- both services ------------------------------------------------------------


def test_one_digest_runs_as_api_and_agent_and_both_are_recorded(deployment: DeploymentConfig):
    runner = first_install(deployment)
    up = next(c for c in runner.commands if "up" in c)
    assert up[-2:] == ["api", "agent"] and runner.agent_reference == REFERENCE
    known_good = read(deployment, "known-good.json")
    assert known_good["running"]["companions"]["agent"]["image_reference"] == REFERENCE
    record = known_good["compatibility"]
    assert record["services"] == ["api", "agent"] and record["database_schema_version"] == "0006"
    assert f"DOCSTORE_RELEASE={SHA}" in runner.interpolation_contents


def test_both_services_are_checked_for_readiness(deployment: DeploymentConfig):
    ports: list[int] = []
    runner = FakeDockerRunner()
    release.deploy_release(deployment, runner=runner, readiness=lambda port, _timeout: ports.append(port))
    assert ports[-2:] == [18000, 18001]


def test_an_agent_that_is_not_ready_rolls_the_whole_release_back(deployment: DeploymentConfig, tmp_path: Path):
    runner = first_install(deployment)
    b = release_b(deployment, tmp_path)

    def agent_never_ready(port: int, _timeout: int) -> None:
        if port == 18001 and runner.agent_reference == B_REFERENCE:
            raise DeploymentError("synthetic agent not ready")

    outcome = release.deploy_release(b, runner=runner, readiness=agent_never_ready)
    assert outcome["result"] == "deployment_failed"
    assert runner.running_image_reference == REFERENCE and runner.agent_reference == REFERENCE


def test_an_agent_with_another_image_is_rejected_after_start(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    runner.agent_changes = {"Image": "sha256:" + "0" * 64}
    outcome = host_deploy(deployment, runner)
    assert outcome["result"] == "deployment_failed"


def test_rolling_back_the_first_release_restores_the_milestone_1_api_alone(deployment: DeploymentConfig):
    runner = FakeDockerRunner()  # a Milestone 1 container is running
    host_deploy(deployment, runner)
    assert runner.agent_reference == REFERENCE
    record_external_failure(deployment, "public_https", runner=runner, readiness=succeeds)
    assert runner.container_kind == "legacy_restored" and runner.agent_reference is None
    assert "DOCSTORE_RELEASE=legacy" in (
        deployment.state_dir / "history" / deployment.deployment_id / "rollback.interpolation.env").read_text()
    assert finalize_release(deployment, runner=runner)["rollback_result"] == "rollback_succeeded"


def test_an_unrecorded_agent_container_stops_a_release(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    runner.agent_reference = B_REFERENCE  # left over, no known-good release recorded
    with pytest.raises(DeploymentError, match="agent"):
        host_deploy(deployment, runner)
    assert not replaced(runner)


# --- the database gate --------------------------------------------------------


@pytest.mark.parametrize("state", ["behind", "missing", "ahead"])
def test_nothing_is_replaced_unless_the_database_is_at_the_release(deployment: DeploymentConfig, state: str):
    runner = FakeDockerRunner()
    runner.schema_state = state
    with pytest.raises(DeploymentError, match="release_data"):
        host_deploy(deployment, runner)
    assert not replaced(runner) and runner.container_kind == "legacy"


def test_an_unreachable_database_refuses_the_release(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    runner.schema_unavailable = True
    with pytest.raises(DeploymentError, match="not reachable"):
        host_deploy(deployment, runner)
    assert not replaced(runner)


def test_the_tooling_never_migrates_or_downgrades():
    text = (ROOT / "scripts" / "deploy_release.py").read_text(encoding="utf-8")
    assert '"alembic"' not in text and "downgrade" not in text.split('"""', 2)[2]
    data = (ROOT / "scripts" / "release_data.sh").read_text(encoding="utf-8")
    assert "scripts/db/backup.sh" in data and "scripts/db/migrate.sh" in data
    for forbidden in ("alembic downgrade", "down -v", "restore.sh", "promote_restore"):
        assert forbidden not in data


def test_a_release_with_a_newer_schema_can_roll_back_to_the_older_release(
        deployment: DeploymentConfig, tmp_path: Path):
    runner = first_install(deployment)
    b = release_b(deployment, tmp_path)
    runner.schema_revisions = [*runner.schema_revisions, "0007"]
    host_deploy(b, runner)
    runner.schema_state = "ahead"  # what the older image reports about the newer database
    outcome = record_external_failure(b, "public_https", runner=runner, readiness=succeeds)
    assert outcome["rollback_result"].startswith("rollback_host_verified")
    assert runner.running_image_reference == REFERENCE


def test_a_rollback_target_whose_database_is_behind_needs_a_person(deployment: DeploymentConfig, tmp_path: Path):
    runner = first_install(deployment)
    b = release_b(deployment, tmp_path)
    host_deploy(b, runner)
    runner.schema_state = "behind"
    with pytest.raises(DeploymentError):
        record_external_failure(b, "public_https", runner=runner, readiness=succeeds)
    assert read(b, "reservation.json")["status"] == "manual_recovery_required"


# --- configuration ------------------------------------------------------------


@pytest.mark.parametrize("line, message", [
    ("AUTH_MODE=dev", "development sign-in"),
    ("ENV=development", "ENV"),
    ("ENV=test", "ENV"),
    ("LOCAL_SLACK_SIGN_IN=1", "local-only"),
    ("LOCAL_AUTH_DATABASE=1", "local-only"),
    ("RELEASE=abc1234", "RELEASE"),
])
def test_an_env_file_cannot_weaken_sign_in_or_set_the_release(deployment: DeploymentConfig, line: str, message: str):
    with deployment.runtime_env_path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    runner = FakeDockerRunner()
    with pytest.raises(DeploymentError, match=message):
        host_deploy(deployment, runner)
    assert runner.commands == []


@pytest.mark.parametrize("value", [
    "*", "0.0.0.0", "::", "0.0.0.0/0", "::/0", "172.18.0.0/16", "172.18.0.1/32", "gateway", "nginx.local", "172.18.0.1,*",
    "172.18.0.1,", ",172.18.0.1", "172.18.0.1,,172.18.0.2", "", " ", "172.18.0.256", "ff02::1", "http://172.18.0.1",
])
def test_the_trusted_proxy_list_must_be_exact_addresses_never_a_wildcard(deployment: DeploymentConfig, value: str):
    with deployment.runtime_env_path.open("a", encoding="utf-8") as handle:
        handle.write(f"FORWARDED_ALLOW_IPS={value}\n")
    runner = FakeDockerRunner()
    with pytest.raises(DeploymentError, match="FORWARDED_ALLOW_IPS") as raised:
        host_deploy(deployment, runner)
    assert runner.commands == []
    assert value.strip() == "" or value not in str(raised.value)


def test_production_sign_in_needs_an_explicit_trusted_proxy(deployment: DeploymentConfig):
    # Without it the API trusts only 127.0.0.1, which is not where Nginx is seen from, so every sign-in request would be
    # refused as "not HTTPS": a deployment that cannot work, caught before anything is replaced.
    with deployment.runtime_env_path.open("a", encoding="utf-8") as handle:
        handle.write("PRODUCTION_SLACK_SIGN_IN=1\n")
    runner = FakeDockerRunner()
    with pytest.raises(DeploymentError, match="FORWARDED_ALLOW_IPS"):
        host_deploy(deployment, runner)
    assert runner.commands == []


@pytest.mark.parametrize("value", ["172.18.0.1", "172.18.0.1, 172.18.0.5", "127.0.0.1", "fd00::1"])
def test_exact_gateway_addresses_are_accepted(deployment: DeploymentConfig, value: str):
    with deployment.runtime_env_path.open("a", encoding="utf-8") as handle:
        handle.write(f"PRODUCTION_SLACK_SIGN_IN=1\nFORWARDED_ALLOW_IPS={value}\n")
    release.validate_runtime(deployment)


def test_a_wildcard_is_refused_in_the_agent_file_too(deployment: DeploymentConfig):
    assert deployment.agent_env_path is not None
    deployment.agent_env_path.write_text(f"DATABASE_URL={AGENT_DATABASE_URL}\nFORWARDED_ALLOW_IPS=*\n", encoding="utf-8")
    with pytest.raises(DeploymentError, match="FORWARDED_ALLOW_IPS"):
        host_deploy(deployment, FakeDockerRunner())


@pytest.mark.parametrize("content, message", [
    ("AGENT_MODEL_PROVIDER=fake\n", "DATABASE_URL"),
    (f"DATABASE_URL={APP_DATABASE_URL}\n", "docstore_agent"),
    ("DATABASE_URL=sqlite:///./local.db\n", "postgresql"),
    (f"DATABASE_URL={AGENT_DATABASE_URL}\nDROPBOX_REFRESH_TOKEN=x\n", "provider settings"),
    (f"DATABASE_URL={AGENT_DATABASE_URL}\nTOKEN_ENCRYPTION_KEY=x\n", "provider settings"),
    (f"DATABASE_URL={AGENT_DATABASE_URL}\nAUTH_MODE=dev\n", "development sign-in"),
    (f"DATABASE_URL={AGENT_DATABASE_URL}\nAGENT_MODEL_PROVIDER=anthropic\n", "AGENT_MODEL_NAME"),
])
def test_the_agent_file_is_least_privilege(deployment: DeploymentConfig, content: str, message: str):
    assert deployment.agent_env_path is not None
    deployment.agent_env_path.write_text(content, encoding="utf-8")
    runner = FakeDockerRunner()
    with pytest.raises(DeploymentError, match=message):
        host_deploy(deployment, runner)
    assert runner.commands == []


def test_the_api_must_use_its_own_database_role(deployment: DeploymentConfig):
    text = deployment.runtime_env_path.read_text(encoding="utf-8")
    deployment.runtime_env_path.write_text(text.replace("docstore_app:", "docstore_owner:"), encoding="utf-8")
    with pytest.raises(DeploymentError, match="docstore_app") as raised:
        host_deploy(deployment, FakeDockerRunner())
    assert "synthetic-app-password" not in str(raised.value)


def test_passwords_stay_out_of_release_state(deployment: DeploymentConfig):
    first_install(deployment)
    for path in deployment.state_dir.rglob("*"):
        if path.is_file():
            text = path.read_bytes().decode("utf-8", errors="replace")
            assert "synthetic-app-password" not in text and "synthetic-agent-password" not in text, path.name


@pytest.mark.parametrize("key", ["ENV", "AUTH_MODE"])
def test_rendered_compose_must_force_production_sign_in(deployment: DeploymentConfig, key: str):
    runner = FakeDockerRunner()
    runner.rendered_changes = {"environment": {"ENV": "production", "AUTH_MODE": "session"} | {key: "dev"}}
    with pytest.raises(DeploymentError, match="production sign-in"):
        host_deploy(deployment, runner)
    assert not replaced(runner)


def test_a_changed_agent_file_blocks_the_next_release(deployment: DeploymentConfig, tmp_path: Path):
    runner = first_install(deployment)
    assert deployment.agent_env_path is not None
    with deployment.agent_env_path.open("a", encoding="utf-8") as handle:
        handle.write("AGENT_MAX_CONCURRENT_RUNS=2\n")
    since = len(runner.commands)
    with pytest.raises(DeploymentError, match="agent_configuration_fingerprint"):
        host_deploy(release_b(deployment, tmp_path), runner)
    assert not replaced(runner, since)


# --- re-baselining ------------------------------------------------------------


def changed_configuration(deployment: DeploymentConfig) -> tuple[FakeDockerRunner, str]:
    runner = first_install(deployment)
    with deployment.runtime_env_path.open("a", encoding="utf-8") as handle:
        handle.write("PROPOSAL_TTL_SECONDS=3600\n")
    return runner, read(deployment, "known-good.json")["compatibility"]["compatibility_id"]


def test_rebaselining_needs_the_recorded_evidence_to_be_named(deployment: DeploymentConfig):
    runner, _ = changed_configuration(deployment)
    since = len(runner.commands)
    for wrong in ("", "sha256:" + "0" * 64):
        with pytest.raises(DeploymentError, match="compatibility id"):
            rebaseline_release(replace(deployment, deployment_id="r1"), wrong, runner=runner, readiness=succeeds)
    assert not replaced(runner, since)


def test_rebaselining_recreates_the_known_good_release_and_records_it(
        deployment: DeploymentConfig, tmp_path: Path):
    runner, previous = changed_configuration(deployment)
    since = len(runner.commands)
    outcome = rebaseline_release(replace(deployment, deployment_id="r1"), previous, runner=runner, readiness=succeeds)
    assert outcome["compatibility_id"] != previous
    up = next(c for c in runner.commands[since:] if "up" in c)
    assert "--force-recreate" in up and up[-2:] == ["api", "agent"]
    known_good = read(deployment, "known-good.json")
    assert known_good["image_reference"] == REFERENCE
    assert known_good["compatibility"]["compatibility_id"] == outcome["compatibility_id"]
    history = read(deployment, "history/r1/rebaseline.json")
    assert history["previous_compatibility"]["compatibility_id"] == previous
    b = release_b(deployment, tmp_path)
    assert host_deploy(b, runner)["result"] == "host_verified_pending_external_checks"
    assert B_SHA in runner.interpolation_contents


def test_a_failed_rebaseline_leaves_the_record_unchanged(deployment: DeploymentConfig):
    runner, previous = changed_configuration(deployment)

    def never_ready(_port: int, _timeout: int) -> None:
        raise DeploymentError("synthetic not ready")

    with pytest.raises(DeploymentError, match="not ready"):
        rebaseline_release(replace(deployment, deployment_id="r1"), previous, runner=runner, readiness=never_ready)
    assert read(deployment, "known-good.json")["compatibility"]["compatibility_id"] == previous


def test_rebaselining_is_refused_while_a_release_is_unresolved(deployment: DeploymentConfig, tmp_path: Path):
    runner = first_install(deployment)
    previous = read(deployment, "known-good.json")["compatibility"]["compatibility_id"]
    b = release_b(deployment, tmp_path)
    host_deploy(b, runner)  # awaiting external verification
    with pytest.raises(DeploymentError, match="unresolved"):
        rebaseline_release(replace(deployment, deployment_id="r1"), previous, runner=runner, readiness=succeeds)
    recover_release(b, runner=runner, readiness=succeeds)


# --- readiness probe ------------------------------------------------------------


@pytest.mark.parametrize("answers, ready", [
    ({"health": (200, {"status": "ok"}), "ready": (200, {"status": "ok"}), "": (200, {"status": "ok"})}, True),
    ({"health": (200, {"status": "ok"}), "ready": (404, {}), "": (200, {"status": "ok"})}, True),  # Milestone 1
    ({"health": (200, {"status": "ok"}), "ready": (200, {"status": "ok"}), "": (404, {})}, True),  # the agent
    ({"health": (200, {"status": "ok"}), "ready": (503, {}), "": (200, {"status": "ok"})}, False),
    ({"health": (503, {}), "ready": (200, {"status": "ok"}), "": (200, {"status": "ok"})}, False),
])
def test_a_service_is_ready_only_when_its_readiness_says_so(
        monkeypatch: pytest.MonkeyPatch, answers: dict, ready: bool):
    def probe(url: str, _timeout: float) -> tuple[int, dict]:
        status, body = answers[url.split(":18000/", 1)[1].removeprefix("health/") if url.endswith("ready")
                               else url.split(":18000/", 1)[1]]
        if status == 503:
            raise DeploymentError("synthetic 503")
        return status, body

    monkeypatch.setattr(release, "http_probe", probe)
    if ready:
        release.wait_for_readiness(18000, 1)
    else:
        with pytest.raises(DeploymentError, match="did not become ready"):
            release.wait_for_readiness(18000, 1)


# --- the files themselves ---------------------------------------------------


def compose(name: str) -> dict:
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))


def test_production_compose_forces_production_and_keeps_ports_private():
    services = compose("compose.production.yaml")["services"]
    # The Slack bot is the only other service, and only behind its profile (tests/test_slack_deployment.py).
    assert set(services) == {"api", "agent", "slack"} and services["slack"]["profiles"] == ["slack"]
    assert all("profiles" not in services[name] for name in ("api", "agent"))
    for name, limit in (("api", release.API_MEMORY_BYTES), ("agent", release.AGENT_MEMORY_BYTES),
                        ("slack", release.SLACK_MEMORY_BYTES)):
        service = services[name]
        assert service["environment"]["ENV"] == "production" and service["environment"]["AUTH_MODE"] == "session"
        assert all(port.startswith("127.0.0.1:") for port in service["ports"])
        assert int(service["mem_limit"].removesuffix("m")) * 1024 * 1024 == limit
        assert "build" not in service and "healthcheck" in service
    assert "volumes" not in services["agent"]
    assert services["agent"]["env_file"] != services["api"]["env_file"]


def test_the_data_stack_publishes_nothing_and_reuses_the_team_database():
    data = compose("compose.data.yaml")
    assert all("ports" not in service for service in data["services"].values())
    for name in ("db", "db-tools"):
        assert data["services"][name]["extends"] == {"file": "compose.yaml", "service": name}
    assert data["networks"]["backend"]["internal"] is True
    assert "ports" not in compose("compose.yaml")["services"]["db"]


def test_the_verification_override_is_never_part_of_a_release():
    text = (ROOT / "scripts" / "deploy_release.py").read_text(encoding="utf-8")
    assert "compose.verification" not in text
    for workflow in (ROOT / ".github" / "workflows").glob("*.yml"):
        assert "compose.verification" not in workflow.read_text(encoding="utf-8"), workflow.name
    assert "tests/" not in (ROOT / ".dockerignore").read_text(encoding="utf-8")


def test_both_images_have_the_files_they_need_in_their_build_context():
    release_context = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    for source in re.findall(r"(?m)^COPY (?!--)(\S+) ", dockerfile):
        top = source.split("/")[0]
        assert any(line in (f"!{source}", f"!{source}/", f"!{top}/**") for line in release_context), source
    tools = (ROOT / "infra" / "db" / "Dockerfile.tools.dockerignore").read_text(encoding="utf-8")
    assert "!infra/db/tools/**" in tools


@pytest.mark.parametrize("script", ["scripts/release_data.sh", "tests/stack/host/run.sh", "scripts/db/migrate.sh"])
def test_scripts_run_by_name_are_stored_executable(script: str):
    # A Windows checkout does not show the mode; the VM's checkout needs it.
    listed = subprocess.run(["git", "ls-files", "-s", "--", script], cwd=ROOT, capture_output=True, text=True)
    if listed.returncode != 0 or not listed.stdout:
        pytest.skip("not a Git checkout")
    assert listed.stdout.startswith("100755 "), listed.stdout.split()[0]
