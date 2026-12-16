"""Secret files the environment names belong to the container user, so the release tool may not be able to open them.

Production's first digest deployment (run 47035316589) stopped with "required compatibility file is unreadable": the Team 5
token is owner 10001, mode 0400, in a root-owned 0711 directory (docs/DEPLOYMENT.md), and the tool runs as the operator.
"""

from __future__ import annotations

import hashlib
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

import scripts.deploy_release as release
from scripts.deploy_release import DeploymentConfig, DeploymentError

TOKEN = b'{"synthetic": "not a real token"}'
DIGEST = hashlib.sha256(TOKEN).hexdigest()


@pytest.fixture
def config(tmp_path: Path) -> DeploymentConfig:
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "team5-token.json").write_bytes(TOKEN)
    runtime = tmp_path / ".env"
    runtime.write_text("CALENDAR_IMPL=team5\nTEAM5_TOKEN_FILE=/app/secrets/team5-token.json\n", encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir()
    (state / release.FINGERPRINT_KEY_NAME).write_text("ab" * 32 + "\n", encoding="ascii")
    return DeploymentConfig(
        manifest_path=tmp_path / "m.json", origin_path=tmp_path / "o.json", compose_path=tmp_path / "compose.yaml",
        runtime_env_path=runtime, secrets_dir=secrets, state_dir=state, authorized_repository="r",
        deployment_id="d", docker_sudo=True,
    )


def unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(path: Path) -> str:
        raise DeploymentError("required compatibility file is unreadable")
    monkeypatch.setattr(release, "sha256_file", refuse)


def runtime(config: DeploymentConfig) -> dict[str, str]:
    return {"CALENDAR_IMPL": "team5", "TEAM5_TOKEN_FILE": "/app/secrets/team5-token.json"}


def test_a_readable_secret_is_hashed_directly_without_sudo(config, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(release.subprocess, "run", lambda *a, **k: calls.append(a[0]))
    assert release.secret_file_sha256(config, config.secrets_dir / "team5-token.json") == DIGEST
    assert calls == []


def test_an_unreadable_secret_is_hashed_through_non_interactive_sudo(config, monkeypatch):
    unreadable(monkeypatch)
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, f"{DIGEST}  {command[-1]}\n", "")

    monkeypatch.setattr(release.subprocess, "run", fake_run)
    path = config.secrets_dir / "team5-token.json"
    assert release.secret_file_sha256(config, path) == DIGEST
    assert calls == [["sudo", "-n", "sha256sum", "--", str(path)]]
    # The fingerprint is the same whichever way the digest was obtained.
    with_sudo = release.runtime_fingerprint(config, runtime(config))
    monkeypatch.undo()
    assert release.runtime_fingerprint(config, runtime(config)) == with_sudo


@pytest.mark.parametrize("result", [
    subprocess.CompletedProcess([], 1, "", "sudo: a password is required"),
    subprocess.CompletedProcess([], 0, "not-a-digest  /x\n", ""),
    subprocess.CompletedProcess([], 0, "", ""),
])
def test_a_failed_or_malformed_sudo_answer_is_refused(config, monkeypatch, result):
    unreadable(monkeypatch)
    monkeypatch.setattr(release.subprocess, "run", lambda *a, **k: result)
    with pytest.raises(DeploymentError, match="required compatibility file is unreadable"):
        release.secret_file_sha256(config, config.secrets_dir / "team5-token.json")


def test_without_docker_sudo_an_unreadable_secret_is_still_refused(config, monkeypatch):
    unreadable(monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(release.subprocess, "run", lambda *a, **k: calls.append(a[0]))
    with pytest.raises(DeploymentError, match="required compatibility file is unreadable"):
        release.secret_file_sha256(replace(config, docker_sudo=False), config.secrets_dir / "team5-token.json")
    assert calls == []
