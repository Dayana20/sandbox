"""Rollback readiness, interrupted-transition and registry-outage tests."""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

import scripts.deploy_release as release
from scripts.deploy_release import (
    CommandRunner,
    DeploymentConfig,
    DeploymentError,
    deploy_release,
    finalize_release,
    record_external_failure,
    recover_release,
)
from tests import test_digest_deployment as base
from tests.test_digest_deployment import (
    B_REFERENCE,
    LEGACY_IMAGE_ID,
    REFERENCE,
    FakeDockerRunner,
    command_has,
    host_deploy,
    release_b,
    succeeds,
)

deployment = base.deployment


class Interrupted(BaseException):
    """Stands in for process death: no handler in the deployment code catches it."""


@contextmanager
def interrupt(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    when: str,
    match: Callable[[dict[str, Any]], bool] = lambda _value: True,
) -> Iterator[None]:
    """Die once, immediately before or after one matching durable write."""
    fired = False
    with monkeypatch.context() as patch:
        if name == "clear_reservation":
            real_clear = release.clear_reservation

            def clear(config: DeploymentConfig) -> None:
                nonlocal fired
                if fired:
                    return real_clear(config)
                fired = True
                if when == "after":
                    real_clear(config)
                raise Interrupted

            patch.setattr(release, "clear_reservation", clear)
        else:
            real_write = release.write_json_atomic

            def write(path: Path, value: Any) -> None:
                nonlocal fired
                if fired or path.name != name or not match(value):
                    return real_write(path, value)
                fired = True
                if when == "after":
                    real_write(path, value)
                raise Interrupted

            patch.setattr(release, "write_json_atomic", write)
        # Fails the test if the chosen interruption point is never reached.
        with pytest.raises(Interrupted):
            yield


def status_is(*values: str) -> Callable[[dict[str, Any]], bool]:
    return lambda record: record.get("status") in values


def read(config: DeploymentConfig, name: str) -> dict[str, Any]:
    return json.loads((config.state_dir / name).read_text())


def history(config: DeploymentConfig, name: str) -> dict[str, Any]:
    return read(config, f"history/{config.deployment_id}/{name}")


def changes(runner: FakeDockerRunner, since: int) -> list[list[str]]:
    """Commands that would build, fetch or replace something."""
    verbs = {"up", "pull", "build", "stop", "rm", "tag"}
    return [command for command in runner.commands[since:] if verbs & set(command)]


def established_a_then_b(
    deployment: DeploymentConfig, tmp_path: Path
) -> tuple[FakeDockerRunner, DeploymentConfig]:
    runner = FakeDockerRunner()
    runner.container_kind = "absent"
    host_deploy(deployment, runner)
    finalize_release(deployment, runner=runner)
    return runner, release_b(deployment, tmp_path)


def assert_rejected_before_replacement(
    config: DeploymentConfig, runner: FakeDockerRunner, since: int, message: str
) -> None:
    with pytest.raises(DeploymentError, match=message):
        host_deploy(config, runner)
    assert not [c for c in runner.commands[since:] if {"up", "stop", "rm"} & set(c)]
    assert not (config.state_dir / "reservation.json").exists()
    assert read(config, "last-outcome.json")["existing_service_preserved"] is True


def set_runtime(config: DeploymentConfig, old: str, new: str) -> None:
    text = config.runtime_env_path.read_text(encoding="utf-8")
    assert old in text
    config.runtime_env_path.write_text(text.replace(old, new), encoding="utf-8")


# --- 1. rollback readiness before replacement --------------------------------


def test_changed_value_under_unchanged_names_is_rejected(
    deployment: DeploymentConfig, tmp_path: Path
):
    runner, b = established_a_then_b(deployment, tmp_path)
    set_runtime(b, "synthetic-not-real", "synthetic-rotated")
    assert_rejected_before_replacement(
        b, runner, len(runner.commands), "runtime_configuration_fingerprint"
    )
    assert read(b, "known-good.json")["image_reference"] == REFERENCE
    state = "".join(p.read_text() for p in b.state_dir.rglob("*.json"))
    assert "synthetic-rotated" not in state


def test_comment_only_runtime_edit_stays_compatible(
    deployment: DeploymentConfig, tmp_path: Path
):
    runner, b = established_a_then_b(deployment, tmp_path)
    set_runtime(b, "CALENDAR_IMPL", "# rotated quarterly\n\nCALENDAR_IMPL")
    assert host_deploy(b, runner)["result"] == "host_verified_pending_external_checks"


def test_changed_secret_file_content_is_rejected(
    deployment: DeploymentConfig, tmp_path: Path
):
    token = deployment.secrets_dir / "calendar.json"
    token.write_text("first", encoding="utf-8")
    token.chmod(0o600)
    set_runtime(
        deployment,
        "CALENDAR_IMPL=fake\n",
        "CALENDAR_IMPL=team5\nTEAM5_TOKEN_FILE=/app/secrets/calendar.json\n",
    )
    runner, b = established_a_then_b(deployment, tmp_path)
    token.write_text("second", encoding="utf-8")
    assert_rejected_before_replacement(
        b, runner, len(runner.commands), "runtime_configuration_fingerprint"
    )


@pytest.mark.parametrize(
    "environment",
    [
        ["DROPBOX_ACCESS_TOKEN=older", "CALENDAR_IMPL=fake", "TRACKER_IMPL=fake"],
        ["DROPBOX_ACCESS_TOKEN=synthetic-not-real", "CALENDAR_IMPL=fake"],
        [
            "DROPBOX_ACCESS_TOKEN=synthetic-not-real",
            "CALENDAR_IMPL=fake",
            "TRACKER_IMPL=fake",
            "SET_BY_HAND=1",
        ],
    ],
)
def test_legacy_container_environment_must_match_rollback_configuration(
    deployment: DeploymentConfig, environment: list[str]
):
    runner = FakeDockerRunner()
    runner.legacy_env = environment
    assert_rejected_before_replacement(deployment, runner, 0, "legacy container environment")
    assert not (deployment.state_dir / "known-good.json").exists()
    assert not command_has(runner, "image", "tag")


@pytest.mark.parametrize("field", ["database_schema_version", "migration_version"])
def test_database_schema_releases_are_out_of_scope(
    deployment: DeploymentConfig, tmp_path: Path, field: str
):
    runner, b = established_a_then_b(deployment, tmp_path)
    known_good = read(b, "known-good.json")
    known_good["compatibility"][field] = "2"
    (b.state_dir / "known-good.json").write_text(json.dumps(known_good))
    assert_rejected_before_replacement(b, runner, len(runner.commands), "schema-changing")


@pytest.mark.parametrize(
    ("setting", "message"),
    [
        ("missing_and_registry_down", "missing locally and could not be pulled"),
        ("wrong_identity", "configuration ID"),
        ("daemon_error", "cannot establish local rollback image state"),
    ],
)
def test_unusable_rollback_image_blocks_replacement(
    deployment: DeploymentConfig, tmp_path: Path, setting: str, message: str
):
    runner, b = established_a_then_b(deployment, tmp_path)
    since = len(runner.commands)
    real_run = runner.run

    # Disturb only release A; the candidate itself stays valid.
    def run(args, **kwargs):
        command = list(args)
        if "inspect" in command and "image" in command and command[-1] == REFERENCE:
            if setting == "daemon_error":
                return release.CommandResult(1, "", "permission denied")
            if setting == "wrong_identity":
                value = runner._image(REFERENCE) | {"Id": LEGACY_IMAGE_ID}
                return release.CommandResult(0, json.dumps([value]), "")
            return release.CommandResult(1, "", f"Error: No such image: {REFERENCE}")
        if "pull" in command and command[-1] == REFERENCE:
            raise DeploymentError("synthetic registry unavailable")
        return real_run(args, **kwargs)

    runner.run = run  # type: ignore[method-assign]
    assert_rejected_before_replacement(b, runner, since, message)
    assert read(b, "known-good.json")["image_reference"] == REFERENCE


def test_absent_rollback_image_is_pulled_by_digest_before_replacement(
    deployment: DeploymentConfig, tmp_path: Path
):
    runner, b = established_a_then_b(deployment, tmp_path)
    runner.absent_images.add(REFERENCE)
    since = len(runner.commands)
    host_deploy(b, runner)
    commands = runner.commands[since:]
    pulled = next(i for i, c in enumerate(commands) if "pull" in c and c[-1] == REFERENCE)
    stopped = next(i for i, c in enumerate(commands) if "stop" in c)
    assert pulled < stopped
    assert history(b, "attempt.json")["rollback_readiness"]["image_source"] == "registry"


def test_candidate_identical_to_rollback_target_is_rejected(
    deployment: DeploymentConfig,
):
    runner = FakeDockerRunner()
    runner.container_kind = "absent"
    host_deploy(deployment, runner)
    finalize_release(deployment, runner=runner)
    again = replace(deployment, deployment_id="local-test-2")
    assert_rejected_before_replacement(again, runner, len(runner.commands), "identical")


def test_interrupted_legacy_admission_does_not_block_later_deployments(
    deployment: DeploymentConfig, monkeypatch: pytest.MonkeyPatch
):
    runner = FakeDockerRunner()
    with interrupt(monkeypatch, "known-good.json", "after"):
        host_deploy(deployment, runner)
    recover_release(deployment, runner=runner, readiness=succeeds)
    again = replace(deployment, deployment_id="local-test-2")
    assert host_deploy(again, runner)["result"] == "host_verified_pending_external_checks"


# --- 2. original rollback target and promotion commit point ------------------


def test_rollback_uses_preserved_target_even_if_known_good_names_the_candidate(
    deployment: DeploymentConfig, tmp_path: Path
):
    runner, b = established_a_then_b(deployment, tmp_path)
    host_deploy(b, runner)
    # known-good is changed by something other than this deployment's commit.
    foreign = read(b, "candidate.json") | {"deployment_id": "someone-else"}
    (b.state_dir / "known-good.json").write_text(json.dumps(foreign))
    record_external_failure(b, "public_https", runner=runner, readiness=succeeds)
    assert runner.compose_image == REFERENCE
    assert history(b, "rollback.json")["target"]["image_reference"] == REFERENCE


def test_modified_rollback_target_requires_manual_recovery(
    deployment: DeploymentConfig, tmp_path: Path
):
    runner, b = established_a_then_b(deployment, tmp_path)
    host_deploy(b, runner)
    target = b.state_dir / "history/local-test-2/rollback-target.json"
    target.chmod(0o600)
    target.write_text(json.dumps(read(b, "candidate.json")))
    since = len(runner.commands)
    with pytest.raises(DeploymentError, match="has been modified"):
        record_external_failure(b, "public_https", runner=runner, readiness=succeeds)
    assert not changes(runner, since)
    assert read(b, "reservation.json")["status"] == "manual_recovery_required"


PROMOTION_POINTS = [
    (name, when)
    for name in (
        "known-good.json",
        "current.json",
        "attempt.json",
        "last-outcome.json",
        "clear_reservation",
    )
    for when in ("before", "after")
]


def resolve(
    how: str, config: DeploymentConfig, runner: FakeDockerRunner
) -> dict[str, Any]:
    if how == "recover":
        return recover_release(config, runner=runner, readiness=succeeds)
    if how == "finalize":
        return finalize_release(config, runner=runner)
    return record_external_failure(
        config, "finalization", runner=runner, readiness=succeeds
    )


@pytest.mark.parametrize("how", ["recover", "finalize", "fail"])
@pytest.mark.parametrize(("name", "when"), PROMOTION_POINTS)
def test_interrupted_promotion_is_recoverable(
    deployment: DeploymentConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    when: str,
    how: str,
):
    runner, b = established_a_then_b(deployment, tmp_path)
    host_deploy(b, runner)
    with interrupt(monkeypatch, name, when):
        finalize_release(b, runner=runner)
    committed = (name, when) != ("known-good.json", "before")
    since = len(runner.commands)
    outcome = resolve(how, b, runner)
    if committed or how != "fail":
        assert outcome["result"] == "succeeded"
        assert not changes(runner, since)
        for record in ("known-good.json", "current.json"):
            assert read(b, record)["image_reference"] == B_REFERENCE
        assert history(b, "attempt.json")["status"] == "succeeded"
        assert read(b, "last-outcome.json")["result"] == "succeeded"
        assert not (b.state_dir / "reservation.json").exists()
        assert resolve(how, b, runner)["result"] == "succeeded"
    else:
        assert outcome["rollback_result"] == "rollback_host_verified_pending_external_checks"
        assert runner.compose_image == REFERENCE
        assert read(b, "known-good.json")["image_reference"] == REFERENCE


# --- 3. rollback and rollback finalization are idempotent --------------------

SUCCESS_RECORDS = [
    ("attempt.json", lambda r: r.get("rollback_status") == "rollback_succeeded"),
    ("current.json", status_is("restored_known_good")),
    ("last-outcome.json", lambda r: r.get("rollback_result") == "rollback_succeeded"),
    ("clear_reservation", lambda _r: True),
]
AFTER_COMMIT = [("rollback.json", "after", status_is("rollback_succeeded"))] + [
    (name, when, match) for name, match in SUCCESS_RECORDS for when in ("before", "after")
]


def rolled_back_b(
    deployment: DeploymentConfig, tmp_path: Path
) -> tuple[FakeDockerRunner, DeploymentConfig]:
    runner, b = established_a_then_b(deployment, tmp_path)
    host_deploy(b, runner)
    record_external_failure(b, "public_https", runner=runner, readiness=succeeds)
    return runner, b


def assert_rolled_back(config: DeploymentConfig, outcome: dict[str, Any]) -> None:
    assert outcome["rollback_result"] == "rollback_succeeded"
    assert history(config, "rollback.json")["status"] == "rollback_succeeded"
    assert history(config, "attempt.json")["rollback_status"] == "rollback_succeeded"
    assert history(config, "candidate-outcome.json")["result"] == "failed"
    assert read(config, "current.json")["image_reference"] == REFERENCE
    assert read(config, "known-good.json")["image_reference"] == REFERENCE
    assert read(config, "last-outcome.json")["rollback_result"] == "rollback_succeeded"
    assert not (config.state_dir / "reservation.json").exists()


@pytest.mark.parametrize("how", ["recover", "finalize", "fail"])
@pytest.mark.parametrize(("name", "when", "match"), AFTER_COMMIT)
def test_interruption_after_rollback_success_never_becomes_failure(
    deployment: DeploymentConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    when: str,
    match: Callable[[dict[str, Any]], bool],
    how: str,
):
    runner, b = rolled_back_b(deployment, tmp_path)
    with interrupt(monkeypatch, name, when, match):
        finalize_release(b, runner=runner)
    since = len(runner.commands)
    assert resolve(how, b, runner)["rollback_result"] == "rollback_succeeded"
    assert runner.commands[since:] == []
    assert_rolled_back(b, resolve(how, b, runner))


@pytest.mark.parametrize("how", ["recover", "finalize"])
@pytest.mark.parametrize(
    ("name", "when", "match"),
    [
        ("reservation.json", "after", status_is("rollback_finalization_in_progress")),
        ("rollback.json", "before", status_is("rollback_finalization_in_progress")),
        ("rollback.json", "after", status_is("rollback_finalization_in_progress")),
        ("rollback.json", "before", status_is("rollback_succeeded")),
    ],
)
def test_interruption_before_rollback_commit_completes_without_replacement(
    deployment: DeploymentConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    when: str,
    match: Callable[[dict[str, Any]], bool],
    how: str,
):
    runner, b = rolled_back_b(deployment, tmp_path)
    with interrupt(monkeypatch, name, when, match):
        finalize_release(b, runner=runner)
    since = len(runner.commands)
    assert_rolled_back(b, resolve(how, b, runner))
    assert not changes(runner, since)


ROLLBACK_POINTS = [
    (name, when, match)
    for name, match in (
        ("candidate-outcome.json", lambda _r: True),
        ("attempt.json", status_is("failed_external")),
        ("candidate.json", status_is("failed")),
        ("rollback.json", status_is("rollback_pending")),
        ("attempt.json", lambda r: r.get("rollback_status") == "rollback_pending"),
        ("reservation.json", status_is("rollback_pending")),
        ("rollback.json", status_is("rollback_in_progress")),
        ("reservation.json", status_is("rollback_in_progress")),
        ("rollback.json", status_is("rollback_host_verified_pending_external_checks")),
        (
            "attempt.json",
            lambda r: r.get("rollback_status")
            == "rollback_host_verified_pending_external_checks",
        ),
        ("reservation.json", status_is("rollback_external_verification")),
        ("last-outcome.json", lambda r: "rollback_result" in r),
    )
    for when in ("before", "after")
]


@pytest.mark.parametrize(("name", "when", "match"), ROLLBACK_POINTS)
def test_interrupted_rollback_resumes_with_the_same_target(
    deployment: DeploymentConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    when: str,
    match: Callable[[dict[str, Any]], bool],
):
    runner, b = established_a_then_b(deployment, tmp_path)
    host_deploy(b, runner)
    since = len(runner.commands)
    with interrupt(monkeypatch, name, when, match):
        record_external_failure(b, "public_https", runner=runner, readiness=succeeds)
    recovered = recover_release(b, runner=runner, readiness=succeeds)
    assert recovered["rollback_result"] == "rollback_host_verified_pending_external_checks"
    assert_rolled_back(b, finalize_release(b, runner=runner))
    later = runner.commands[since:]
    assert not [c for c in later if "pull" in c or "build" in c]
    assert sum("up" in c for c in later) == 1


@pytest.mark.parametrize("how", ["recover", "finalize", "fail"])
@pytest.mark.parametrize(
    ("name", "when"),
    [("candidate-outcome.json", "after"), ("attempt.json", "after"), ("candidate.json", "after")],
)
def test_declared_failure_during_finalization_is_never_promoted(
    deployment: DeploymentConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    when: str,
    how: str,
):
    runner, b = established_a_then_b(deployment, tmp_path)
    host_deploy(b, runner)
    with interrupt(monkeypatch, "known-good.json", "before"):
        finalize_release(b, runner=runner)
    with interrupt(monkeypatch, name, when):
        record_external_failure(b, "finalization", runner=runner, readiness=succeeds)
    if how == "finalize":
        with pytest.raises(DeploymentError, match="cannot be promoted"):
            resolve(how, b, runner)
    else:
        assert resolve(how, b, runner)["result"] == "deployment_failed"
    assert read(b, "known-good.json")["image_reference"] == REFERENCE


# --- 4. unsuccessful rollback ------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "verification"),
    [
        ("public_https", "failed"),
        ("gateway_enforcement", "failed"),
        ("public_port_exposure", "failed"),
        ("finalization", "unconfirmed"),
        ("cancelled", "unconfirmed"),
    ],
)
def test_failed_recovery_verification_is_recorded_with_candidate_outcome_intact(
    deployment: DeploymentConfig, tmp_path: Path, kind: str, verification: str
):
    runner, b = rolled_back_b(deployment, tmp_path)
    candidate = history(b, "candidate-outcome.json")
    outcome = record_external_failure(b, kind, runner=runner, readiness=succeeds)
    assert outcome["rollback_result"] == "rollback_failed"
    assert outcome["host_recovery"] == "succeeded"
    assert outcome["external_recovery_verification"] == verification
    assert outcome["manual_recovery_required"] is True
    assert history(b, "candidate-outcome.json") == candidate
    assert candidate["trigger"] == "public_https"
    assert read(b, "reservation.json")["status"] == "manual_recovery_required"
    with pytest.raises(DeploymentError, match="requires manual recovery"):
        finalize_release(b, runner=runner)


@pytest.mark.parametrize("how", ["recover", "fail"])
@pytest.mark.parametrize(
    ("name", "when", "match"),
    [("rollback.json", "after", status_is("rollback_failed"))]
    + [
        (name, when, match)
        for name, match in (
            ("attempt.json", status_is("manual_recovery_required")),
            ("reservation.json", status_is("manual_recovery_required")),
            ("last-outcome.json", lambda r: r.get("rollback_result") == "rollback_failed"),
        )
        for when in ("before", "after")
    ],
)
def test_interrupted_failure_recording_is_completed_not_retried(
    deployment: DeploymentConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    when: str,
    match: Callable[[dict[str, Any]], bool],
    how: str,
):
    runner, b = rolled_back_b(deployment, tmp_path)
    with interrupt(monkeypatch, name, when, match):
        record_external_failure(b, "public_https", runner=runner, readiness=succeeds)
    # A fully recorded reservation makes explicit recovery a deliberate retry.
    retry = how == "recover" and read(b, "reservation.json")["status"] == (
        "manual_recovery_required"
    )
    since = len(runner.commands)
    outcome = resolve(how, b, runner)
    if retry:
        assert outcome["rollback_result"] == "rollback_host_verified_pending_external_checks"
    else:
        assert outcome["rollback_result"] == "rollback_failed"
        assert runner.commands[since:] == []
        assert read(b, "reservation.json")["status"] == "manual_recovery_required"
        assert history(b, "attempt.json")["rollback_status"] == "rollback_failed"
        assert read(b, "last-outcome.json")["manual_recovery_required"] is True


def test_invalid_runtime_at_rollback_time_records_manual_recovery(
    deployment: DeploymentConfig, tmp_path: Path
):
    runner, b = established_a_then_b(deployment, tmp_path)
    host_deploy(b, runner)
    b.runtime_env_path.write_text("CALENDAR_IMPL=fake\n", encoding="utf-8")
    with pytest.raises(DeploymentError, match="Dropbox credential"):
        record_external_failure(b, "public_https", runner=runner, readiness=succeeds)
    assert read(b, "reservation.json")["status"] == "manual_recovery_required"
    assert history(b, "rollback.json")["status"] == "manual_recovery_required"
    assert read(b, "last-outcome.json")["manual_recovery_required"] is True


# --- 5. registry outages -----------------------------------------------------


def test_rollback_succeeds_from_local_image_while_registry_is_down(
    deployment: DeploymentConfig, tmp_path: Path
):
    runner, b = established_a_then_b(deployment, tmp_path)
    host_deploy(b, runner)
    runner.registry_down = True
    since = len(runner.commands)
    outcome = record_external_failure(b, "public_https", runner=runner, readiness=succeeds)
    assert outcome["rollback_image_source"] == "local"
    assert_rolled_back(b, finalize_release(b, runner=runner))
    assert not [c for c in runner.commands[since:] if "pull" in c]


def test_missing_local_image_during_outage_substitutes_nothing(
    deployment: DeploymentConfig, tmp_path: Path
):
    runner, b = established_a_then_b(deployment, tmp_path)
    host_deploy(b, runner)
    runner.registry_down = True
    runner.absent_images.add(REFERENCE)
    since = len(runner.commands)
    with pytest.raises(DeploymentError, match="could not be pulled by digest"):
        record_external_failure(b, "public_https", runner=runner, readiness=succeeds)
    later = runner.commands[since:]
    assert [c[-1] for c in later if "pull" in c] == [REFERENCE]
    assert not [c for c in later if {"up", "stop", "rm", "tag"} & set(c)]
    assert read(b, "reservation.json")["status"] == "manual_recovery_required"


def test_unredacted_output_is_available_only_without_raising():
    runner = CommandRunner()
    runner.add_secret("synthetic-secret-value")
    command = [base.sys.executable, "-c", "print('synthetic-secret-value')"]
    assert "synthetic-secret-value" not in runner.run(command).stdout
    assert "synthetic-secret-value" not in runner.run(command, redact=False).stdout
    raw = runner.run(command, redact=False, check=False)
    assert raw.stdout.strip() == "synthetic-secret-value"


def test_first_install_has_no_rollback_target(deployment: DeploymentConfig):
    runner = FakeDockerRunner()
    runner.container_kind = "absent"
    runner.fail_next_up = True
    with pytest.raises(DeploymentError, match="no verified known-good rollback target"):
        deploy_release(deployment, runner=runner, readiness=succeeds)
    assert read(deployment, "reservation.json")["status"] == "manual_recovery_required"
