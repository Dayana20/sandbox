"""Controlled local-registry demonstration of the Stage 1B deployment path."""

from __future__ import annotations

import argparse
import json
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Sequence

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.deploy_release import DeploymentConfig, deploy_release, finalize_release


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        check=check,
        timeout=180,
    )


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def image_inspect(reference: str) -> dict[str, Any]:
    value: Any = json.loads(docker("image", "inspect", reference).stdout)
    if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], dict):
        raise RuntimeError("Docker returned an invalid image inspection")
    return value[0]


def object_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def wait_for_registry(port: int) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/v2/", timeout=2):
                return
        except OSError:
            time.sleep(0.5)
    raise RuntimeError("disposable registry did not become ready")


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def cleanup(names: Sequence[str], images: Sequence[str]) -> None:
    for name in names:
        docker("container", "rm", "--force", name, check=False)
    for image in images:
        docker("image", "rm", image, check=False)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-local-demo", action="store_true")
    parser.add_argument("--source-image", default="document-storage-api:stage1b-local")
    parser.add_argument("--legacy-image", default="document-storage-api:stage1a2-local")
    return parser.parse_args()


def main() -> int:
    # Superseded in Stage 1F: this builds a single-service release, which the
    # script no longer deploys. tests/stack/host/run.sh rehearses the releases
    # of the API and agent against real Docker, PostgreSQL and a registry.
    print("superseded by tests/stack/host/run.sh; see docs/HW3-M2-RELEASE-ENGINEERING.md")
    return 2
    args = parse_args()
    if not args.confirm_local_demo:
        raise SystemExit("refusing to start containers without --confirm-local-demo")

    suffix = uuid.uuid4().hex[:10]
    registry_name = f"docstore-registry-{suffix}"
    container_name = f"docstore-digest-demo-{suffix}"
    project_name = f"docstore-demo-{suffix}"
    legacy_project_name = f"docstore-legacy-{suffix}"
    registry_port = free_port()
    application_port = free_port()
    repository = f"127.0.0.1:{registry_port}/document-storage"
    tagged_image = f"{repository}:demo-{suffix}"
    digest_reference = ""
    created_containers = [container_name, registry_name]
    created_images = [tagged_image]

    source = image_inspect(args.source_image)
    image_id = source.get("Id")
    architecture = source.get("Architecture")
    config = object_dict(source.get("Config"))
    labels = object_dict(config.get("Labels"))
    revision = labels.get("org.opencontainers.image.revision")
    if not isinstance(image_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise RuntimeError("source image has no valid configuration ID")
    if architecture != "amd64" or not isinstance(revision, str) or not re.fullmatch(
        r"[0-9a-f]{40}", revision
    ):
        raise RuntimeError("source image lacks the expected amd64 revision metadata")

    try:
        docker(
            "run",
            "--detach",
            "--rm",
            "--name",
            registry_name,
            "--publish",
            f"127.0.0.1:{registry_port}:5000",
            "registry:2",
        )
        wait_for_registry(registry_port)
        docker("tag", args.source_image, tagged_image)
        pushed = docker("push", tagged_image)
        match = re.search(r"digest: (sha256:[0-9a-f]{64})", pushed.stdout + pushed.stderr)
        if match is None:
            raise RuntimeError("local registry did not report an immutable digest")
        digest = match.group(1)
        digest_reference = f"{repository}@{digest}"
        created_images.append(digest_reference)

        with tempfile.TemporaryDirectory(prefix="docstore-digest-demo-") as folder:
            root = Path(folder)
            manifest_path = root / "release-manifest.json"
            origin_path = root / "trusted-origin.json"
            runtime_path = root / "runtime.env"
            secrets_dir = root / "secrets"
            state_dir = root / "state"
            secrets_dir.mkdir()
            state_dir.mkdir()
            runtime_path.write_text(
                "DROPBOX_ACCESS_TOKEN=synthetic-local-demo-only\n"
                "CALENDAR_IMPL=fake\n"
                "TRACKER_IMPL=fake\n",
                encoding="utf-8",
            )
            runtime_path.chmod(0o600)

            legacy_compose = root / "legacy-compose.yaml"
            legacy_compose.write_text(
                "services:\n"
                "  api:\n"
                f"    image: {json.dumps(args.legacy_image)}\n"
                f"    container_name: {json.dumps(container_name)}\n"
                "    user: \"10001:10001\"\n"
                f"    env_file: [{json.dumps(str(runtime_path))}]\n"
                f"    ports: [{json.dumps(f'127.0.0.1:{application_port}:8000')}]\n"
                f"    volumes: [{json.dumps(f'{secrets_dir}:/app/secrets:ro')}]\n",
                encoding="utf-8",
            )
            docker(
                "compose",
                "--project-name",
                legacy_project_name,
                "--file",
                str(legacy_compose),
                "up",
                "--detach",
                "--no-build",
            )

            run_id = "900000001"
            attempt = 1
            manifest = {
                "schema_version": 1,
                "git_commit_sha": revision,
                "image_repository": repository,
                "image_tag": f"sha-{revision}-run-{run_id}-{attempt}",
                "image_id": image_id,
                "image_archive_sha256": "d" * 64,
                "image_digest": digest,
                "image_reference": digest_reference,
                "registry_config_digest": image_id,
                "target_architecture": "linux/amd64",
                "build_timestamp": "2026-11-29T12:00:00Z",
                "build_github_actions_run_id": run_id,
                "build_github_actions_run_attempt": attempt,
                "publication_github_actions_run_id": run_id,
                "publication_github_actions_run_attempt": attempt,
                "smoke_test_result": "passed",
            }
            origin = {
                "schema_version": 1,
                "github_repository": repository,
                "workflow_path": ".github/workflows/publish-image.yml",
                "event": "workflow_dispatch",
                "conclusion": "success",
                "head_branch": "hw3-milestone2",
                "head_sha": revision,
                "github_actions_run_id": run_id,
                "github_actions_run_attempt": attempt,
                "artifact_name": f"release-manifest-{revision}-{run_id}-{attempt}",
            }
            write_json(manifest_path, manifest)
            write_json(origin_path, origin)

            deployment = DeploymentConfig(
                manifest_path=manifest_path,
                origin_path=origin_path,
                compose_path=Path(__file__).parent.parent / "compose.production.yaml",
                runtime_env_path=runtime_path,
                secrets_dir=secrets_dir,
                state_dir=state_dir,
                authorized_repository=repository,
                deployment_id=f"local-{suffix}",
                project_name=project_name,
                legacy_project_name=legacy_project_name,
                container_name=container_name,
                host_port=application_port,
                readiness_timeout=45,
                command_timeout=180,
                min_free_disk_mb=1,
                min_available_memory_mb=1,
                allow_unknown_memory=True,
                docker_storage_path=state_dir,
            )
            host_outcome = deploy_release(deployment)
            legacy_state = json.loads(
                (state_dir / "known-good.json").read_text(encoding="utf-8")
            )
            legacy_backup = legacy_state["local_backup_tag"]
            created_images.append(legacy_backup)
            final_outcome = finalize_release(deployment)
            current = json.loads((state_dir / "current.json").read_text(encoding="utf-8"))
            print(
                json.dumps(
                    {
                        "application_port": application_port,
                        "digest_reference": digest_reference,
                        "host_result": host_outcome["result"],
                        "final_result": final_outcome["result"],
                        "legacy_compose_project": legacy_project_name,
                        "legacy_image_id": legacy_state["image_id"],
                        "legacy_backup_tag": legacy_backup,
                        "running_image_id": current["running"]["image_id"],
                        "revision": current["git_commit_sha"],
                    },
                    indent=2,
                    sort_keys=True,
                )
            )
    finally:
        cleanup(created_containers, created_images)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
