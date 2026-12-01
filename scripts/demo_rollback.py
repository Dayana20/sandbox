"""Disposable Stage 1C registry and legacy rollback demonstration."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.deploy_release import (
    DeploymentConfig,
    DeploymentError,
    deploy_release,
    finalize_release,
    wait_for_readiness,
)


ROOT = Path(__file__).resolve().parent.parent


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        check=check,
        timeout=240,
    )


def free_port() -> int:
    import socket

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def inspect_image(reference: str) -> dict[str, Any]:
    value: Any = json.loads(docker("image", "inspect", reference).stdout)
    if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], dict):
        raise RuntimeError("Docker returned invalid image inspection data")
    return value[0]


def wait_registry(port: int) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/v2/", timeout=2):
                return
        except OSError:
            time.sleep(0.25)
    raise RuntimeError("disposable registry did not become ready")


def push_image(source: str, tagged: str) -> tuple[str, str, str]:
    inspected = inspect_image(source)
    image_id = inspected.get("Id")
    architecture = inspected.get("Architecture")
    config_value = inspected.get("Config")
    config: dict[str, Any] = config_value if isinstance(config_value, dict) else {}
    labels_value = config.get("Labels")
    labels: dict[str, Any] = labels_value if isinstance(labels_value, dict) else {}
    revision = labels.get("org.opencontainers.image.revision")
    if architecture != "amd64":
        raise RuntimeError(f"{source} is not an amd64 image")
    if not isinstance(image_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise RuntimeError(f"{source} has no valid image configuration ID")
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise RuntimeError(f"{source} has no valid OCI revision label")
    docker("tag", source, tagged)
    pushed = docker("push", tagged)
    match = re.search(r"digest: (sha256:[0-9a-f]{64})", pushed.stdout + pushed.stderr)
    if match is None:
        raise RuntimeError("registry push did not report an immutable digest")
    return image_id, revision, match.group(1)


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_release(
    folder: Path,
    *,
    repository: str,
    image_id: str,
    revision: str,
    digest: str,
    run_id: str,
) -> tuple[Path, Path]:
    folder.mkdir(parents=True)
    attempt = 1
    manifest = {
        "schema_version": 1,
        "git_commit_sha": revision,
        "image_repository": repository,
        "image_tag": f"sha-{revision}-run-{run_id}-{attempt}",
        "image_id": image_id,
        "image_archive_sha256": "d" * 64,
        "image_digest": digest,
        "image_reference": f"{repository}@{digest}",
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
    manifest_path = folder / "release-manifest.json"
    origin_path = folder / "trusted-origin.json"
    write_json(manifest_path, manifest)
    write_json(origin_path, origin)
    return manifest_path, origin_path


def config(
    root: Path,
    *,
    release: tuple[Path, Path],
    repository: str,
    deployment_id: str,
    project: str,
    legacy_project: str,
    container: str,
    port: int,
    state: Path,
) -> DeploymentConfig:
    return DeploymentConfig(
        manifest_path=release[0],
        origin_path=release[1],
        compose_path=ROOT / "compose.production.yaml",
        runtime_env_path=root / "runtime.env",
        secrets_dir=root / "secrets",
        state_dir=state,
        authorized_repository=repository,
        deployment_id=deployment_id,
        project_name=project,
        legacy_project_name=legacy_project,
        container_name=container,
        host_port=port,
        readiness_timeout=45,
        command_timeout=180,
        min_free_disk_mb=1,
        min_available_memory_mb=1,
        allow_unknown_memory=True,
        docker_storage_path=state,
    )


def registry_reachable(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/v2/", timeout=2):
            return True
    except OSError:
        return False


def failure_after_ready(
    fail_on_call: int, registry: str, registry_port: int
) -> Callable[[int, int], None]:
    """Fail the candidate and take the registry away before rollback starts."""
    calls = 0

    def readiness(port: int, timeout: int) -> None:
        nonlocal calls
        calls += 1
        wait_for_readiness(port, timeout)
        if calls == fail_on_call:
            docker("container", "stop", registry)
            if registry_reachable(registry_port):
                raise RuntimeError("disposable registry is still reachable")
            raise DeploymentError("deterministic Stage 1C demonstration failure")

    return readiness


def verify_running(container: str, expected_id: str, port: int) -> dict[str, Any]:
    value: Any = json.loads(docker("container", "inspect", container).stdout)[0]
    if value.get("Image") != expected_id:
        raise RuntimeError("restored container is not using the exact expected image ID")
    wait_for_readiness(port, 30)
    return {
        "container_id": value.get("Id"),
        "image_id": value.get("Image"),
        "root_and_health": "passed",
    }


def main() -> int:
    # Superseded in Stage 1F: this builds a single-service release, which the
    # script no longer deploys. tests/stack/host/run.sh rehearses the releases
    # of the API and agent against real Docker, PostgreSQL and a registry.
    print("superseded by tests/stack/host/run.sh; see docs/HW3-M2-RELEASE-ENGINEERING.md")
    return 2
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-local-demo", action="store_true")
    parser.add_argument("--release-a-image", default="document-storage-api:stage1a2-local")
    parser.add_argument("--release-b-image", default="document-storage-api:stage1b-local")
    args = parser.parse_args()
    if not args.confirm_local_demo:
        raise SystemExit("refusing to start disposable containers without --confirm-local-demo")

    suffix = uuid.uuid4().hex[:10]
    registry = f"docstore-stage1c-registry-{suffix}"
    registry_port = free_port()
    repository = f"127.0.0.1:{registry_port}/document-storage"
    tag_a = f"{repository}:release-a-{suffix}"
    tag_b = f"{repository}:release-b-{suffix}"
    containers = [registry]
    images = [tag_a, tag_b]
    evidence: dict[str, Any] = {"schema_version": 1, "demo_id": suffix}
    try:
        docker(
            "run",
            "--detach",
            "--name",
            registry,
            "--publish",
            f"127.0.0.1:{registry_port}:5000",
            "registry:2",
        )
        wait_registry(registry_port)
        a_id, a_revision, a_digest = push_image(args.release_a_image, tag_a)
        b_id, b_revision, b_digest = push_image(args.release_b_image, tag_b)
        images.extend([f"{repository}@{a_digest}", f"{repository}@{b_digest}"])
        if a_id == b_id:
            raise RuntimeError("release A and B must have different image configuration IDs")

        with tempfile.TemporaryDirectory(prefix="docstore-stage1c-demo-") as folder:
            root = Path(folder)
            (root / "secrets").mkdir()
            (root / "runtime.env").write_text(
                "DROPBOX_ACCESS_TOKEN=synthetic-local-demo-only\n"
                "CALENDAR_IMPL=fake\nTRACKER_IMPL=fake\n",
                encoding="utf-8",
            )
            (root / "runtime.env").chmod(0o600)
            release_a = write_release(
                root / "release-a",
                repository=repository,
                image_id=a_id,
                revision=a_revision,
                digest=a_digest,
                run_id="900000101",
            )
            release_b = write_release(
                root / "release-b",
                repository=repository,
                image_id=b_id,
                revision=b_revision,
                digest=b_digest,
                run_id="900000102",
            )

            registry_container = f"docstore-stage1c-registry-app-{suffix}"
            containers.append(registry_container)
            registry_state = root / "registry-state"
            registry_state.mkdir()
            registry_port_app = free_port()
            a_config = config(
                root,
                release=release_a,
                repository=repository,
                deployment_id=f"registry-a-{suffix}",
                project=f"stage1c-registry-{suffix}",
                legacy_project=f"unused-{suffix}",
                container=registry_container,
                port=registry_port_app,
                state=registry_state,
            )
            deploy_release(a_config)
            finalize_release(a_config)
            b_config = config(
                root,
                release=release_b,
                repository=repository,
                deployment_id=f"registry-b-{suffix}",
                project=a_config.project_name,
                legacy_project=a_config.legacy_project_name,
                container=registry_container,
                port=registry_port_app,
                state=registry_state,
            )
            registry_outcome = deploy_release(
                b_config, readiness=failure_after_ready(1, registry, registry_port)
            )
            registry_running = verify_running(registry_container, a_id, registry_port_app)
            registry_final = finalize_release(b_config)
            evidence["registry_rollback"] = {
                "release_a_reference": f"{repository}@{a_digest}",
                "release_a_image_id": a_id,
                "release_b_reference": f"{repository}@{b_digest}",
                "release_b_image_id": b_id,
                "candidate_result": registry_outcome["result"],
                "rollback_result": registry_final["rollback_result"],
                "registry_stopped_during_rollback": not registry_reachable(registry_port),
                "rollback_image_source": registry_outcome["rollback_image_source"],
                "host_recovery_duration_seconds": registry_outcome[
                    "host_recovery_duration_seconds"
                ],
                "running": registry_running,
            }

            # The legacy scenario needs the registry again to pull release B.
            docker("container", "start", registry)
            wait_registry(registry_port)

            legacy_container = f"docstore-stage1c-legacy-app-{suffix}"
            containers.append(legacy_container)
            legacy_project = f"stage1c-legacy-{suffix}"
            legacy_port = free_port()
            legacy_compose = root / "legacy-compose.yaml"
            secrets_mount = f"{root / 'secrets'}:/app/secrets:ro"
            legacy_compose.write_text(
                "services:\n  api:\n"
                f"    image: {json.dumps(args.release_a_image)}\n"
                f"    container_name: {json.dumps(legacy_container)}\n"
                "    user: \"10001:10001\"\n"
                f"    env_file: [{json.dumps(str(root / 'runtime.env'))}]\n"
                f"    ports: [{json.dumps(f'127.0.0.1:{legacy_port}:8000')}]\n"
                f"    volumes: [{json.dumps(secrets_mount)}]\n",
                encoding="utf-8",
            )
            docker(
                "compose",
                "--project-name",
                legacy_project,
                "--file",
                str(legacy_compose),
                "up",
                "--detach",
                "--no-build",
            )
            legacy_state = root / "legacy-state"
            legacy_state.mkdir()
            legacy_config = config(
                root,
                release=release_b,
                repository=repository,
                deployment_id=f"legacy-b-{suffix}",
                project=f"stage1c-production-{suffix}",
                legacy_project=legacy_project,
                container=legacy_container,
                port=legacy_port,
                state=legacy_state,
            )
            legacy_outcome = deploy_release(
                legacy_config, readiness=failure_after_ready(2, registry, registry_port)
            )
            legacy_running = verify_running(legacy_container, a_id, legacy_port)
            legacy_final = finalize_release(legacy_config)
            baseline = json.loads((legacy_state / "known-good.json").read_text())
            evidence["legacy_rollback"] = {
                "legacy_image_id": a_id,
                "backup_tag": baseline["local_backup_tag"],
                "candidate_reference": f"{repository}@{b_digest}",
                "candidate_result": legacy_outcome["result"],
                "rollback_result": legacy_final["rollback_result"],
                "registry_stopped_during_rollback": not registry_reachable(registry_port),
                "rollback_image_source": legacy_outcome["rollback_image_source"],
                "host_recovery_duration_seconds": legacy_outcome[
                    "host_recovery_duration_seconds"
                ],
                "baseline_verification": baseline["baseline_verification"],
                "running": legacy_running,
            }
            images.append(str(baseline["local_backup_tag"]))
            evidence["cleanup_scope"] = {
                "containers": containers,
                "temporary_directory_removed": True,
            }
            print(json.dumps(evidence, indent=2, sort_keys=True))
    finally:
        for container in reversed(containers):
            docker("container", "rm", "--force", container, check=False)
        for image in reversed(images):
            docker("image", "rm", image, check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
