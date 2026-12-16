"""Deterministic behavior tests for the digest-only host deployment."""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import replace
from pathlib import Path
from typing import Mapping, Sequence

import pytest

from scripts.deploy_release import (
    REPORT_COMPOSE_NAME,
    CommandResult,
    CommandRunner,
    DeploymentConfig,
    DeploymentError,
    DeploymentLock,
    deploy_release,
    finalize_release,
    record_external_failure,
    recover_release,
)
from tests.release_helpers import (
    IMAGE_ID,
    REPOSITORY,
    RUN_ID,
    SHA,
    manifest_data,
    origin_data,
    write_evidence,
)


ROOT = Path(__file__).parent.parent
LEGACY_IMAGE_ID = "sha256:" + "9" * 64
REFERENCE = REPOSITORY + "@sha256:" + "b" * 64
B_SHA = "e" * 40
B_IMAGE_ID = "sha256:" + "7" * 64
B_DIGEST = "sha256:" + "f" * 64
B_REFERENCE = REPOSITORY + "@" + B_DIGEST
APP_DATABASE_URL = "postgresql+psycopg://docstore_app:synthetic-app-password@db:5432/docstore"
AGENT_DATABASE_URL = "postgresql+psycopg://docstore_agent:synthetic-agent-password@db:5432/docstore"
REVISIONS = ["0001", "0002", "0003", "0004", "0005", "0006"]
RUNTIME_ENV = (
    "DROPBOX_ACCESS_TOKEN=synthetic-not-real\nCALENDAR_IMPL=fake\nTRACKER_IMPL=fake\n"
    f"DATABASE_URL={APP_DATABASE_URL}\n"
)
AGENT_ENV = f"DATABASE_URL={AGENT_DATABASE_URL}\nAGENT_MODEL_PROVIDER=fake\n"


class FakeDockerRunner:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.environments: list[Mapping[str, str] | None] = []
        self.container_kind = "legacy"
        self.fail_pull = False
        self.fail_compose = False
        self.fail_next_up = False
        self.interrupt_next_rollback_up = False
        self.rollback_image_missing = False
        self.registry_down = False
        self.absent_images: set[str] = set()
        self.image_inspect_error: str | None = None
        self.legacy_env = [
            "DROPBOX_ACCESS_TOKEN=synthetic-not-real",
            "CALENDAR_IMPL=fake",
            "TRACKER_IMPL=fake",
            f"DATABASE_URL={APP_DATABASE_URL}",
        ]
        # The agent container, absent until a release starts it.
        self.agent_reference: str | None = None
        # The optional Slack bot's container: absent unless a test starts one.
        self.slack_reference: str | None = None
        self.slack_rendered_changes: dict[str, object] = {}
        # Whether release images carry the Slack bot's label (Dockerfile).
        self.slack_capable = False
        # The address compose.slack.yaml gives the API's restriction (SLACK_BOT_PEER_ADDRESSES).
        self.slack_peer_address = "10.254.254.11"
        self.agent_changes: dict[str, object] = {}
        self.schema_state = "current"
        self.schema_revisions = list(REVISIONS)
        self.schema_unavailable = False
        self.backup_identity_mismatch = False
        self.rollback_error: str | None = None
        self.inspect_error: str | None = None
        self.image_changes: dict[str, object] = {}
        self.running_changes: dict[str, object] = {}
        self.existing_changes: dict[str, object] = {}
        self.rendered_changes: dict[str, object] = {}
        self.storage_free = 8 * 1024**3
        self.docker_config_path: Path | None = None
        self.docker_config_contents = ""
        self.interpolation_contents = ""
        self.compose_image = REFERENCE
        self.running_image_reference = REFERENCE

    def _legacy(self) -> dict[str, object]:
        value: dict[str, object] = {
            "Id": "legacy-container",
            "Image": LEGACY_IMAGE_ID,
            "Config": {
                "Image": "document-storage-api:legacy-local",
                "User": "10001:10001",
                "Env": list(self.legacy_env),
                "Labels": {
                    "com.docker.compose.project": "sandbox",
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
        value.update(self.existing_changes)
        return value

    def _candidate(self) -> dict[str, object]:
        restored_legacy = self.container_kind == "legacy_restored"
        image_id = LEGACY_IMAGE_ID if restored_legacy else IMAGE_ID
        revision = SHA
        if self.running_image_reference == B_REFERENCE:
            image_id = B_IMAGE_ID
            revision = B_SHA
        value: dict[str, object] = {
            "Id": f"container-{image_id[-8:]}",
            "Image": image_id,
            "Config": {
                "Image": self.running_image_reference,
                "User": "10001:10001",
                "Labels": {
                    "com.docker.compose.project": "document-storage-production",
                    "com.docker.compose.service": "api",
                    "com.docker.compose.oneoff": "False",
                },
            },
            "State": {"Running": self.container_kind != "candidate_stopped"},
            "NetworkSettings": {
                "Ports": {
                    "8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18000"}]
                }
            },
        }
        if not restored_legacy:
            value["Config"]["Labels"]["org.opencontainers.image.revision"] = revision  # type: ignore[index]
        value.update(self.running_changes)
        return value

    def _agent(self) -> dict[str, object]:
        reference = self.agent_reference
        image_id, revision = (B_IMAGE_ID, B_SHA) if reference == B_REFERENCE else (IMAGE_ID, SHA)
        value: dict[str, object] = {
            "Id": f"agent-{image_id[-8:]}",
            "Image": image_id,
            "Config": {
                "Image": reference,
                "User": "10001:10001",
                "Labels": {
                    "com.docker.compose.project": "document-storage-production",
                    "com.docker.compose.service": "agent",
                    "com.docker.compose.oneoff": "False",
                    "org.opencontainers.image.revision": revision,
                },
            },
            "State": {"Running": True},
            "NetworkSettings": {"Ports": {"8001/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18001"}]}},
        }
        value.update(self.agent_changes)
        return value

    def _image(self, reference: str) -> dict[str, object]:
        legacy = reference == LEGACY_IMAGE_ID or reference.startswith(
            "document-storage-rollback:"
        )
        if legacy:
            image_id = "sha256:" + "8" * 64 if self.backup_identity_mismatch else LEGACY_IMAGE_ID
            return {
                "Id": image_id,
                "Architecture": "amd64",
                "Os": "linux",
                "RepoDigests": [],
                "Config": {"User": "10001:10001", "Labels": {}, "ExposedPorts": {"8000/tcp": {}}},
            }
        image_id = B_IMAGE_ID if reference == B_REFERENCE else IMAGE_ID
        revision = B_SHA if reference == B_REFERENCE else SHA
        value: dict[str, object] = {
            "Id": image_id,
            "Architecture": "amd64",
            "Os": "linux",
            "RepoDigests": [reference],
            "Config": {
                "User": "appuser",
                "Labels": {"org.opencontainers.image.revision": revision,
                           **({"org.docstore.slack-bot": "1"} if self.slack_capable else {})},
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
            "environment": {"ENV": "production", "AUTH_MODE": "session"},
            "mem_limit": 536870912,
            "pids_limit": 128,
        }
        agent: dict[str, object] = {
            "image": REFERENCE,
            "pull_policy": "never",
            "container_name": "document-storage-agent",
            "user": "10001:10001",
            "ports": [{
                "mode": "ingress", "target": 8001, "published": "18001",
                "protocol": "tcp", "host_ip": "127.0.0.1",
            }],
            "environment": {"ENV": "production", "AUTH_MODE": "session"},
            "mem_limit": 201326592,
            "pids_limit": 128,
        }
        service.update(self.rendered_changes)
        return {"services": {"api": service, "agent": agent}}

    def _slack_rendered(self) -> dict[str, object]:
        slack: dict[str, object] = {
            "image": self.compose_image,
            "pull_policy": "never",
            "container_name": "document-storage-slack",
            "user": "10001:10001",
            "ports": [{
                "mode": "ingress", "target": 8002, "published": "18002",
                "protocol": "tcp", "host_ip": "127.0.0.1",
            }],
            "environment": {"ENV": "production", "AUTH_MODE": "session",
                            "DOCBOT_TOKEN_URL": "http://execution-api:8000", "DOCBOT_DEV_SIGN_IN": "0"},
            "networks": {"slack-api": {"ipv4_address": "10.254.254.11"}, "slack-egress": None},
            "read_only": True,
            "mem_limit": 134217728,
            "pids_limit": 64,
        }
        slack.update(self.slack_rendered_changes)
        return slack

    def _slack(self) -> dict[str, object]:
        reference = self.slack_reference
        image_id, revision = (B_IMAGE_ID, B_SHA) if reference == B_REFERENCE else (IMAGE_ID, SHA)
        return {
            "Id": f"slack-{image_id[-8:]}",
            "Image": image_id,
            "Config": {
                "Image": reference,
                "User": "10001:10001",
                "Labels": {
                    "com.docker.compose.project": "document-storage-production",
                    "com.docker.compose.service": "slack",
                    "com.docker.compose.oneoff": "False",
                    "org.opencontainers.image.revision": revision,
                },
            },
            "State": {"Running": True},
            "NetworkSettings": {"Ports": {"8002/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18002"}]}},
        }

    def run(
        self,
        args: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        input_text: str | None = None,
        timeout: int = 60,
        check: bool = True,
        redact: bool = True,
    ) -> CommandResult:
        del input_text, timeout, redact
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
            if self.registry_down:
                raise DeploymentError("synthetic registry unavailable")
            if self.rollback_image_missing and command[-1] == REFERENCE:
                raise DeploymentError("rollback image is missing")
            self.absent_images.discard(command[-1])
            return CommandResult(0, "pulled", "")
        if "image" in command and "tag" in command:
            return CommandResult(0, "", "")
        if "image" in command and "inspect" in command:
            target = command[-1]
            if self.image_inspect_error:
                if check:
                    raise DeploymentError(self.image_inspect_error)
                return CommandResult(1, "", self.image_inspect_error)
            if target in self.absent_images or (
                self.rollback_image_missing
                and (target == REFERENCE or target.startswith("document-storage-rollback:"))
            ):
                message = f"Error response from daemon: No such image: {target}"
                if check:
                    raise DeploymentError(message)
                return CommandResult(1, "", message)
            if self.rollback_error and target.startswith("document-storage-rollback:"):
                raise DeploymentError(self.rollback_error)
            return CommandResult(0, json.dumps([self._image(target)]), "")
        if "compose" in command and "config" in command:
            if self.fail_compose:
                raise DeploymentError("synthetic compose failure")
            env_file = Path(command[command.index("--env-file") + 1])
            self.interpolation_contents = env_file.read_text(encoding="utf-8")
            self.compose_image = next(
                line.split("=", 1)[1]
                for line in self.interpolation_contents.splitlines()
                if line.startswith("DOCSTORE_IMAGE=")
            )
            rendered = self._rendered()
            service = rendered["services"]["api"]  # type: ignore[index]
            service["image"] = self.compose_image  # type: ignore[index]
            rendered["services"]["agent"]["image"] = self.compose_image  # type: ignore[index]
            if any(part.endswith("compose.slack.yaml") for part in command):
                # What Compose renders with the overlay: the bot, and the API's restriction on its address.
                rendered["services"]["slack"] = self._slack_rendered()  # type: ignore[index]
                service["environment"] = {  # type: ignore[index]
                    **service["environment"], "SLACK_BOT_PEER_ADDRESSES": self.slack_peer_address,  # type: ignore[index]
                }
            service["volumes"][0]["source"] = next(  # type: ignore[index]
                line.split("=", 1)[1]
                for line in self.interpolation_contents.splitlines()
                if line.startswith("DOCSTORE_SECRETS_DIR=")
            )
            return CommandResult(0, json.dumps(rendered), "")
        if "compose" in command and "run" in command and "app.db.schema" in command:
            # As on the lab VM: the API holds its fixed agent-api address, so a one-off container given the service's
            # networks is refused. The report must come with the override that keeps it on the database network only.
            files = [command[i + 1] for i, part in enumerate(command[:-1]) if part == "--file"]
            override = next((Path(f) for f in files if f.endswith(REPORT_COMPOSE_NAME)), None)
            if override is None or not override.is_file():
                return CommandResult(1, "", "Error response from daemon: failed to set up container networking: "
                                            "Address already in use")
            text = override.read_text(encoding="utf-8")
            if files[-1] != str(override) or "networks: !override" not in text or "backend: {}" not in text \
                    or "agent-api" in text or "ipv4_address" in text:
                return CommandResult(1, "", "the report override does not keep the container off agent-api")
            if self.schema_unavailable:
                return CommandResult(
                    1, json.dumps({"head": self.schema_revisions[-1], "revisions": self.schema_revisions,
                                   "error": "OperationalError"}), "")
            return CommandResult(0, json.dumps({
                "head": self.schema_revisions[-1], "revisions": self.schema_revisions,
                "database": self.schema_revisions[-1], "state": self.schema_state,
            }), "")
        if "compose" in command and "up" in command:
            started = [name for name in command[command.index("up") + 1:] if not name.startswith("-")]
            if self.interrupt_next_rollback_up and (
                self.compose_image == REFERENCE
                or self.compose_image.startswith("document-storage-rollback:")
            ):
                self.interrupt_next_rollback_up = False
                raise KeyboardInterrupt
            if self.fail_next_up:
                self.fail_next_up = False
                raise DeploymentError("synthetic candidate startup failure")
            if "api" in started:
                self.container_kind = (
                    "legacy_restored"
                    if self.compose_image.startswith("document-storage-rollback:")
                    else "candidate"
                )
                self.running_image_reference = self.compose_image
            if "agent" in started:
                self.agent_reference = self.compose_image
            if "slack" in started:
                self.slack_reference = self.compose_image
            return CommandResult(0, "started", "")
        if "container" in command and "stop" in command:
            return CommandResult(0, "", "")
        if "container" in command and "rm" in command:
            if command[-1].startswith("agent-"):
                self.agent_reference = None
            elif command[-1].startswith("slack-"):
                self.slack_reference = None
            else:
                self.container_kind = "absent"
            return CommandResult(0, "", "")
        if "container" in command and "inspect" in command and command[-1] == "document-storage-slack":
            if self.slack_reference is None:
                return CommandResult(1, "", f"Error response from daemon: No such container: {command[-1]}")
            return CommandResult(0, json.dumps([self._slack()]), "")
        if "container" in command and "inspect" in command and command[-1] == "document-storage-agent":
            if self.agent_reference is None:
                return CommandResult(1, "", f"Error response from daemon: No such container: {command[-1]}")
            return CommandResult(0, json.dumps([self._agent()]), "")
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
    agent_env = tmp_path / "agent.env"
    agent_env.write_text(AGENT_ENV, encoding="utf-8")
    agent_env.chmod(0o600)
    runtime = tmp_path / "runtime.env"
    runtime.write_text(
        RUNTIME_ENV,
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
        agent_env_path=agent_env,
        agent_port=18001,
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
        docker_storage_path=state,
    )


def succeeds(_port: int, _timeout: int) -> None:
    return None


def command_has(runner: FakeDockerRunner, *parts: str) -> bool:
    return any(all(part in command for part in parts) for command in runner.commands)


def host_deploy(deployment: DeploymentConfig, runner: FakeDockerRunner) -> dict[str, object]:
    return deploy_release(deployment, runner=runner, readiness=succeeds)


def release_b(deployment: DeploymentConfig, tmp_path: Path) -> DeploymentConfig:
    folder = tmp_path / "release-b"
    folder.mkdir()
    manifest, origin = write_evidence(
        folder,
        manifest=manifest_data(
            git_commit_sha=B_SHA,
            image_tag=f"sha-{B_SHA}-run-{RUN_ID}-1",
            image_id=B_IMAGE_ID,
            registry_config_digest=B_IMAGE_ID,
            image_digest=B_DIGEST,
            image_reference=B_REFERENCE,
        ),
        origin=origin_data(
            head_sha=B_SHA,
            artifact_name=f"release-manifest-{B_SHA}-{RUN_ID}-2",
        ),
    )
    return replace(
        deployment,
        manifest_path=manifest,
        origin_path=origin,
        deployment_id="local-test-2",
    )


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
    outcome = host_deploy(deployment, runner)
    assert outcome["result"] == "host_verified_pending_external_checks"
    assert json.loads((deployment.state_dir / "observed.json").read_text())["present"] is False


def test_docker_storage_filesystem_is_checked_before_pull(
    deployment: DeploymentConfig, monkeypatch: pytest.MonkeyPatch
):
    runner = FakeDockerRunner()
    real_disk_usage = shutil.disk_usage
    calls = 0

    def disk_usage(path: str | os.PathLike[str]):
        nonlocal calls
        calls += 1
        if calls == 1:
            return real_disk_usage(path)
        return type("Usage", (), {"free": 1})()

    monkeypatch.setattr(
        "scripts.deploy_release.shutil.disk_usage",
        disk_usage,
    )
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
    calls = 0

    def fails(_port: int, _timeout: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise DeploymentError("synthetic readiness failure")

    failed = deploy_release(deployment, runner=runner, readiness=fails)
    assert failed["rollback_result"] == "rollback_host_verified_pending_external_checks"
    known_good = json.loads((deployment.state_dir / "known-good.json").read_text())
    assert known_good["image_id"] == LEGACY_IMAGE_ID
    assert (deployment.state_dir / "reservation.json").exists()
    finalized = finalize_release(deployment, runner=runner)
    assert finalized["rollback_result"] == "rollback_succeeded"
    assert json.loads((deployment.state_dir / "known-good.json").read_text())["image_id"] == LEGACY_IMAGE_ID


def test_candidate_startup_failure_automatically_restores_legacy_image(
    deployment: DeploymentConfig,
):
    runner = FakeDockerRunner()
    runner.fail_next_up = True
    outcome = host_deploy(deployment, runner)
    assert outcome["trigger"] == "replacement"
    assert outcome["rollback_result"] == "rollback_host_verified_pending_external_checks"
    assert runner.container_kind == "legacy_restored"
    assert command_has(runner, "compose", "up", "--no-build")
    assert not command_has(runner, "build")


def test_registry_known_good_is_restored_by_exact_digest(
    deployment: DeploymentConfig, tmp_path: Path
):
    runner = FakeDockerRunner()
    runner.container_kind = "absent"
    host_deploy(deployment, runner)
    finalize_release(deployment, runner=runner)
    candidate = release_b(deployment, tmp_path)
    readiness_calls = 0

    def fail_b_then_pass_a(_port: int, _timeout: int) -> None:
        nonlocal readiness_calls
        readiness_calls += 1
        if readiness_calls == 1:
            raise DeploymentError("synthetic release B readiness failure")

    outcome = deploy_release(candidate, runner=runner, readiness=fail_b_then_pass_a)
    assert outcome["rollback_result"] == "rollback_host_verified_pending_external_checks"
    assert runner.compose_image == REFERENCE
    # One pull established release A; the rollback used the local image.
    assert sum("pull" in c and c[-1] == REFERENCE for c in runner.commands) == 1
    assert outcome["rollback_image_source"] == "local"
    final = finalize_release(candidate, runner=runner)
    assert final["rollback_result"] == "rollback_succeeded"
    known_good = json.loads((deployment.state_dir / "known-good.json").read_text())
    assert known_good["image_reference"] == REFERENCE
    assert known_good["image_id"] == IMAGE_ID


def test_missing_rollback_image_requires_manual_recovery_and_preserves_known_good(
    deployment: DeploymentConfig,
):
    runner = FakeDockerRunner()
    calls = 0

    def fail_candidate(_port: int, _timeout: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            runner.rollback_image_missing = True
            raise DeploymentError("synthetic candidate readiness failure")

    with pytest.raises(DeploymentError, match="rollback image is missing"):
        deploy_release(deployment, runner=runner, readiness=fail_candidate)
    known_good = json.loads((deployment.state_dir / "known-good.json").read_text())
    assert known_good["image_id"] == LEGACY_IMAGE_ID
    reservation = json.loads((deployment.state_dir / "reservation.json").read_text())
    assert reservation["status"] == "manual_recovery_required"


def test_legacy_backup_tag_identity_mismatch_fails_closed(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    calls = 0

    def fail_candidate(_port: int, _timeout: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            runner.backup_identity_mismatch = True
            raise DeploymentError("synthetic readiness failure")

    with pytest.raises(DeploymentError, match="configuration ID"):
        deploy_release(deployment, runner=runner, readiness=fail_candidate)
    rollback = json.loads(
        (deployment.state_dir / "history/local-test-1/rollback.json").read_text()
    )
    assert rollback["status"] == "rollback_failed"
    assert json.loads((deployment.state_dir / "known-good.json").read_text())[
        "image_id"
    ] == LEGACY_IMAGE_ID


@pytest.mark.parametrize("candidate_state", ["absent", "candidate_stopped"])
def test_recovery_handles_missing_or_stopped_candidate(
    deployment: DeploymentConfig, candidate_state: str
):
    runner = FakeDockerRunner()
    host_deploy(deployment, runner)
    runner.container_kind = candidate_state
    outcome = record_external_failure(
        deployment, "public_https", runner=runner, readiness=succeeds
    )
    assert outcome["rollback_result"] == "rollback_host_verified_pending_external_checks"
    assert runner.container_kind == "legacy_restored"


def test_interrupted_rollback_is_recoverable_and_idempotent(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    calls = 0

    def interrupt_rollback(_port: int, _timeout: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            runner.interrupt_next_rollback_up = True
            raise DeploymentError("candidate failed")

    with pytest.raises(KeyboardInterrupt):
        deploy_release(deployment, runner=runner, readiness=interrupt_rollback)
    reservation = json.loads((deployment.state_dir / "reservation.json").read_text())
    assert reservation["status"] == "rollback_in_progress"
    recovered = recover_release(deployment, runner=runner, readiness=succeeds)
    assert recovered["rollback_result"] == "rollback_host_verified_pending_external_checks"
    finalized = finalize_release(deployment, runner=runner)
    assert finalized["rollback_result"] == "rollback_succeeded"
    repeated = recover_release(deployment, runner=runner, readiness=succeeds)
    assert repeated == {
        "deployment_id": "local-test-1",
        "result": "deployment_failed",
        "rollback_result": "rollback_succeeded",
        "idempotent": True,
    }


def test_concurrent_recovery_is_blocked_by_the_deployment_lock(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    calls = 0

    def interrupted(_port: int, _timeout: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        deploy_release(deployment, runner=runner, readiness=interrupted)
    with DeploymentLock(deployment.state_dir / "deployment.lock"):
        with pytest.raises(DeploymentError, match="already held"):
            recover_release(deployment, runner=runner, readiness=succeeds)


def test_unrecorded_running_candidate_cannot_be_reused_as_known_good(
    deployment: DeploymentConfig,
):
    runner = FakeDockerRunner()
    host_deploy(deployment, runner)
    finalize_release(deployment, runner=runner)
    runner.running_image_reference = B_REFERENCE
    second = replace(deployment, deployment_id="local-test-2")
    with pytest.raises(DeploymentError, match="does not match known-good"):
        host_deploy(second, runner)
    assert not command_has(runner, "container", "stop", f"container-{B_IMAGE_ID[-8:]}")


def test_partial_finalization_is_reconciled_without_promoting_wrong_identity(
    deployment: DeploymentConfig,
):
    runner = FakeDockerRunner()
    host_deploy(deployment, runner)
    runner.running_changes = {"Id": "different-container"}
    with pytest.raises(DeploymentError, match="changed after host verification"):
        finalize_release(deployment, runner=runner)
    reservation = json.loads((deployment.state_dir / "reservation.json").read_text())
    assert reservation["status"] == "finalization_in_progress"
    assert json.loads((deployment.state_dir / "known-good.json").read_text())[
        "image_id"
    ] == LEGACY_IMAGE_ID
    runner.running_changes = {}
    outcome = recover_release(deployment, runner=runner, readiness=succeeds)
    assert outcome["result"] == "succeeded"
    assert json.loads((deployment.state_dir / "known-good.json").read_text())[
        "image_id"
    ] == IMAGE_ID


def test_runtime_compatibility_change_blocks_rollback(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    host_deploy(deployment, runner)
    deployment.runtime_env_path.write_text(
        deployment.runtime_env_path.read_text(encoding="utf-8")
        + "NEW_RUNTIME_CONTRACT=changed\n",
        encoding="utf-8",
    )
    with pytest.raises(DeploymentError, match="incompatible with current runtime"):
        record_external_failure(
            deployment, "gateway_enforcement", runner=runner, readiness=succeeds
        )
    assert json.loads((deployment.state_dir / "known-good.json").read_text())[
        "image_id"
    ] == LEGACY_IMAGE_ID


def test_rollback_failure_redacts_runtime_credentials(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    calls = 0

    def fail_candidate(_port: int, _timeout: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            runner.rollback_error = "registry rejected synthetic-not-real"
            raise DeploymentError("candidate readiness failed")

    with pytest.raises(DeploymentError, match=r"\[REDACTED\]"):
        deploy_release(deployment, runner=runner, readiness=fail_candidate)
    state = "\n".join(
        path.read_text(encoding="utf-8")
        for path in deployment.state_dir.rglob("*.json")
    )
    assert "synthetic-not-real" not in state
    assert "[REDACTED]" in state


def test_transition_history_is_immutable_and_covers_rollback(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    calls = 0

    def fail_candidate(_port: int, _timeout: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise DeploymentError("candidate readiness failed")

    deploy_release(deployment, runner=runner, readiness=fail_candidate)
    finalize_release(deployment, runner=runner)
    transitions = [
        json.loads(path.read_text())
        for path in sorted(
            (deployment.state_dir / "history/local-test-1/transitions").glob("*.json")
        )
    ]
    states = [item["to"] for item in transitions]
    assert states == [
        "preparing",
        "replacement_started",
        "rollback_pending",
        "rollback_in_progress",
        "rollback_external_verification",
        "rollback_finalization_in_progress",
        "released",
    ]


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
    outcome = record_external_failure(
        deployment, "gateway_enforcement", runner=runner, readiness=succeeds
    )
    assert outcome["result"] == "deployment_failed"
    assert outcome["rollback_result"] == "rollback_host_verified_pending_external_checks"
    assert (deployment.state_dir / "known-good.json").read_text() == before
    assert (deployment.state_dir / "reservation.json").exists()


def test_restored_service_external_failure_requires_manual_recovery(
    deployment: DeploymentConfig,
):
    runner = FakeDockerRunner()
    calls = 0

    def fail_candidate(_port: int, _timeout: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise DeploymentError("candidate failed readiness")

    deploy_release(deployment, runner=runner, readiness=fail_candidate)
    before = (deployment.state_dir / "known-good.json").read_text()
    outcome = record_external_failure(
        deployment, "public_https", runner=runner, readiness=succeeds
    )
    assert outcome["rollback_result"] == "rollback_failed"
    assert (deployment.state_dir / "known-good.json").read_text() == before
    reservation = json.loads((deployment.state_dir / "reservation.json").read_text())
    assert reservation["status"] == "manual_recovery_required"


def test_interrupted_replacement_leaves_reservation_for_explicit_recovery(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    calls = 0

    def interrupted(_port: int, _timeout: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        deploy_release(deployment, runner=runner, readiness=interrupted)
    reservation = json.loads((deployment.state_dir / "reservation.json").read_text())
    assert reservation["status"] == "replacement_started"
    second = replace(deployment, deployment_id="local-test-2")
    with pytest.raises(DeploymentError, match="unresolved"):
        host_deploy(second, runner)
    outcome = recover_release(deployment, runner=runner, readiness=succeeds)
    assert outcome["rollback_result"] == "rollback_host_verified_pending_external_checks"
    assert (deployment.state_dir / "reservation.json").exists()
    assert json.loads((deployment.state_dir / "known-good.json").read_text())["image_id"] == LEGACY_IMAGE_ID


def test_finalization_rejects_changed_running_container_identity(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    host_deploy(deployment, runner)
    runner.running_changes = {"Id": "different-container"}
    with pytest.raises(DeploymentError, match="changed after host verification"):
        finalize_release(deployment, runner=runner)
    assert (deployment.state_dir / "reservation.json").exists()
    assert json.loads((deployment.state_dir / "known-good.json").read_text())["image_id"] == LEGACY_IMAGE_ID


def test_finalization_failure_triggers_automatic_rollback_when_recorded(
    deployment: DeploymentConfig,
):
    runner = FakeDockerRunner()
    host_deploy(deployment, runner)
    runner.running_changes = {"Id": "different-container"}
    with pytest.raises(DeploymentError, match="changed after host verification"):
        finalize_release(deployment, runner=runner)
    runner.running_changes = {}
    outcome = record_external_failure(
        deployment, "finalization", runner=runner, readiness=succeeds
    )
    assert outcome["rollback_result"] == "rollback_host_verified_pending_external_checks"
    assert runner.container_kind == "legacy_restored"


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
    assert "mem_limit: 512m" in text and "mem_limit: 192m" in text
    assert "pids_limit: 128" in text


def test_the_schema_report_never_asks_for_the_apis_fixed_address(deployment: DeploymentConfig):
    # Lab deploy of cd91645 (Dec 3): `compose run api` gave the one-off report container the API's fixed agent-api
    # address, which the running API held, and Docker refused it ("Address already in use"). Deploy, rebaseline and
    # rollback all ask for the report. The override, last on the command line, leaves it on the database network only.
    runner = FakeDockerRunner()
    assert host_deploy(deployment, runner)["result"] == "host_verified_pending_external_checks"
    reports = [command for command in runner.commands if "app.db.schema" in command]
    assert reports
    for command in reports:
        files = [command[i + 1] for i, part in enumerate(command[:-1]) if part == "--file"]
        assert files[-1] == str(deployment.state_dir / REPORT_COMPOSE_NAME)
    text = (deployment.state_dir / REPORT_COMPOSE_NAME).read_text(encoding="utf-8")
    assert text == "services:\n  api:\n    networks: !override\n      backend: {}\n"
    assert oct((deployment.state_dir / REPORT_COMPOSE_NAME).stat().st_mode & 0o777) in ("0o600", "0o666")  # 0o666: Windows
