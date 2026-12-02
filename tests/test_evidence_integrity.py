"""Release evidence must say what actually happened: who ran the external checks, and whether a smoke test ran."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from scripts import rehearsal_manifest
from scripts.deploy_release import (
    UNSTATED_EXTERNAL_CHECKS,
    DeploymentConfig,
    DeploymentError,
    build_parser,
    config_from_args,
    deploy_release,
    finalize_release,
    rollback_path,
)
from scripts.release_manifest import ManifestError, validate_release
from tests.release_helpers import IMAGE_ID, SHA, write_evidence
from tests.test_digest_deployment import FakeDockerRunner, deployment, succeeds  # noqa: F401
from tests.test_rehearsal_release import LOCAL, generated, host_image, smoke_receipt

ROOT = Path(__file__).resolve().parents[1]


def read(path: Path) -> dict[str, Any]:
    return dict(json.loads(path.read_text(encoding="utf-8")))


def promote(config: DeploymentConfig) -> dict[str, Any]:
    runner = FakeDockerRunner()
    deploy_release(config, runner=runner, readiness=succeeds)
    finalize_release(config, runner=runner)
    return read(config.state_dir / "last-outcome.json")


# --- external checks: recorded as stated by the caller, never assumed to be the protected workflow ---------------------

def test_a_finalization_that_states_no_source_does_not_claim_the_protected_workflow(deployment: DeploymentConfig):  # noqa: F811
    outcome = promote(deployment)
    assert outcome["external_checks"] == UNSTATED_EXTERNAL_CHECKS
    assert "protected_workflow" not in json.dumps(outcome)


@pytest.mark.parametrize(("source", "recorded"), [
    ("operator_manual", "passed_by_operator_manual_checks"),
    ("protected_workflow", "passed_by_protected_workflow"),
])
def test_the_stated_source_is_what_the_promotion_records(deployment: DeploymentConfig, source: str, recorded: str):  # noqa: F811
    assert promote(dataclasses.replace(deployment, external_checks_source=source))["external_checks"] == recorded


def test_a_rollback_finalized_by_an_operator_is_recorded_as_manual_checks(deployment: DeploymentConfig):  # noqa: F811
    config = dataclasses.replace(deployment, external_checks_source="operator_manual")
    runner = FakeDockerRunner()
    calls = 0

    def fails(_port: int, _timeout: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise DeploymentError("synthetic readiness failure")

    deploy_release(config, runner=runner, readiness=fails)
    assert finalize_release(config, runner=runner)["rollback_result"] == "rollback_succeeded"
    rollback = read(rollback_path(config))
    assert rollback["external_checks"] == "passed_by_operator_manual_checks"
    assert rollback["external_recovery_verification"] == "passed"


def arguments(*extra: str) -> list[str]:
    return ["finalize", "--manifest", "m", "--trusted-origin", "o", "--compose-file", "c", "--runtime-env", "e",
            "--agent-env", "a", "--secrets-dir", "s", "--state-dir", "d", "--authorized-image-repository", LOCAL,
            "--deployment-id", "x", *extra]


def test_a_rehearsal_can_never_claim_the_protected_workflow():
    parsed = build_parser().parse_args(arguments("--rehearsal", "--external-checks-source", "protected_workflow"))
    with pytest.raises(DeploymentError, match="no protected workflow"):
        config_from_args(parsed)
    ok = build_parser().parse_args(arguments("--rehearsal", "--external-checks-source", "operator_manual"))
    assert config_from_args(ok).external_checks_source == "operator_manual"
    assert config_from_args(build_parser().parse_args(arguments())).external_checks_source is None


def test_only_the_workflows_wrapper_states_the_protected_workflow():
    wrapper = (ROOT / "scripts" / "run_digest_deployment.sh").read_text(encoding="utf-8")
    assert wrapper.count("--external-checks-source protected_workflow") == 1
    finalize_branch = wrapper.split('elif [ "$mode" = finalize ]; then', 1)[1].split("else", 1)[0]
    assert "--external-checks-source protected_workflow" in finalize_branch
    for path in (ROOT / "scripts" / "recovery").glob("*.sh"):
        assert "protected_workflow" not in path.read_text(encoding="utf-8"), path.name


# --- smoke test result: read from a receipt of a test that ran, never assumed ------------------------------------------

def test_a_passed_smoke_receipt_is_recorded_and_the_evidence_validates(tmp_path: Path):
    manifest, origin = generated()
    assert manifest["smoke_test_result"] == "passed"
    manifest_path, origin_path = write_evidence(tmp_path, manifest=manifest, origin=origin)
    validate_release(manifest_path, origin_path, image_repository=LOCAL, rehearsal=True)


@pytest.mark.parametrize(("receipt", "message"), [
    (None, "no smoke test receipt"),
    ("not a receipt", "no smoke test receipt"),
    (smoke_receipt(result="failed", failed_step="api health"), "did not pass"),
    (smoke_receipt(result="not_run"), "did not pass"),
    (smoke_receipt(result="PASSED"), "did not pass"),
    ({k: v for k, v in smoke_receipt().items() if k != "result"}, "did not pass"),
    (smoke_receipt(image_id="sha256:" + "e" * 64), "another image"),
    (smoke_receipt(git_commit_sha="f" * 40), "another commit"),
    (smoke_receipt(executed_at=""), "no execution time"),
])
def test_without_an_executed_and_passed_smoke_test_no_evidence_is_produced(receipt: object, message: str):
    with pytest.raises(ManifestError, match=message):
        generated(smoke_report=receipt)


def test_the_tool_never_defaults_the_smoke_result():
    with pytest.raises(ManifestError, match="no smoke test receipt"):
        rehearsal_manifest.evidence(
            reference=generated()[0]["image_reference"], image=host_image(), config_digest=IMAGE_ID,
            archive_sha256="d" * 64, tested_image_id=IMAGE_ID, commit=SHA, branch="b", build_number="1")
    source = (ROOT / "scripts" / "rehearsal_manifest.py").read_text(encoding="utf-8")
    assert '"smoke_test_result": "passed"' not in source


def run_tool(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, receipt: dict[str, Any] | None) -> tuple[int, Path]:
    reference = generated()[0]["image_reference"]
    monkeypatch.setattr(rehearsal_manifest, "local_image", lambda *_a: host_image())
    monkeypatch.setattr(rehearsal_manifest, "registry_config_digest", lambda *_a: IMAGE_ID)
    archive = tmp_path / "image.tar"
    archive.write_bytes(b"archive")
    command = ["--reference", reference, "--tested-image-id", IMAGE_ID, "--archive", str(archive), "--commit", SHA,
               "--branch", "b", "--out", str(tmp_path / "bundle")]
    if receipt is not None:
        (tmp_path / "smoke.json").write_text(json.dumps(receipt), encoding="utf-8")
        command += ["--smoke-report", str(tmp_path / "smoke.json")]
    try:
        code = rehearsal_manifest.main(command)
    except SystemExit as exit_:  # argparse refuses a missing receipt before anything runs
        code = int(exit_.code or 0)
    return code, tmp_path / "bundle"


def test_the_command_line_refuses_without_a_receipt_or_with_a_failed_one_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    for index, receipt in enumerate((None, smoke_receipt(result="failed"), smoke_receipt(result="not_run"))):
        folder = tmp_path / str(index)
        folder.mkdir()
        code, bundle = run_tool(monkeypatch, folder, receipt)
        assert code != 0 and not bundle.exists()
    assert "did not pass" in capsys.readouterr().err


def test_the_command_line_writes_evidence_for_a_passed_receipt(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    code, bundle = run_tool(monkeypatch, tmp_path, smoke_receipt())
    assert code == 0
    assert read(bundle / "release-manifest.json")["smoke_test_result"] == "passed"
