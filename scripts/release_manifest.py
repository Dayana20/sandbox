"""Strict validation for Stage 1B release manifests and trusted origins."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final


class ManifestError(ValueError):
    """Raised when release evidence is malformed or unauthorized."""


SHA_RE: Final = re.compile(r"[0-9a-f]{40}")
DIGEST_RE: Final = re.compile(r"sha256:[0-9a-f]{64}")
ARCHIVE_RE: Final = re.compile(r"[0-9a-f]{64}")
RUN_ID_RE: Final = re.compile(r"[1-9][0-9]*")
REPOSITORY_RE: Final = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?)(?::[1-9][0-9]{0,4})?"
    r"/[a-z0-9]+(?:[._/-][a-z0-9]+)*"
)
SUPPORTED_PLATFORMS: Final = frozenset({"linux/amd64"})
PUBLISH_WORKFLOW: Final = ".github/workflows/publish-image.yml"
AUTHORIZED_BRANCH: Final = "hw3-milestone2"
MAX_JSON_BYTES: Final = 64 * 1024

# A manual rehearsal: an image built by hand and served by a registry on the
# host itself. Its origin says so instead of claiming a publishing run, and it
# is accepted only when asked for, only for a loopback registry.
REHEARSAL_WORKFLOW: Final = "manual-rehearsal"
REHEARSAL_EVENT: Final = "manual_rehearsal"
LOOPBACK_REPOSITORY_RE: Final = re.compile(
    r"(?:localhost|127\.0\.0\.1):[1-9][0-9]{0,4}/[a-z0-9]+(?:[._/-][a-z0-9]+)*"
)

MANIFEST_FIELDS: Final = frozenset(
    {
        "schema_version",
        "git_commit_sha",
        "image_repository",
        "image_tag",
        "image_id",
        "image_archive_sha256",
        "image_digest",
        "image_reference",
        "registry_config_digest",
        "target_architecture",
        "build_timestamp",
        "build_github_actions_run_id",
        "build_github_actions_run_attempt",
        "publication_github_actions_run_id",
        "publication_github_actions_run_attempt",
        "smoke_test_result",
    }
)

ORIGIN_FIELDS: Final = frozenset(
    {
        "schema_version",
        "github_repository",
        "workflow_path",
        "event",
        "conclusion",
        "head_branch",
        "head_sha",
        "github_actions_run_id",
        "github_actions_run_attempt",
        "artifact_name",
    }
)


def _require_exact_fields(data: dict[str, Any], expected: frozenset[str], name: str) -> None:
    actual = frozenset(data)
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing: {', '.join(missing)}")
        if extra:
            details.append(f"unexpected: {', '.join(extra)}")
        raise ManifestError(f"invalid {name} schema ({'; '.join(details)})")


def _string(data: dict[str, Any], field: str) -> str:
    value = data.get(field)
    if not isinstance(value, str):
        raise ManifestError(f"{field} must be a string")
    return value


def _positive_int(data: dict[str, Any], field: str) -> int:
    value = data.get(field)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ManifestError(f"{field} must be a positive integer")
    return value


def _load_json_object(path: Path, name: str) -> dict[str, Any]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ManifestError(f"cannot read {name}") from exc
    if size > MAX_JSON_BYTES:
        raise ManifestError(f"{name} is too large")
    try:
        value: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"{name} is not valid UTF-8 JSON") from exc
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ManifestError(f"{name} must be a JSON object")
    return value


@dataclass(frozen=True)
class TrustedOrigin:
    github_repository: str
    workflow_path: str
    event: str
    conclusion: str
    head_branch: str
    head_sha: str
    run_id: str
    run_attempt: int
    artifact_name: str

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, rehearsal: bool = False) -> TrustedOrigin:
        _require_exact_fields(data, ORIGIN_FIELDS, "trusted origin")
        if data.get("schema_version") != 1:
            raise ManifestError("unsupported trusted origin schema_version")
        repository = _string(data, "github_repository")
        if repository != repository.lower() or not REPOSITORY_RE.fullmatch(repository):
            raise ManifestError("github_repository must be a lowercase owner/repository")
        sha = _string(data, "head_sha")
        if not SHA_RE.fullmatch(sha):
            raise ManifestError("head_sha must be a full lowercase Git SHA")
        run_id = _string(data, "github_actions_run_id")
        if not RUN_ID_RE.fullmatch(run_id):
            raise ManifestError("github_actions_run_id must be a positive decimal string")
        attempt = _positive_int(data, "github_actions_run_attempt")
        expected_artifact = f"release-manifest-{sha}-{run_id}-{attempt}"
        artifact = _string(data, "artifact_name")
        if artifact != expected_artifact:
            raise ManifestError("artifact_name does not match the publishing run")
        workflow = _string(data, "workflow_path")
        if workflow != (REHEARSAL_WORKFLOW if rehearsal else PUBLISH_WORKFLOW):
            raise ManifestError(
                "rehearsal origin does not declare a manual rehearsal"
                if rehearsal else "trusted origin is not the publishing workflow"
            )
        event = _string(data, "event")
        if event != (REHEARSAL_EVENT if rehearsal else "workflow_dispatch"):
            raise ManifestError(
                "rehearsal origin does not declare a manual rehearsal"
                if rehearsal else "publishing run was not manually dispatched"
            )
        conclusion = _string(data, "conclusion")
        if conclusion != "success":
            raise ManifestError("publishing run did not succeed")
        branch = _string(data, "head_branch")
        # A rehearsal records the branch it was built from; it authorizes nothing.
        if not branch or (not rehearsal and branch != AUTHORIZED_BRANCH):
            raise ManifestError("publishing run used an unauthorized branch")
        return cls(
            github_repository=repository,
            workflow_path=workflow,
            event=event,
            conclusion=conclusion,
            head_branch=branch,
            head_sha=sha,
            run_id=run_id,
            run_attempt=attempt,
            artifact_name=artifact,
        )

    @classmethod
    def from_file(cls, path: Path, *, rehearsal: bool = False) -> TrustedOrigin:
        return cls.from_dict(_load_json_object(path, "trusted origin"), rehearsal=rehearsal)


@dataclass(frozen=True)
class ReleaseManifest:
    git_commit_sha: str
    image_repository: str
    image_tag: str
    image_id: str
    image_archive_sha256: str
    image_digest: str
    image_reference: str
    registry_config_digest: str
    target_architecture: str
    build_timestamp: str
    build_run_id: str
    build_run_attempt: int
    publication_run_id: str
    publication_run_attempt: int
    smoke_test_result: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReleaseManifest:
        _require_exact_fields(data, MANIFEST_FIELDS, "release manifest")
        if data.get("schema_version") != 1:
            raise ManifestError("unsupported release manifest schema_version")

        sha = _string(data, "git_commit_sha")
        if not SHA_RE.fullmatch(sha):
            raise ManifestError("git_commit_sha must be a full lowercase Git SHA")
        repository = _string(data, "image_repository")
        if repository != repository.lower() or not REPOSITORY_RE.fullmatch(repository):
            raise ManifestError("image_repository is malformed or not lowercase")
        if "@" in repository:
            raise ManifestError("image_repository must not contain a digest")

        digest = _string(data, "image_digest")
        image_id = _string(data, "image_id")
        config_digest = _string(data, "registry_config_digest")
        for field, value in (
            ("image_digest", digest),
            ("image_id", image_id),
            ("registry_config_digest", config_digest),
        ):
            if not DIGEST_RE.fullmatch(value):
                raise ManifestError(f"{field} must be an immutable SHA-256 digest")
        if image_id != config_digest:
            raise ManifestError("registry_config_digest does not match the tested image_id")

        reference = _string(data, "image_reference")
        if reference != f"{repository}@{digest}":
            raise ManifestError("image_reference must be the authorized repository at image_digest")
        if "@sha256:" not in reference:
            raise ManifestError("tag-only image references are forbidden")

        platform = _string(data, "target_architecture")
        if platform not in SUPPORTED_PLATFORMS:
            raise ManifestError("target_architecture is unsupported")
        if _string(data, "smoke_test_result") != "passed":
            raise ManifestError("release did not pass smoke testing")

        build_run_id = _string(data, "build_github_actions_run_id")
        publication_run_id = _string(data, "publication_github_actions_run_id")
        if not RUN_ID_RE.fullmatch(build_run_id):
            raise ManifestError("build_github_actions_run_id must be a positive decimal string")
        if not RUN_ID_RE.fullmatch(publication_run_id):
            raise ManifestError("publication_github_actions_run_id must be a positive decimal string")
        if build_run_id != publication_run_id:
            raise ManifestError("build and publication must belong to the same workflow run")
        build_attempt = _positive_int(data, "build_github_actions_run_attempt")
        publication_attempt = _positive_int(data, "publication_github_actions_run_attempt")

        tag = _string(data, "image_tag")
        if tag != f"sha-{sha}-run-{build_run_id}-{build_attempt}":
            raise ManifestError("image_tag does not match the build revision and attempt")
        archive = _string(data, "image_archive_sha256")
        if not ARCHIVE_RE.fullmatch(archive):
            raise ManifestError("image_archive_sha256 must be 64 lowercase hex characters")

        timestamp = _string(data, "build_timestamp")
        try:
            parsed = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError as exc:
            raise ManifestError("build_timestamp must be UTC RFC 3339 seconds") from exc
        if parsed.year < 2020:
            raise ManifestError("build_timestamp is implausible")

        return cls(
            git_commit_sha=sha,
            image_repository=repository,
            image_tag=tag,
            image_id=image_id,
            image_archive_sha256=archive,
            image_digest=digest,
            image_reference=reference,
            registry_config_digest=config_digest,
            target_architecture=platform,
            build_timestamp=timestamp,
            build_run_id=build_run_id,
            build_run_attempt=build_attempt,
            publication_run_id=publication_run_id,
            publication_run_attempt=publication_attempt,
            smoke_test_result="passed",
        )

    @classmethod
    def from_file(cls, path: Path) -> ReleaseManifest:
        return cls.from_dict(_load_json_object(path, "release manifest"))

    def authorize(self, *, image_repository: str, origin: TrustedOrigin) -> None:
        if self.image_repository != image_repository:
            raise ManifestError("manifest uses an unauthorized image repository")
        expected_github_repository = image_repository.removeprefix("ghcr.io/")
        if image_repository.startswith("ghcr.io/"):
            if origin.github_repository != expected_github_repository:
                raise ManifestError("trusted origin repository does not own the image repository")
        elif origin.github_repository != image_repository:
            raise ManifestError("trusted origin repository does not match the local registry repository")
        if self.git_commit_sha != origin.head_sha:
            raise ManifestError("manifest revision does not match the trusted publishing run")
        if self.publication_run_id != origin.run_id:
            raise ManifestError("manifest publication run ID does not match its trusted origin")
        if self.publication_run_attempt != origin.run_attempt:
            raise ManifestError("manifest publication attempt does not match its trusted origin")


def validate_release(
    manifest_path: Path,
    origin_path: Path,
    *,
    image_repository: str,
    rehearsal: bool = False,
) -> tuple[ReleaseManifest, TrustedOrigin]:
    if rehearsal and not LOOPBACK_REPOSITORY_RE.fullmatch(image_repository):
        raise ManifestError("a rehearsal release must come from a registry on this host (localhost)")
    manifest = ReleaseManifest.from_file(manifest_path)
    origin = TrustedOrigin.from_file(origin_path, rehearsal=rehearsal)
    manifest.authorize(image_repository=image_repository, origin=origin)
    return manifest, origin
