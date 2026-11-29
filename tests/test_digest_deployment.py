"""Deterministic behavior tests for the digest-only host deployment."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Mapping, Sequence

import pytest

from scripts.deploy_release import (
    CommandResult,
    CommandRunner,
    DeploymentConfig,
    DeploymentError,
    DeploymentLock,
    deploy_release,
    finalize_release,
    record_external_failure,
)
from tests.release_helpers import IMAGE_ID, REPOSITORY, SHA, write_evidence


ROOT = Path(__file__).parent.parent
LEGACY_IMAGE_ID = "sha256:" + "9" * 64
REFERENCE = REPOSITORY + "@sha256:" + "b" * 64


class FakeDockerRunner:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.environments: list[Mapping[str, str] | None] = []
        self.container_kind = "legacy"
        self.fail_pull = False
        self.fail_compose = False
        self.inspect_error: str | None = None
        self.image_changes: dict[str, object] = {}
        self.running_changes: dict[str, object] = {}
        self.existing_changes: dict[str, object] = {}
        self.rendered_changes: dict[str, object] = {}
        self.storage_free = 8 * 1024**3
        self.docker_config_path: Path | None = None
        self.docker_config_contents = ""
        self.interpolation_contents = ""

    def _legacy(self) -> dict[str, object]:
        value: dict[str, object] = {
            "Id": "legacy-container",
            "Image": LEGACY_IMAGE_ID,
            "Config": {
                "Image": "document-storage-api:legacy-local",
                "User": "10001:10001",
                "Labels": {
                    "com.docker.compose.project": "sandbox",
                    "com.docker.compose.service": "api",
                    "com.docker.compose.oneoff": "False",
                },
            },
            "State": {"Running": True},
        }
        value.update(self.existing_changes)
        return value

    def _candidate(self) -> dict[str, object]:
        value: dict[str, object] = {
            "Id": "candidate-container",
            "Image": IMAGE_ID,
            "Config": {
                "Image": REFERENCE,
                "User": "10001:10001",
                "Labels": {
                    "org.opencontainers.image.revision": SHA,
                    "com.docker.compose.project": "document-storage-production",
                    "com.docker.compose.service": "api",
                    "com.docker.compose.oneoff": "False",
                },
            },
            "State": {"Running": True},
            "NetworkSettings": {
                "Ports": {
                    "8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18000"}]
                }
            },
        }
        value.update(self.running_changes)
        return value

    def _image(self, legacy: bool = False) -> dict[str, object]:
        if legacy:
            return {
                "Id": LEGACY_IMAGE_ID,
                "Architecture": "amd64",
                "Os": "linux",
                "RepoDigests": [],
                "Config": {"User": "10001:10001", "Labels": {}, "ExposedPorts": {"8000/tcp": {}}},
            }
        value: dict[str, object] = {
            "Id": IMAGE_ID,
            "Architecture": "amd64",
            "Os": "linux",
            "RepoDigests": [REFERENCE],
            "Config": {
                "User": "appuser",
                "Labels": {"org.opencontainers.image.revision": SHA},
                "ExposedPorts": {"8000/tcp": {}},
            },
        }
        value.update(self.image_changes)
        return value

    def _rendered(self) -> dict[str, object]:
        service: dict[str, object] = {
            "image": REFERENCE,
            "pull_policy": "never",
            "container_name": "document-storage-api",
            "user": "10001:10001",
            "ports": [{
                "mode": "ingress",
                "target": 8000,
                "published": "18000",
                "protocol": "tcp",
                "host_ip": "127.0.0.1",
            }],
            "volumes": [{
                "type": "bind",
                "source": "",
                "target": "/app/secrets",
                "read_only": True,
            }],
            "mem_limit": 681574400,
            "pids_limit": 128,
        }
        service.update(self.rendered_changes)
        return {"services": {"api": service}}

    def run(
        self,
        args: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        input_text: str | None = None,
        timeout: int = 60,
        check: bool = True,
    ) -> CommandResult:
        del input_text, timeout
        command = list(args)
        self.commands.append(command)
        self.environments.append(env)
        if "--config" in command:
            path = Path(command[command.index("--config") + 1])
            self.docker_config_path = path
            self.docker_config_contents = (path / "config.json").read_text(encoding="utf-8")

        if "info" in command:
            return CommandResult(0, json.dumps({"DockerRootDir": "/var/lib/docker"}), "")
        if "run" in command and "statvfs" in command[-1]:
            return CommandResult(0, str(self.storage_free), "")
        if "pull" in command:
            if self.fail_pull:
                raise DeploymentError("synthetic pull failure")
            return CommandResult(0, "pulled", "")
        if "image" in command and "tag" in command:
            return CommandResult(0, "", "")
        if "image" in command and "inspect" in command:
            target = command[-1]
            legacy = target == LEGACY_IMAGE_ID or target.startswith("document-storage-rollback:")
            return CommandResult(0, json.dumps([self._image(legacy)]), "")
        if "compose" in command and "config" in command:
            if self.fail_compose:
                raise DeploymentError("synthetic compose failure")
            env_file = Path(command[command.index("--env-file") + 1])
            self.interpolation_contents = env_file.read_text(encoding="utf-8")
            rendered = self._rendered()
            service = rendered["services"]["api"]  # type: ignore[index]
            service["volumes"][0]["source"] = next(  # type: ignore[index]
                line.split("=", 1)[1]
                for line in self.interpolation_contents.splitlines()
                if line.startswith("DOCSTORE_SECRETS_DIR=")
            )
            return CommandResult(0, json.dumps(rendered), "")
        if "compose" in command and "up" in command:
            self.container_kind = "candidate"
            return CommandResult(0, "started", "")
        if "container" in command and "stop" in command:
            return CommandResult(0, "", "")
        if "container" in command and "rm" in command:
            self.container_kind = "absent"
            return CommandResult(0, "", "")
        if "container" in command and "inspect" in command:
            if self.inspect_error:
                result = CommandResult(1, "", self.inspect_error)
                if check:
                    raise DeploymentError(self.inspect_error)
                return result
            if self.container_kind == "absent":
                return CommandResult(1, "", f"Error response from daemon: No such container: {command[-1]}")
            value = self._legacy() if self.container_kind == "legacy" else self._candidate()
            return CommandResult(0, json.dumps([value]), "")
        result = CommandResult(1, "", "synthetic unsupported command")
        if check:
            raise DeploymentError(result.stderr)
        return result


@pytest.fixture
def deployment(tmp_path: Path) -> DeploymentConfig:
    manifest, origin = write_evidence(tmp_path)
    runtime = tmp_path / "runtime.env"
    runtime.write_text(
        "DROPBOX_ACCESS_TOKEN=synthetic-not-real\nCALENDAR_IMPL=fake\nTRACKER_IMPL=fake\n",
        encoding="utf-8",
    )
    runtime.chmod(0o600)
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    return DeploymentConfig(
        manifest_path=manifest,
        origin_path=origin,
        compose_path=ROOT / "compose.production.yaml",
        runtime_env_path=runtime,
        secrets_dir=secrets,
        state_dir=state,
        authorized_repository=REPOSITORY,
        deployment_id="local-test-1",
        host_port=18000,
        readiness_timeout=2,
        command_timeout=2,
        min_free_disk_mb=1,
        min_available_memory_mb=1,
        registry_auth=("synthetic-user", "synthetic-read-token"),
        allow_unknown_memory=True,
    )


def succeeds(_port: int, _timeout: int) -> None:
    return None


def command_has(runner: FakeDockerRunner, *parts: str) -> bool:
    return any(all(part in command for part in parts) for command in runner.commands)


def host_deploy(deployment: DeploymentConfig, runner: FakeDockerRunner) -> dict[str, object]:
    return deploy_release(deployment, runner=runner, readiness=succeeds)


def test_legacy_migration_preserves_image_and_known_good_until_finalization(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    outcome = host_deploy(deployment, runner)
    assert outcome["result"] == "host_verified_pending_external_checks"
    known_good = json.loads((deployment.state_dir / "known-good.json").read_text())
    assert known_good["image_id"] == LEGACY_IMAGE_ID
    assert known_good["local_backup_tag"].startswith("document-storage-rollback:legacy-")
    assert command_has(runner, "image", "tag", LEGACY_IMAGE_ID)
    assert command_has(runner, "container", "stop", "legacy-container")
    assert command_has(runner, "container", "rm", "legacy-container")
    assert command_has(runner, "compose", "up", "--no-build")
    assert (deployment.state_dir / "reservation.json").exists()

    final = finalize_release(deployment, runner=runner)
    assert final["result"] == "succeeded"
    assert not (deployment.state_dir / "reservation.json").exists()
    current = json.loads((deployment.state_dir / "known-good.json").read_text())
    assert current["image_id"] == IMAGE_ID
    attempt = json.loads((deployment.state_dir / "history/local-test-1/attempt.json").read_text())
    assert attempt["known_good_before"]["image_id"] == LEGACY_IMAGE_ID


def test_sudo_filtering_does_not_remove_compose_interpolation(deployment: DeploymentConfig):
    deployment = replace(deployment, docker_sudo=True)
    runner = FakeDockerRunner()
    host_deploy(deployment, runner)
    compose_calls = [
        (command, environment)
        for command, environment in zip(runner.commands, runner.environments)
        if "compose" in command
    ]
    assert compose_calls
    assert all(command[:3] == ["sudo", "-n", "docker"] for command, _ in compose_calls)
    assert all(not any(key.startswith("DOCSTORE_") for key in (environment or {})) for _, environment in compose_calls)
    assert f"DOCSTORE_IMAGE={REFERENCE}" in runner.interpolation_contents
    assert "DROPBOX_ACCESS_TOKEN" not in runner.interpolation_contents


def test_missing_runtime_configuration_fails_before_any_docker_command(deployment: DeploymentConfig):
    deployment.runtime_env_path.write_text("CALENDAR_IMPL=fake\n", encoding="utf-8")
    runner = FakeDockerRunner()
    with pytest.raises(DeploymentError, match="Dropbox credential"):
        host_deploy(deployment, runner)
    assert runner.commands == []
    outcome = json.loads((deployment.state_dir / "last-outcome.json").read_text())
    assert outcome["existing_service_preserved"] is True


@pytest.mark.parametrize("failure", ["pull", "compose"])
def test_pre_replacement_failure_preserves_existing_service(deployment: DeploymentConfig, failure: str):
    runner = FakeDockerRunner()
    setattr(runner, f"fail_{failure}", True)
    with pytest.raises(DeploymentError, match=failure):
        host_deploy(deployment, runner)
    assert not command_has(runner, "container", "stop")
    assert not command_has(runner, "compose", "up")
    outcome = json.loads((deployment.state_dir / "last-outcome.json").read_text())
    assert outcome["existing_service_preserved"] is True


def test_unexpected_container_ownership_is_rejected(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    runner.existing_changes = {
        "Config": {
            "Image": "legacy",
            "Labels": {"com.docker.compose.project": "intruder", "com.docker.compose.service": "api"},
        }
    }
    with pytest.raises(DeploymentError, match="unexpected Compose project"):
        host_deploy(deployment, runner)
    assert not command_has(runner, "pull")


@pytest.mark.parametrize("message", ["permission denied", "Cannot connect to the Docker daemon"])
def test_container_inspection_daemon_or_permission_failure_fails_closed(deployment: DeploymentConfig, message: str):
    runner = FakeDockerRunner()
    runner.inspect_error = message
    with pytest.raises(DeploymentError, match="cannot establish"):
        host_deploy(deployment, runner)
    assert not command_has(runner, "pull")


def test_genuinely_missing_container_is_distinguished_from_inspection_failure(
    deployment: DeploymentConfig,
):
    runner = FakeDockerRunner()
    runner.container_kind = "absent"
    with pytest.raises(DeploymentError, match="storage check requires an existing"):
        host_deploy(deployment, runner)
    outcome = json.loads((deployment.state_dir / "last-outcome.json").read_text())
    assert outcome["phase"] == "resources"
    assert "cannot establish existing container state" not in outcome["error"]


def test_docker_storage_filesystem_is_checked_before_pull(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    runner.storage_free = 1
    with pytest.raises(DeploymentError, match="Docker storage filesystem"):
        host_deploy(deployment, runner)
    info_index = next(i for i, command in enumerate(runner.commands) if "info" in command)
    assert not command_has(runner, "pull")
    assert info_index >= 1


def test_rendered_compose_configuration_failure_preserves_service(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    runner.rendered_changes = {"build": {"context": "."}}
    with pytest.raises(DeploymentError, match="contains a build"):
        host_deploy(deployment, runner)
    assert not command_has(runner, "container", "stop")


def test_failed_candidate_does_not_replace_known_good_and_next_attempt_can_run(deployment: DeploymentConfig):
    runner = FakeDockerRunner()

    def fails(_port: int, _timeout: int) -> None:
        raise DeploymentError("synthetic readiness failure")

    with pytest.raises(DeploymentError, match="readiness failure"):
        deploy_release(deployment, runner=runner, readiness=fails)
    known_good = json.loads((deployment.state_dir / "known-good.json").read_text())
    assert known_good["image_id"] == LEGACY_IMAGE_ID
    assert not (deployment.state_dir / "reservation.json").exists()

    second = replace(deployment, deployment_id="local-test-2")
    outcome = host_deploy(second, runner)
    assert outcome["result"] == "host_verified_pending_external_checks"
    still_known_good = json.loads((deployment.state_dir / "known-good.json").read_text())
    assert still_known_good["image_id"] == LEGACY_IMAGE_ID


def test_reservation_blocks_concurrent_deployment_during_external_verification(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    host_deploy(deployment, runner)
    second = replace(deployment, deployment_id="local-test-2")
    with pytest.raises(DeploymentError, match="unresolved deployment reservation"):
        host_deploy(second, runner)


def test_external_failure_is_recorded_without_changing_known_good(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    host_deploy(deployment, runner)
    before = (deployment.state_dir / "known-good.json").read_text()
    outcome = record_external_failure(deployment, "gateway_enforcement")
    assert outcome["result"] == "failed"
    assert (deployment.state_dir / "known-good.json").read_text() == before
    assert not (deployment.state_dir / "reservation.json").exists()


def test_interrupted_replacement_leaves_reservation_for_explicit_recovery(deployment: DeploymentConfig):
    runner = FakeDockerRunner()

    def interrupted(_port: int, _timeout: int) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        deploy_release(deployment, runner=runner, readiness=interrupted)
    reservation = json.loads((deployment.state_dir / "reservation.json").read_text())
    assert reservation["status"] == "replacement_started"
    second = replace(deployment, deployment_id="local-test-2")
    with pytest.raises(DeploymentError, match="unresolved"):
        host_deploy(second, runner)
    outcome = record_external_failure(deployment, "workflow_interrupted")
    assert outcome["phase"] == "workflow_interrupted"
    assert not (deployment.state_dir / "reservation.json").exists()
    assert json.loads((deployment.state_dir / "known-good.json").read_text())["image_id"] == LEGACY_IMAGE_ID


def test_finalization_rejects_changed_running_container_identity(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    host_deploy(deployment, runner)
    runner.running_changes = {"Id": "different-container"}
    with pytest.raises(DeploymentError, match="changed after host verification"):
        finalize_release(deployment, runner=runner)
    assert (deployment.state_dir / "reservation.json").exists()
    assert json.loads((deployment.state_dir / "known-good.json").read_text())["image_id"] == LEGACY_IMAGE_ID


def test_deployment_lock_contention_fails_without_docker(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    with DeploymentLock(deployment.state_dir / "deployment.lock"):
        with pytest.raises(DeploymentError, match="already held"):
            host_deploy(deployment, runner)
    assert runner.commands == []


def test_credentials_are_redacted_and_absent_from_state_and_interpolation(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    host_deploy(deployment, runner)
    assert runner.docker_config_path is not None and not runner.docker_config_path.exists()
    assert "synthetic-read-token" not in runner.docker_config_contents
    state_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in deployment.state_dir.rglob("*")
        if path.is_file()
    )
    assert "synthetic-read-token" not in state_text
    assert "synthetic-not-real" not in state_text
    assert "DROPBOX_ACCESS_TOKEN" not in runner.interpolation_contents

    command_runner = CommandRunner()
    command_runner.add_secret("synthetic-read-token")
    environment = dict(os.environ, SYNTHETIC_TOKEN="synthetic-read-token")
    result = command_runner.run(
        [sys.executable, "-c", "import os; print(os.environ['SYNTHETIC_TOKEN'])"], env=environment
    )
    assert result.stdout.strip() == "[REDACTED]"


def test_production_compose_has_no_build_and_rejects_missing_image():
    text = (ROOT / "compose.production.yaml").read_text(encoding="utf-8")
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    assert "build:" not in code
    assert "${DOCSTORE_IMAGE:?" in text
    assert "pull_policy: never" in text
    assert '"127.0.0.1:${DOCSTORE_HOST_PORT:-8000}:8000"' in text
    assert "read_only: true" in text
    assert 'user: "10001:10001"' in text
    assert "mem_limit: 650m" in text
    assert "pids_limit: 128" in text
