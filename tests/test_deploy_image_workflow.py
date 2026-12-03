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
    # Never the surrounding runner's files: on GitHub these are already set, and
    # the step under test would write to the real ones.
    environment["GITHUB_OUTPUT"] = values.get("GITHUB_OUTPUT", str(tmp_path / "github-output"))
    environment["RUNNER_TEMP"] = values.get("RUNNER_TEMP", str(tmp_path / "runner-temp"))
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


def test_automatic_rollback_is_externally_verified_but_candidate_stays_failed():
    step_map = named_steps()
    recorder = step_map["Record external or finalization failure on the host"]
    verify = step_map["Verify restored known-good service externally"]
    finalize = step_map["Finalize automatic rollback"]
    preserve_failure = step_map["Preserve candidate failure after successful recovery"]
    assert recorder["id"] == "record_failure"
    assert "GHCR_READ_TOKEN" in recorder["env"]
    assert '< "$auth_file"' in recorder["run"]
    assert "steps.record_failure.outputs.recovery_pending == 'true'" in verify["if"]
    assert "steps.recovery_external.outcome == 'success'" in finalize["if"]
    assert "run_digest_deployment.sh' finalize" in finalize["run"]
    assert "rollback_completed" in preserve_failure["if"]
    assert "steps.record_failure.outputs.candidate_failed == 'true'" in preserve_failure["if"]
    assert "exit 1" in preserve_failure["run"]
    deploy = step_map["Deploy exact digest without building"]
    assert "rollback_pending=true" in deploy["run"]
    regular_finalize = step_map["Finalize verified release state"]
    assert "rollback_completed=true" in regular_finalize["run"]


def fake_ssh(path: Path) -> None:
    path.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$*" >> ssh-calls\n'
        'printf "%s\\n" "$FAKE_HOST_OUTPUT"\n'
        'exit "$FAKE_HOST_EXIT"\n',
        encoding="utf-8",
        newline="\n",
    )
    path.chmod(0o755)


def run_host_step(
    name: str, tmp_path: Path, output: str, exit_code: str = "0", **values: str
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    fake_ssh(tmp_path / "ssh")
    environment = {
        "FAKE_HOST_OUTPUT": output,
        "FAKE_HOST_EXIT": exit_code,
        "OCI_HOST": "example.invalid",
        "OCI_USER": "synthetic",
        "SSH_DIR": str(tmp_path),
        "DEPLOYMENT_ID": "1-1",
        "IMAGE_REPOSITORY": "ghcr.io/example/document-storage",
        "GHCR_READ_USERNAME": "synthetic-user",
        "GHCR_READ_TOKEN": "synthetic-read-token",
        "GITHUB_OUTPUT": str(tmp_path / "github-output"),
        **values,
    }
    result = run_bash(named_steps()[name]["run"], tmp_path, **environment)
    output_path = tmp_path / "github-output"
    lines = output_path.read_text().splitlines() if output_path.exists() else []
    return result, dict(line.split("=", 1) for line in lines)


@pytest.mark.skipif(os.name == "nt", reason="runs the workflow shell with a POSIX fake ssh")
@pytest.mark.parametrize(
    ("host", "status", "pending", "failed"),
    [
        (
            "deployment 1-1: deployment_failed; "
            "rollback=rollback_host_verified_pending_external_checks",
            "host_recovered_pending_external_verification",
            "true",
            "true",
        ),
        (
            "deployment 1-1: deployment_failed; rollback=rollback_failed",
            "manual_recovery_required",
            "false",
            "true",
        ),
        (
            "deployment 1-1: deployment_failed; rollback=rollback_succeeded",
            "externally_verified",
            "false",
            "true",
        ),
        (
            "deployment 1-1: deployment_failed; rollback=not_required",
            "not_required",
            "false",
            "true",
        ),
        ("deployment 1-1: succeeded", "candidate_already_promoted", "false", "false"),
    ],
)
def test_recovery_verification_runs_only_when_host_awaits_it(
    tmp_path: Path, host: str, status: str, pending: str, failed: str
):
    result, outputs = run_host_step(
        "Record external or finalization failure on the host",
        tmp_path,
        host,
        EXTERNAL_FAILURE_KIND="public_https",
        JOB_STATUS="failure",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert outputs == {
        "recovery_status": status,
        "recovery_pending": pending,
        "candidate_failed": failed,
    }


@pytest.mark.skipif(os.name == "nt", reason="runs the workflow shell with a POSIX fake ssh")
@pytest.mark.parametrize(("host", "code"), [("", "1"), ("unexpected", "0")])
def test_unconfirmed_host_recovery_never_starts_verification(
    tmp_path: Path, host: str, code: str
):
    result, outputs = run_host_step(
        "Record external or finalization failure on the host",
        tmp_path,
        host,
        code,
        EXTERNAL_FAILURE_KIND="",
        JOB_STATUS="failure",
    )
    assert result.returncode != 0
    assert outputs["recovery_status"] == "unconfirmed"
    assert outputs["recovery_pending"] == "false"


@pytest.mark.skipif(os.name == "nt", reason="runs the workflow shell with a POSIX fake ssh")
@pytest.mark.parametrize(
    ("kind", "job", "expected"),
    [
        ("gateway_enforcement", "failure", "gateway_enforcement"),
        ("", "failure", "finalization"),
        ("", "cancelled", "cancelled"),
    ],
)
def test_failed_recovery_verification_is_recorded_on_the_host(
    tmp_path: Path, kind: str, job: str, expected: str
):
    result, outputs = run_host_step(
        "Record failed recovery verification on the host",
        tmp_path,
        "deployment 1-1: deployment_failed; rollback=rollback_failed",
        RECOVERY_FAILURE_KIND=kind,
        JOB_STATUS=job,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert outputs == {"recovery_status": "manual_recovery_required"}
    calls = (tmp_path / "ssh-calls").read_text()
    assert "run_digest_deployment.sh' fail" in calls
    assert f"'1-1' '{expected}'" in calls


@pytest.mark.skipif(os.name == "nt", reason="runs the workflow shell with a POSIX fake ssh")
def test_rollback_finalization_requires_host_confirmation(tmp_path: Path):
    result, outputs = run_host_step("Finalize automatic rollback", tmp_path, "unexpected")
    assert result.returncode != 0
    assert "recovery_status" not in outputs


def test_recovery_failure_recorder_and_status_reporting_are_wired():
    step_map = named_steps()
    recorder = step_map["Record failed recovery verification on the host"]
    assert "steps.record_failure.outputs.recovery_pending == 'true'" in recorder["if"]
    assert "steps.recovery_finalize.outcome != 'success'" in recorder["if"]
    for kind in ("public_https", "gateway_enforcement", "public_port_exposure"):
        assert kind in step_map["Verify restored known-good service externally"]["run"]
    summary = step_map["Write workflow summary"]
    assert "record_recovery_failure" in summary["env"]["RECOVERY_STATUS"]
    assert "Recovery status" in summary["run"]


def test_wrapper_exposes_explicit_recovery_without_building():
    wrapper = (ROOT / "scripts" / "run_digest_deployment.sh").read_text()
    assert "deploy|finalize|fail|recover" in wrapper
    assert "--registry-auth-stdin" in wrapper
    assert "docker build" not in wrapper
    assert "compose build" not in wrapper


def test_operational_milestone1_workflow_is_still_tag_based_and_separate():
    old = (ROOT / ".github" / "workflows" / "deploy-oci.yml").read_text()
    assert '      - "deploy-oci-*"' in old
    assert "docker compose build api" in old
    assert "deploy-image-oci.yml" not in old
