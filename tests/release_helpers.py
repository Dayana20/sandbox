"""Synthetic, credential-free Stage 1B release evidence for tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


SHA = "a" * 40
IMAGE_DIGEST = "sha256:" + "b" * 64
IMAGE_ID = "sha256:" + "c" * 64
REPOSITORY = "ghcr.io/example/document-storage"
RUN_ID = "123456789"
ATTEMPT = 2


def manifest_data(**changes: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": 1,
        "git_commit_sha": SHA,
        "image_repository": REPOSITORY,
        "image_tag": f"sha-{SHA}-run-{RUN_ID}-1",
        "image_id": IMAGE_ID,
        "image_archive_sha256": "d" * 64,
        "image_digest": IMAGE_DIGEST,
        "image_reference": f"{REPOSITORY}@{IMAGE_DIGEST}",
        "registry_config_digest": IMAGE_ID,
        "target_architecture": "linux/amd64",
        "build_timestamp": "2026-11-29T12:00:00Z",
        "build_github_actions_run_id": RUN_ID,
        "build_github_actions_run_attempt": 1,
        "publication_github_actions_run_id": RUN_ID,
        "publication_github_actions_run_attempt": ATTEMPT,
        "smoke_test_result": "passed",
    }
    data.update(changes)
    return data


def origin_data(**changes: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": 1,
        "github_repository": "example/document-storage",
        "workflow_path": ".github/workflows/publish-image.yml",
        "event": "workflow_dispatch",
        "conclusion": "success",
        "head_branch": "hw3-milestone2",
        "head_sha": SHA,
        "github_actions_run_id": RUN_ID,
        "github_actions_run_attempt": ATTEMPT,
        "artifact_name": f"release-manifest-{SHA}-{RUN_ID}-{ATTEMPT}",
    }
    data.update(changes)
    return data


def write_evidence(
    folder: Path,
    *,
    manifest: dict[str, Any] | None = None,
    origin: dict[str, Any] | None = None,
) -> tuple[Path, Path]:
    manifest_path = folder / "release-manifest.json"
    origin_path = folder / "trusted-origin.json"
    manifest_path.write_text(json.dumps(manifest or manifest_data()), encoding="utf-8")
    origin_path.write_text(json.dumps(origin or origin_data()), encoding="utf-8")
    return manifest_path, origin_path
