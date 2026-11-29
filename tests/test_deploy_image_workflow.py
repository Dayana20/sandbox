"""Policy and behavioral tests for the inert Stage 1B deployment workflow."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]


ROOT = Path(__file__).parent.parent
PATH = ROOT / ".github" / "workflows" / "deploy-image-oci.yml"
TEXT = PATH.read_text(encoding="utf-8")
WORKFLOW = yaml.safe_load(TEXT)


def trigger() -> dict:
    return WORKFLOW.get("on", WORKFLOW.get(True))


def steps() -> list[dict]:
    return WORKFLOW["jobs"]["deploy"]["steps"]


def named_steps() -> dict[str, dict]:
    return {step["name"]: step for step in steps()}


def run_bash(script: str, tmp_path: Path, **values: str) -> subprocess.CompletedProcess[str]:
    if not shutil.which("bash"):
        pytest.skip("bash is required for workflow behavioral tests")
    environment = os.environ.copy()
    environment.update(values)
    environment["PATH"] = f"{tmp_path}{os.pathsep}{environment['PATH']}"
    environment.setdefault("GITHUB_OUTPUT", str(tmp_path / "github-output"))
    environment.setdefault("RUNNER_TEMP", str(tmp_path / "runner-temp"))
    Path(environment["RUNNER_TEMP"]).mkdir(exist_ok=True)
    result = subprocess.run(
        ["bash", "-c", script],
        cwd=tmp_path,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    normalized = (result.stdout + result.stderr).replace("\x00", "")
    if "E_ACCESSDENIED" in normalized:
        pytest.skip("the installed WSL bash cannot start for this Windows user")
    return result


def fake_gh(path: Path) -> None:
    path.write_text(
        """#!/usr/bin/env bash
set -eu
touch gh-called
if [[ "$*" == *"git/ref/heads"* ]]; then
  printf '%s\n' "$FAKE_BRANCH_SHA"
else
  printf '%s\n' "$FAKE_RUN_JSON"
fi
""",
        encoding="utf-8",
    )
    path.chmod(0o755)


def test_workflow_is_manual_protected_and_serialized_with_milestone1():
    assert set(trigger()) == {"workflow_dispatch"}
    assert set(trigger()["workflow_dispatch"]["inputs"]) == {
        "release_sha",
        "publication_run_id",
    }
    job = WORKFLOW["jobs"]["deploy"]
    assert job["environment"] == "oci-m2-digest-deployment"
    assert job["if"] == "github.ref == 'refs/heads/hw3-milestone2'"
    assert WORKFLOW["concurrency"]["group"] == "document-storage-oci-production"
    assert WORKFLOW["concurrency"]["cancel-in-progress"] is False
    assert "push:" not in TEXT
    assert "pull_request:" not in TEXT
    assert "deploy-oci-" not in TEXT


def test_workflow_has_read_only_github_permissions_and_no_image_build():
    expected = {"contents": "read", "actions": "read"}
    assert WORKFLOW["permissions"] == expected
    assert WORKFLOW["jobs"]["deploy"]["permissions"] == expected
    assert "packages: write" not in TEXT
    assert "docker build" not in TEXT
    assert "docker compose build" not in TEXT
    deploy = named_steps()["Deploy exact digest without building"]["run"]
    wrapper = (ROOT / "scripts" / "run_digest_deployment.sh").read_text()
    assert "--registry-auth-stdin" in wrapper
    assert "--docker-sudo" in wrapper
    assert "run_digest_deployment.sh' deploy" in deploy
    assert "--no-build" not in deploy  # enforced inside the reviewed host script


def test_dispatch_input_is_data_and_checked_before_checkout():
    authorize = named_steps()[
        "Authorize dispatch and publishing run after environment approval"
    ]
    assert authorize["env"]["REQUESTED_SHA"] == "${{ inputs.release_sha }}"
    assert authorize["env"]["PUBLISH_RUN_ID"] == "${{ inputs.publication_run_id }}"
    assert "${{ inputs.release_sha }}" not in authorize["run"]
    assert "${{ inputs.publication_run_id }}" not in authorize["run"]
    names = [step["name"] for step in steps()]
    assert names.index(authorize["name"]) < names.index(
        "Checkout the authorized deployment tooling without persisted credentials"
    )
    checkout = next(step for step in steps() if "checkout" in step.get("uses", ""))
    assert checkout["with"]["persist-credentials"] is False


@pytest.mark.parametrize(
    ("sha", "run_id"),
    [
        ("not-a-sha", "123"),
        ("a" * 39, "123"),
        ("A" * 40, "123"),
        ("a" * 40 + "; touch injected", "123"),
        ("a" * 40, "0"),
        ("a" * 40, "1; touch injected"),
    ],
)
def test_malformed_or_malicious_release_selection_is_rejected_before_api_use(
    tmp_path: Path, sha: str, run_id: str
):
    fake_gh(tmp_path / "gh")
    result = run_bash(
        named_steps()["Authorize dispatch and publishing run after environment approval"]["run"],
        tmp_path,
        REQUESTED_SHA=sha,
        PUBLISH_RUN_ID=run_id,
        DISPATCH_SHA="a" * 40,
        FAKE_BRANCH_SHA="a" * 40,
        FAKE_RUN_JSON="{}",
        GITHUB_REPOSITORY="example/document-storage",
        AUTHORIZED_BRANCH="hw3-milestone2",
        PUBLISH_WORKFLOW=".github/workflows/publish-image.yml",
    )
    assert result.returncode != 0
    assert not (tmp_path / "gh-called").exists()
    assert not (tmp_path / "injected").exists()


def test_dispatch_sha_mismatch_is_rejected_before_api_use(tmp_path: Path):
    fake_gh(tmp_path / "gh")
    result = run_bash(
        named_steps()["Authorize dispatch and publishing run after environment approval"]["run"],
        tmp_path,
        REQUESTED_SHA="a" * 40,
        PUBLISH_RUN_ID="123",
        DISPATCH_SHA="b" * 40,
        FAKE_BRANCH_SHA="a" * 40,
        FAKE_RUN_JSON="{}",
        GITHUB_REPOSITORY="example/document-storage",
        AUTHORIZED_BRANCH="hw3-milestone2",
        PUBLISH_WORKFLOW=".github/workflows/publish-image.yml",
    )
    assert result.returncode != 0
    assert "dispatch commit" in result.stdout + result.stderr
    assert not (tmp_path / "gh-called").exists()


def test_authorized_successful_publishing_run_generates_bound_origin(tmp_path: Path):
    fake_gh(tmp_path / "gh")
    sha = "a" * 40
    run_id = "123"
    run = {
        "id": 123,
        "path": ".github/workflows/publish-image.yml",
        "event": "workflow_dispatch",
        "conclusion": "success",
        "head_branch": "hw3-milestone2",
        "head_sha": sha,
        "run_attempt": 2,
        "repository": {"full_name": "Example/Document-Storage"},
    }
    result = run_bash(
        named_steps()["Authorize dispatch and publishing run after environment approval"]["run"],
        tmp_path,
        REQUESTED_SHA=sha,
        PUBLISH_RUN_ID=run_id,
        DISPATCH_SHA=sha,
        FAKE_BRANCH_SHA=sha,
        FAKE_RUN_JSON=json.dumps(run),
        GITHUB_REPOSITORY="Example/Document-Storage",
        AUTHORIZED_BRANCH="hw3-milestone2",
        PUBLISH_WORKFLOW=".github/workflows/publish-image.yml",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    origin = json.loads((tmp_path / "runner-temp" / "trusted-origin.json").read_text())
    assert origin["github_repository"] == "example/document-storage"
    assert origin["head_sha"] == sha
    assert origin["github_actions_run_id"] == run_id
    assert origin["github_actions_run_attempt"] == 2


def test_wrong_branch_or_failed_publishing_run_is_rejected(tmp_path: Path):
    fake_gh(tmp_path / "gh")
    sha = "a" * 40
    run = {
        "id": 123,
        "path": ".github/workflows/publish-image.yml",
        "event": "workflow_dispatch",
        "conclusion": "failure",
        "head_branch": "main",
        "head_sha": sha,
        "run_attempt": 1,
        "repository": {"full_name": "example/document-storage"},
    }
    result = run_bash(
        named_steps()["Authorize dispatch and publishing run after environment approval"]["run"],
        tmp_path,
        REQUESTED_SHA=sha,
        PUBLISH_RUN_ID="123",
        DISPATCH_SHA=sha,
        FAKE_BRANCH_SHA=sha,
        FAKE_RUN_JSON=json.dumps(run),
        GITHUB_REPOSITORY="example/document-storage",
        AUTHORIZED_BRANCH="hw3-milestone2",
        PUBLISH_WORKFLOW=".github/workflows/publish-image.yml",
    )
    assert result.returncode != 0
    assert "unauthorized" in result.stdout + result.stderr


def test_strict_ssh_credential_and_finalization_controls_are_present():
    for required in (
        "StrictHostKeyChecking=yes",
        "UserKnownHostsFile=",
        "BatchMode=yes",
        "ConnectTimeout=15",
        "GHCR_READ_TOKEN",
    ):
        assert required in TEXT
    assert "--registry-auth-stdin" in (
        ROOT / "scripts" / "run_digest_deployment.sh"
    ).read_text()
    deploy = named_steps()["Deploy exact digest without building"]["run"]
    assert "GHCR_READ_TOKEN" not in deploy.split("python - <<'PY'", 1)[0].split("ssh", 1)[-1]
    names = [step["name"] for step in steps()]
    assert names.index("Verify public HTTPS and gateway enforcement") < names.index(
        "Finalize verified release state"
    )
    assert "external_checks" in (ROOT / "scripts" / "deploy_release.py").read_text()


def test_external_failures_have_a_bound_host_side_recorder():
    step_map = named_steps()
    deploy = step_map["Deploy exact digest without building"]
    external = step_map["Verify public HTTPS and gateway enforcement"]
    finalize = step_map["Finalize verified release state"]
    recorder = step_map["Record external or finalization failure on the host"]
    assert deploy["id"] == "deploy"
    assert external["id"] == "external"
    assert finalize["id"] == "finalize"
    assert "always()" in recorder["if"]
    assert "steps.deploy.outcome == 'success'" in recorder["if"]
    assert "steps.finalize.outcome != 'success'" in recorder["if"]
    assert "run_digest_deployment.sh' fail" in recorder["run"]
    for kind in ("public_https", "gateway_enforcement", "public_port_exposure"):
        assert kind in external["run"]
    wrapper = (ROOT / "scripts" / "run_digest_deployment.sh").read_text()
    assert "deploy|finalize|fail" in wrapper
    assert '--failure-kind "$failure_kind"' in wrapper


def test_operational_milestone1_workflow_is_still_tag_based_and_separate():
    old = (ROOT / ".github" / "workflows" / "deploy-oci.yml").read_text()
    assert '      - "deploy-oci-*"' in old
    assert "docker compose build api" in old
    assert "deploy-image-oci.yml" not in old
