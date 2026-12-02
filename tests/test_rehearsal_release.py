"""The manual rehearsal mode: explicit, localhost only, and never mixed with official releases."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from scripts import rehearsal_manifest
from scripts.deploy_release import (
    DeploymentConfig,
    DeploymentError,
    build_parser,
    config_from_args,
    deploy_release,
    finalize_release,
    require_same_kind,
)
from scripts.release_manifest import ManifestError, validate_release
from tests.release_helpers import IMAGE_DIGEST, IMAGE_ID, SHA, manifest_data, origin_data, write_evidence
from tests.test_digest_deployment import FakeDockerRunner, deployment, succeeds  # noqa: F401

LOCAL = "localhost:5000/rehearsal/document-storage"
REFERENCE = f"{LOCAL}@{IMAGE_DIGEST}"


def host_image(**changes: Any) -> dict[str, Any]:
    image: dict[str, Any] = {
        "Id": IMAGE_ID, "RepoDigests": [REFERENCE], "Architecture": "amd64",
        "Config": {"Labels": {
            "org.opencontainers.image.revision": SHA,
            "org.opencontainers.image.created": "2026-12-01T10:00:00Z",
        }},
    }
    image.update(changes)
    return image


def smoke_receipt(**changes: Any) -> dict[str, Any]:
    """What the smoke test script writes after it has run against the image."""
    receipt: dict[str, Any] = {"image_id": IMAGE_ID, "git_commit_sha": SHA, "result": "passed", "failed_step": "",
                               "executed_at": "2026-12-01T10:05:00Z"}
    receipt.update(changes)
    return receipt


def generated(**changes: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    values: dict[str, Any] = {
        "reference": REFERENCE, "image": host_image(), "config_digest": IMAGE_ID,
        "archive_sha256": "d" * 64, "tested_image_id": IMAGE_ID, "commit": SHA,
        "branch": "yashwanth-hw3-m2-release", "build_number": "20261201100000",
        "smoke_report": smoke_receipt(),
    }
    values.update(changes)
    return rehearsal_manifest.evidence(**values)


def written(tmp_path: Path) -> tuple[Path, Path]:
    manifest, origin = generated()
    return write_evidence(tmp_path, manifest=manifest, origin=origin)


def test_rehearsal_evidence_is_accepted_only_in_rehearsal_mode(tmp_path: Path):
    manifest_path, origin_path = written(tmp_path)

    manifest, origin = validate_release(manifest_path, origin_path, image_repository=LOCAL, rehearsal=True)
    assert manifest.image_reference == REFERENCE
    assert (origin.event, origin.workflow_path) == ("manual_rehearsal", "manual-rehearsal")
    assert origin.head_branch == "yashwanth-hw3-m2-release"
    # The official path, which the workflows use, refuses the same files.
    with pytest.raises(ManifestError, match="not the publishing workflow"):
        validate_release(manifest_path, origin_path, image_repository=LOCAL)


def test_an_official_origin_is_not_a_rehearsal(tmp_path: Path):
    manifest_path, origin_path = write_evidence(
        tmp_path,
        manifest=manifest_data(image_repository=LOCAL, image_reference=REFERENCE),
        origin=origin_data(github_repository=LOCAL),
    )
    with pytest.raises(ManifestError, match="does not declare a manual rehearsal"):
        validate_release(manifest_path, origin_path, image_repository=LOCAL, rehearsal=True)


@pytest.mark.parametrize(
    "repository",
    ["ghcr.io/dayana20/sandbox", "registry.example.com:5000/team/app", "localhost/team/app",
     "10.0.0.5:5000/team/app", "localhost.example.com:5000/team/app"],
)
def test_rehearsal_mode_refuses_any_registry_that_is_not_on_the_host(tmp_path: Path, repository: str):
    manifest_path, origin_path = written(tmp_path)
    with pytest.raises(ManifestError, match="registry on this host"):
        validate_release(manifest_path, origin_path, image_repository=repository, rehearsal=True)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"config_digest": "sha256:" + "e" * 64}, "containerd image store"),
        ({"tested_image_id": "sha256:" + "e" * 64}, "not the one that was smoke-tested"),
        ({"image": host_image(RepoDigests=[])}, "does not record this registry digest"),
        ({"image": host_image(Architecture="arm64")}, "linux/amd64"),
        ({"commit": "f" * 40}, "not built from this commit"),
        ({"reference": f"ghcr.io/example/app@{IMAGE_DIGEST}"}, "on this host"),
    ],
)
def test_evidence_is_only_written_for_what_the_host_really_holds(change: dict[str, Any], message: str):
    with pytest.raises(ManifestError, match=message):
        generated(**change)


def test_the_registry_manifest_must_match_its_digest(monkeypatch: pytest.MonkeyPatch):
    body = json.dumps({"config": {"digest": IMAGE_ID}}).encode()

    class Response:
        def __enter__(self) -> Response:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self) -> bytes:
            return body

    monkeypatch.setattr(rehearsal_manifest.urllib.request, "urlopen", lambda *a, **k: Response())
    digest = "sha256:" + hashlib.sha256(body).hexdigest()
    assert rehearsal_manifest.registry_config_digest(LOCAL, digest) == IMAGE_ID
    with pytest.raises(ManifestError, match="different manifest"):
        rehearsal_manifest.registry_config_digest(LOCAL, IMAGE_DIGEST)


def test_the_flag_is_off_unless_given():
    arguments = [
        "deploy", "--manifest", "m", "--trusted-origin", "o", "--compose-file", "c", "--runtime-env", "e",
        "--agent-env", "a", "--secrets-dir", "s", "--state-dir", "d",
        "--authorized-image-repository", LOCAL, "--deployment-id", "x",
    ]
    assert config_from_args(build_parser().parse_args(arguments)).rehearsal is False
    assert config_from_args(build_parser().parse_args([*arguments, "--rehearsal"])).rehearsal is True
    root = Path(__file__).resolve().parents[1]
    for name in ("scripts/run_digest_deployment.sh", ".github/workflows/deploy-image-oci.yml",
                 ".github/workflows/publish-image.yml"):
        assert "rehearsal" not in (root / name).read_text(encoding="utf-8")


def test_rehearsal_and_official_releases_never_replace_each_other(deployment: DeploymentConfig):  # noqa: F811
    rehearsal = dataclasses.replace(deployment, rehearsal=True)
    legacy = {"kind": "legacy_compose_baseline"}
    require_same_kind(deployment, legacy)
    require_same_kind(rehearsal, legacy)
    require_same_kind(deployment, {"kind": "registry_release"})
    require_same_kind(rehearsal, {"kind": "registry_release", "rehearsal": True})
    with pytest.raises(DeploymentError, match="official release"):
        require_same_kind(rehearsal, {"kind": "registry_release"})
    with pytest.raises(DeploymentError, match="manual rehearsal"):
        require_same_kind(deployment, {"kind": "registry_release", "rehearsal": True})


def test_an_official_release_is_not_marked_as_a_rehearsal(deployment: DeploymentConfig):  # noqa: F811
    runner = FakeDockerRunner()
    deploy_release(deployment, runner=runner, readiness=succeeds)
    finalize_release(deployment, runner=runner)
    known_good = json.loads((deployment.state_dir / "known-good.json").read_text(encoding="utf-8"))
    assert "rehearsal" not in known_good
