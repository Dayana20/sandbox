"""Write the evidence for a manual rehearsal release from what the host holds.

An official release's manifest comes from the publishing workflow. This one is
for an image built by hand, copied to the host and pushed to a registry on that
host. Its origin says `manual_rehearsal`, and the deployment script accepts it
only with --rehearsal and only for a localhost registry. Nothing here claims a
GitHub run: the run fields carry a local build number.

The smoke result in the manifest is read from a receipt that the smoke test itself wrote (image id, commit, result,
time); it is never assumed. With no receipt, a receipt for another image or commit, or a result other than "passed"
(including "failed" and "not_run"), nothing is written. A deliberately broken fixture therefore cannot be registered.

Run it on the host, after pushing the loaded image:

    python3 -m scripts.rehearsal_manifest \\
        --reference localhost:5000/rehearsal/document-storage@sha256:<digest> \\
        --tested-image-id sha256:<ID the smoke test passed on> \\
        --smoke-report <receipt written by the smoke test> \\
        --archive image.tar --commit <full SHA> --branch <branch> \\
        --out <folder> --docker-sudo
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.release_manifest import (
    LOOPBACK_REPOSITORY_RE,
    REHEARSAL_EVENT,
    REHEARSAL_WORKFLOW,
    ManifestError,
    validate_release,
)

MANIFEST_TYPES = (
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
)


def require(condition: object, message: str) -> None:
    if not condition:
        raise ManifestError(message)


def registry_config_digest(repository: str, digest: str) -> str:
    """The configuration digest in the registry's manifest, checked against its own digest."""
    host, name = repository.split("/", 1)
    request = urllib.request.Request(
        f"http://{host}/v2/{name}/manifests/{digest}", headers={"Accept": ", ".join(MANIFEST_TYPES)}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
    require("sha256:" + hashlib.sha256(body).hexdigest() == digest, "the registry returned a different manifest")
    return str(json.loads(body).get("config", {}).get("digest", ""))


def local_image(reference: str, sudo: bool) -> dict[str, Any]:
    command = [*(["sudo", "-n"] if sudo else []), "docker", "image", "inspect", reference]
    done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=60)
    require(done.returncode == 0, "the image is not present on this host")
    return dict(json.loads(done.stdout)[0])


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def smoke_result(report: object, image_id: str, commit: str) -> str:
    """The result a smoke test receipt supports for this image and commit. Only an executed, passed test counts."""
    require(isinstance(report, dict), "no smoke test receipt: a smoke test must be executed on this image first")
    assert isinstance(report, dict)
    require(report.get("image_id") == image_id, "the smoke test receipt is for another image")
    require(report.get("git_commit_sha") == commit, "the smoke test receipt is for another commit")
    result = report.get("result")
    require(result == "passed", f"the smoke test did not pass (receipt says {result!r}); no release evidence is written")
    require(report.get("executed_at"), "the smoke test receipt has no execution time")
    return "passed"


def evidence(
    *, reference: str, image: dict[str, Any], config_digest: str, archive_sha256: str,
    tested_image_id: str, commit: str, branch: str, build_number: str, smoke_report: object = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    repository, _, digest = reference.partition("@")
    require(LOOPBACK_REPOSITORY_RE.fullmatch(repository), "a rehearsal registry must be on this host (localhost)")
    image_id = str(image.get("Id", ""))
    require(
        image_id == config_digest,
        "this Docker daemon's image ID is not the registry's configuration digest, so a release would be "
        "refused (the containerd image store does this; use the classic overlay2 store)",
    )
    require(image_id == tested_image_id, "the image on this host is not the one that was smoke-tested")
    require(reference in (image.get("RepoDigests") or []), "the image does not record this registry digest")
    require(image.get("Architecture") == "amd64", "the image is not linux/amd64")
    labels = (image.get("Config") or {}).get("Labels") or {}
    require(labels.get("org.opencontainers.image.revision") == commit, "the image was not built from this commit")
    built = labels.get("org.opencontainers.image.created", "")
    require(built, "the image has no build time label")
    smoke = smoke_result(smoke_report, image_id, commit)
    manifest = {
        "schema_version": 1,
        "git_commit_sha": commit,
        "image_repository": repository,
        "image_tag": f"sha-{commit}-run-{build_number}-1",
        "image_id": image_id,
        "image_archive_sha256": archive_sha256,
        "image_digest": digest,
        "image_reference": reference,
        "registry_config_digest": config_digest,
        "target_architecture": "linux/amd64",
        "build_timestamp": built,
        "build_github_actions_run_id": build_number,
        "build_github_actions_run_attempt": 1,
        "publication_github_actions_run_id": build_number,
        "publication_github_actions_run_attempt": 1,
        "smoke_test_result": smoke,
    }
    origin = {
        "schema_version": 1,
        "github_repository": repository,
        "workflow_path": REHEARSAL_WORKFLOW,
        "event": REHEARSAL_EVENT,
        "conclusion": "success",
        "head_branch": branch,
        "head_sha": commit,
        "github_actions_run_id": build_number,
        "github_actions_run_attempt": 1,
        "artifact_name": f"release-manifest-{commit}-{build_number}-1",
    }
    return manifest, origin


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("--reference", "--tested-image-id", "--commit", "--branch"):
        parser.add_argument(name, required=True)
    parser.add_argument("--smoke-report", type=Path, required=True, help="the receipt written by the smoke test")
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--build-number", default=datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"))
    parser.add_argument("--docker-sudo", action="store_true")
    args = parser.parse_args(argv)
    repository, _, digest = args.reference.partition("@")
    try:
        require(LOOPBACK_REPOSITORY_RE.fullmatch(repository), "a rehearsal registry must be on this host (localhost)")
        manifest, origin = evidence(
            reference=args.reference,
            image=local_image(args.reference, args.docker_sudo),
            config_digest=registry_config_digest(repository, digest),
            archive_sha256=file_sha256(args.archive),
            tested_image_id=args.tested_image_id,
            commit=args.commit,
            smoke_report=json.loads(args.smoke_report.read_text(encoding="utf-8")),
            branch=args.branch,
            build_number=args.build_number,
        )
        args.out.mkdir(parents=True, exist_ok=True)
        paths = args.out / "release-manifest.json", args.out / "trusted-origin.json"
        for path, document in zip(paths, (manifest, origin)):
            path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        validate_release(*paths, image_repository=repository, rehearsal=True)
    except (ManifestError, OSError, ValueError) as exc:
        print(f"rehearsal evidence refused: {exc}", file=sys.stderr)
        return 1
    print(f"rehearsal evidence written: {manifest['image_reference']} image {manifest['image_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
