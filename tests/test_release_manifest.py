"""Behavioral validation of untrusted Stage 1B release evidence."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.release_manifest import ManifestError, validate_release
from tests.release_helpers import (
    ATTEMPT,
    IMAGE_DIGEST,
    IMAGE_ID,
    REPOSITORY,
    RUN_ID,
    SHA,
    manifest_data,
    origin_data,
    write_evidence,
)


def validate(tmp_path: Path, **manifest_changes: object):
    manifest, origin = write_evidence(
        tmp_path, manifest=manifest_data(**manifest_changes)
    )
    return validate_release(manifest, origin, image_repository=REPOSITORY)


def test_valid_manifest_is_bound_to_the_authorized_publishing_run(tmp_path: Path):
    manifest, origin = validate(tmp_path)

    assert manifest.image_reference == f"{REPOSITORY}@{IMAGE_DIGEST}"
    assert manifest.image_id == IMAGE_ID
    assert origin.run_id == RUN_ID
    assert origin.run_attempt == ATTEMPT


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"git_commit_sha": "short"}, "full lowercase Git SHA"),
        ({"image_digest": "sha256:bad"}, "immutable SHA-256"),
        ({"registry_config_digest": "sha256:" + "e" * 64}, "tested image_id"),
        ({"target_architecture": "linux/arm64"}, "unsupported"),
        ({"smoke_test_result": "failed"}, "smoke testing"),
        ({"build_github_actions_run_id": "nope"}, "positive decimal"),
        ({"publication_github_actions_run_id": "999"}, "same workflow run"),
    ],
)
def test_malformed_or_unsupported_manifest_values_fail_closed(
    tmp_path: Path, change: dict[str, object], message: str
):
    with pytest.raises(ManifestError, match=message):
        validate(tmp_path, **change)


def test_missing_and_unexpected_manifest_fields_are_rejected(tmp_path: Path):
    missing = manifest_data()
    missing.pop("image_id")
    manifest, origin = write_evidence(tmp_path, manifest=missing)
    with pytest.raises(ManifestError, match="missing: image_id"):
        validate_release(manifest, origin, image_repository=REPOSITORY)

    extra = manifest_data(credential="synthetic")
    manifest.write_text(json.dumps(extra), encoding="utf-8")
    with pytest.raises(ManifestError, match="unexpected: credential"):
        validate_release(manifest, origin, image_repository=REPOSITORY)


def test_unauthorized_repository_is_rejected(tmp_path: Path):
    manifest, origin = write_evidence(tmp_path)
    with pytest.raises(ManifestError, match="unauthorized image repository"):
        validate_release(
            manifest,
            origin,
            image_repository="ghcr.io/attacker/unreviewed",
        )


def test_tag_only_reference_is_rejected(tmp_path: Path):
    with pytest.raises(ManifestError, match="image_reference"):
        validate(
            tmp_path,
            image_reference=f"{REPOSITORY}:sha-{SHA}",
        )


@pytest.mark.parametrize(
    ("origin_change", "message"),
    [
        ({"workflow_path": ".github/workflows/other.yml"}, "publishing workflow"),
        ({"event": "push"}, "manually dispatched"),
        ({"conclusion": "failure"}, "did not succeed"),
        ({"head_branch": "main"}, "unauthorized branch"),
        ({"head_sha": "f" * 40}, "artifact_name"),
        ({"github_actions_run_id": "777"}, "artifact_name"),
        ({"github_actions_run_attempt": 4}, "artifact_name"),
    ],
)
def test_untrusted_or_inconsistent_origin_is_rejected(
    tmp_path: Path, origin_change: dict[str, object], message: str
):
    manifest, origin = write_evidence(
        tmp_path, origin=origin_data(**origin_change)
    )
    with pytest.raises(ManifestError, match=message):
        validate_release(manifest, origin, image_repository=REPOSITORY)


def test_well_formed_but_wrong_origin_sha_is_rejected(tmp_path: Path):
    other = "f" * 40
    origin = origin_data(
        head_sha=other,
        artifact_name=f"release-manifest-{other}-{RUN_ID}-{ATTEMPT}",
    )
    manifest_path, origin_path = write_evidence(tmp_path, origin=origin)
    with pytest.raises(ManifestError, match="revision does not match"):
        validate_release(manifest_path, origin_path, image_repository=REPOSITORY)


def test_well_formed_but_wrong_publication_attempt_is_rejected(tmp_path: Path):
    other_attempt = 3
    origin = origin_data(
        github_actions_run_attempt=other_attempt,
        artifact_name=f"release-manifest-{SHA}-{RUN_ID}-{other_attempt}",
    )
    manifest_path, origin_path = write_evidence(tmp_path, origin=origin)
    with pytest.raises(ManifestError, match="publication attempt"):
        validate_release(manifest_path, origin_path, image_repository=REPOSITORY)
