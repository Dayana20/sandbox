"""Deploy one verified API image by digest without rebuilding it."""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Protocol, Sequence

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.release_manifest import ManifestError, ReleaseManifest, validate_release


class DeploymentError(RuntimeError):
    """A safe deployment precondition or verification failed."""


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


class Runner(Protocol):
    def run(
        self,
        args: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        input_text: str | None = None,
        timeout: int = 60,
        check: bool = True,
        redact: bool = True,
    ) -> CommandResult: ...


class CommandRunner:
    def __init__(self) -> None:
        self._secrets: list[str] = []

    def add_secret(self, secret: str) -> None:
        if secret and len(secret) >= 4:
            self._secrets.append(secret)

    def _redact(self, value: str) -> str:
        for secret in sorted(self._secrets, key=len, reverse=True):
            value = value.replace(secret, "[REDACTED]")
        return value

    def run(
        self,
        args: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        input_text: str | None = None,
        timeout: int = 60,
        check: bool = True,
        redact: bool = True,
    ) -> CommandResult:
        try:
            done = subprocess.run(
                list(args),
                capture_output=True,
                text=True,
                input=input_text,
                env=dict(env) if env is not None else None,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DeploymentError(f"command could not complete: {args[0]}") from exc
        # redact=False is only for output that is compared in memory and then
        # discarded. It is ignored with check=True, so it cannot reach errors.
        keep = not redact and not check
        result = CommandResult(
            done.returncode,
            done.stdout if keep else self._redact(done.stdout),
            done.stderr if keep else self._redact(done.stderr),
        )
        if check and result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            if detail:
                detail = f": {detail[-1000:]}"
            raise DeploymentError(f"command failed: {args[0]}{detail}")
        return result


@dataclass(frozen=True)
class DeploymentConfig:
    manifest_path: Path
    origin_path: Path
    compose_path: Path
    runtime_env_path: Path
    secrets_dir: Path
    state_dir: Path
    authorized_repository: str
    deployment_id: str
    project_name: str = "document-storage-production"
    legacy_project_name: str = "sandbox"
    service_name: str = "api"
    container_name: str = "document-storage-api"
    host_port: int = 8000
    readiness_timeout: int = 90
    command_timeout: int = 120
    min_free_disk_mb: int = 512
    min_available_memory_mb: int = 128
    docker_sudo: bool = False
    registry_auth: tuple[str, str] | None = None
    allow_unknown_memory: bool = False
    docker_storage_path: Path | None = None


DEPLOYMENT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
NO_SUCH_CONTAINER_RE = re.compile(r"(?:No such (?:object|container):?\s+)(\S+)", re.I)
NO_SUCH_IMAGE_RE = re.compile(r"No such (?:image|object)", re.I)
FINGERPRINT_KEY_NAME = "compatibility.key"
EXTERNAL_CHECK_KINDS = {"public_https", "gateway_enforcement", "public_port_exposure"}
ROLLBACK_FAILED_STATES = {"rollback_failed", "manual_recovery_required"}
ROLLBACK_PENDING_STATES = {
    "rollback_host_verified_pending_external_checks",
    "rollback_finalization_in_progress",
}
CREDENTIAL_KEYS = {
    "DROPBOX_ACCESS_TOKEN",
    "DROPBOX_REFRESH_TOKEN",
    "DROPBOX_APP_KEY",
    "DROPBOX_APP_SECRET",
    "TRELLO_API_KEY",
    "TRELLO_TOKEN",
}
FAILURE_KINDS = {
    "public_https",
    "gateway_enforcement",
    "public_port_exposure",
    "finalization",
    "workflow_interrupted",
    "cancelled",
}


class DeploymentLock:
    """A process-scoped OS file lock; crashes release it automatically."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle: Any = None

    def __enter__(self) -> DeploymentLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        try:
            handle.seek(0)
            if handle.read(1) == b"":
                handle.seek(0)
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(  # type: ignore[attr-defined,unused-ignore]
                    handle.fileno(), msvcrt.LK_NBLCK, 1  # type: ignore[attr-defined,unused-ignore]
                )
            else:
                import fcntl

                fcntl.flock(  # type: ignore[attr-defined]
                    handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB  # type: ignore[attr-defined]
                )
        except (OSError, BlockingIOError) as exc:
            handle.close()
            raise DeploymentError(f"deployment lock is already held: {self.path}") from exc
        self._handle = handle
        return self

    def __exit__(self, *_args: object) -> None:
        if self._handle is None:
            return
        handle = self._handle
        self._handle = None
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(  # type: ignore[attr-defined,unused-ignore]
                    handle.fileno(), msvcrt.LK_UNLCK, 1  # type: ignore[attr-defined,unused-ignore]
                )
            else:
                import fcntl

                fcntl.flock(  # type: ignore[attr-defined]
                    handle.fileno(), fcntl.LOCK_UN  # type: ignore[attr-defined]
                )
        finally:
            handle.close()


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_json_atomic(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    )
    temporary = Path(handle.name)
    try:
        with handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        if os.name == "posix":
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


def write_text_atomic(path: Path, value: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    )
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(mode)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json_object(path: Path, description: str) -> dict[str, Any]:
    try:
        value: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DeploymentError(f"cannot read {description}") from exc
    if not isinstance(value, dict):
        raise DeploymentError(f"{description} is not a JSON object")
    return value


def parse_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        raise DeploymentError("runtime environment file is missing")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise DeploymentError("runtime environment file must not be group/world accessible")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise DeploymentError("runtime environment file is unreadable") from exc
    values: dict[str, str] = {}
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise DeploymentError(f"runtime environment has malformed line {number}")
        key, value = line.split("=", 1)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise DeploymentError(f"runtime environment has invalid key on line {number}")
        values[key] = value.strip().strip('"').strip("'")
    return values


def validate_runtime(config: DeploymentConfig) -> dict[str, str]:
    values = parse_env_file(config.runtime_env_path)
    access_token = values.get("DROPBOX_ACCESS_TOKEN")
    refresh = all(
        values.get(name)
        for name in ("DROPBOX_REFRESH_TOKEN", "DROPBOX_APP_KEY", "DROPBOX_APP_SECRET")
    )
    if not access_token and not refresh:
        raise DeploymentError("runtime environment has no complete Dropbox credential set")
    calendar = values.get("CALENDAR_IMPL", "fake")
    tracker = values.get("TRACKER_IMPL", "fake")
    if calendar not in {"fake", "team5"}:
        raise DeploymentError("runtime environment selects an unsupported calendar implementation")
    if tracker not in {"fake", "team4"}:
        raise DeploymentError("runtime environment selects an unsupported tracker implementation")
    if not config.secrets_dir.is_dir():
        raise DeploymentError("runtime secrets directory is missing")
    if calendar == "team5":
        container_path = values.get("TEAM5_TOKEN_FILE", "")
        prefix = "/app/secrets/"
        if not container_path.startswith(prefix):
            raise DeploymentError("TEAM5_TOKEN_FILE must be inside /app/secrets")
        relative = Path(container_path.removeprefix(prefix))
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise DeploymentError("TEAM5_TOKEN_FILE is malformed")
        token = config.secrets_dir.joinpath(*relative.parts)
        if not token.is_file() or token.stat().st_size == 0:
            raise DeploymentError("Google Calendar token file is missing or empty")
        if os.name == "posix" and token.stat().st_mode & 0o077:
            raise DeploymentError("Google Calendar token must not be group/world accessible")
    if tracker == "team4":
        missing = [name for name in ("TRELLO_API_KEY", "TRELLO_TOKEN", "TRELLO_LIST_ID") if not values.get(name)]
        if missing:
            raise DeploymentError("runtime environment has incomplete Trello configuration")
    return values


def available_memory_bytes() -> int | None:
    path = Path("/proc/meminfo")
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) * 1024
    return None


def validate_host_resources(config: DeploymentConfig) -> None:
    if shutil.disk_usage(config.state_dir).free < config.min_free_disk_mb * 1024 * 1024:
        raise DeploymentError("release-state filesystem has insufficient free disk space")
    memory = available_memory_bytes()
    if memory is None:
        if not config.allow_unknown_memory:
            raise DeploymentError("host available memory could not be determined")
    elif memory < config.min_available_memory_mb * 1024 * 1024:
        raise DeploymentError("host has insufficient available memory")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(128 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise DeploymentError("required compatibility file is unreadable") from exc
    return digest.hexdigest()


def load_fingerprint_key(config: DeploymentConfig) -> bytes:
    """Return the host-only HMAC key, which is never collected as evidence."""
    path = config.state_dir / FINGERPRINT_KEY_NAME
    if not path.exists():
        write_text_atomic(path, secrets.token_hex(32) + "\n")
    try:
        key = bytes.fromhex(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError) as exc:
        raise DeploymentError("compatibility fingerprint key is unreadable") from exc
    if len(key) != 32:
        raise DeploymentError("compatibility fingerprint key is malformed")
    return key


def runtime_fingerprint(config: DeploymentConfig, runtime: Mapping[str, str]) -> str:
    """Keyed digest over runtime values and referenced secret files.

    Comment and blank-line edits are ignored. Any other change to the file,
    including quoting or order, counts as a different configuration.
    """
    try:
        text = config.runtime_env_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise DeploymentError("runtime environment file is unreadable") from exc
    stripped = (line.strip() for line in text.splitlines())
    referenced: dict[str, str] = {}
    for value in runtime.values():
        if not value.startswith("/app/secrets/"):
            continue
        relative = Path(value.removeprefix("/app/secrets/"))
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise DeploymentError("runtime secret file reference is malformed")
        referenced[value] = sha256_file(config.secrets_dir.joinpath(*relative.parts))
    canonical = json.dumps(
        {
            "environment": [line for line in stripped if line and not line.startswith("#")],
            "secret_files": referenced,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    digest = hmac.new(load_fingerprint_key(config), canonical, hashlib.sha256)
    return "hmac-sha256:" + digest.hexdigest()


def compatibility_record(
    config: DeploymentConfig, runtime: Mapping[str, str]
) -> dict[str, Any]:
    """Record non-secret controls required to run either release safely."""
    record: dict[str, Any] = {
        "schema_version": 2,
        "compose_contract_version": 1,
        "compose_file_sha256": sha256_file(config.compose_path),
        "runtime_environment_path": str(config.runtime_env_path.resolve()),
        "runtime_variable_names": sorted(runtime),
        "runtime_configuration_fingerprint": runtime_fingerprint(config, runtime),
        "calendar_implementation": runtime.get("CALENDAR_IMPL", "fake"),
        "tracker_implementation": runtime.get("TRACKER_IMPL", "fake"),
        "secrets_directory": str(config.secrets_dir.resolve()),
        "project_name": config.project_name,
        "service_name": config.service_name,
        "container_name": config.container_name,
        "host_port": config.host_port,
        "container_port": 8000,
        "container_user": "10001:10001",
        "target_platform": "linux/amd64",
        "database_schema_version": None,
        "migration_version": None,
        "services": ["api"],
    }
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    record["compatibility_id"] = "sha256:" + hashlib.sha256(canonical).hexdigest()
    return record


def verify_rollback_compatibility(
    target: Mapping[str, Any], current: Mapping[str, Any]
) -> None:
    recorded = target.get("compatibility")
    if not isinstance(recorded, dict):
        raise DeploymentError("known-good release has no rollback compatibility evidence")
    for record in (recorded, current):
        for key in ("database_schema_version", "migration_version"):
            if key not in record or record[key] is not None:
                raise DeploymentError(
                    "database schema-changing releases are outside the supported rollback scope"
                )
    if not recorded.get("runtime_configuration_fingerprint"):
        raise DeploymentError("known-good release has no runtime configuration value evidence")
    differing = sorted(
        key
        for key in set(recorded) | set(current)
        if key != "compatibility_id" and recorded.get(key) != current.get(key)
    )
    if differing or recorded.get("compatibility_id") != current.get("compatibility_id"):
        detail = ", ".join(differing) or "compatibility_id"
        raise DeploymentError(
            "known-good release is incompatible with current runtime configuration "
            f"(differs: {detail})"
        )


def environment_map(value: Any) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, list) or not all(
        isinstance(item, str) and "=" in item for item in value
    ):
        raise DeploymentError("Docker returned an invalid environment listing")
    return dict(item.split("=", 1) for item in value)


def validate_compose_source(path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise DeploymentError("production Compose file is unreadable") from exc
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    if re.search(r"^\s*build\s*:", code, re.MULTILINE):
        raise DeploymentError("production Compose must not contain a build configuration")
    required = ("${DOCSTORE_IMAGE:?", "pull_policy: never", 'user: "10001:10001"', "read_only: true")
    if any(item not in text for item in required):
        raise DeploymentError("production Compose is missing a required safety control")


def read_registry_auth_stdin() -> tuple[str, str]:
    raw = sys.stdin.read(16 * 1024 + 1)
    if len(raw) > 16 * 1024:
        raise DeploymentError("registry authentication input is too large")
    try:
        value: Any = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DeploymentError("registry authentication input is malformed") from exc
    if not isinstance(value, dict) or set(value) != {"username", "token"}:
        raise DeploymentError("registry authentication input has invalid fields")
    username, token = value.get("username"), value.get("token")
    if not isinstance(username, str) or not username or "\n" in username:
        raise DeploymentError("registry username is invalid")
    if not isinstance(token, str) or len(token) < 8 or "\n" in token:
        raise DeploymentError("registry token is invalid")
    return username, token


@contextmanager
def isolated_docker_config(repository: str, auth: tuple[str, str] | None, runner: Runner) -> Iterator[Path]:
    registry = repository.split("/", 1)[0]
    with tempfile.TemporaryDirectory(prefix="docstore-docker-config-") as folder:
        root = Path(folder)
        root.chmod(0o700)
        config: dict[str, Any] = {"auths": {}}
        if auth is not None:
            username, token = auth
            encoded = base64.b64encode(f"{username}:{token}".encode()).decode()
            config["auths"][registry] = {"auth": encoded}
            if isinstance(runner, CommandRunner):
                for secret in (username, token, encoded):
                    runner.add_secret(secret)
        target = root / "config.json"
        target.write_text(json.dumps(config), encoding="utf-8")
        target.chmod(0o600)
        yield root


class Docker:
    def __init__(self, runner: Runner, config_dir: Path, *, sudo: bool, timeout: int) -> None:
        self.runner = runner
        self.config_dir = config_dir
        self.prefix = ["sudo", "-n", "docker"] if sudo else ["docker"]
        self.timeout = timeout

    def run(
        self,
        *args: str,
        env: Mapping[str, str] | None = None,
        check: bool = True,
        redact: bool = True,
    ) -> CommandResult:
        command = [*self.prefix, "--config", str(self.config_dir), *args]
        return self.runner.run(
            command, env=env, timeout=self.timeout, check=check, redact=redact
        )


def docker_json(result: CommandResult, description: str) -> dict[str, Any]:
    try:
        value: Any = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise DeploymentError(f"Docker returned invalid {description}") from exc
    if isinstance(value, list):
        if len(value) != 1 or not isinstance(value[0], dict):
            raise DeploymentError(f"Docker returned invalid {description}")
        value = value[0]
    if not isinstance(value, dict):
        raise DeploymentError(f"Docker returned invalid {description}")
    return value


def object_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def capture_container(docker: Docker, name: str) -> dict[str, Any]:
    result = docker.run("container", "inspect", name, check=False)
    if result.returncode != 0:
        match = NO_SUCH_CONTAINER_RE.search(result.stderr + result.stdout)
        if match and match.group(1).rstrip(".") == name:
            return {"present": False}
        raise DeploymentError("cannot establish existing container state")
    data = docker_json(result, "container inspection")
    config = object_dict(data.get("Config"))
    state = object_dict(data.get("State"))
    labels = object_dict(config.get("Labels"))
    ports = object_dict(object_dict(data.get("NetworkSettings")).get("Ports"))
    return {
        "present": True,
        "container_id": data.get("Id"),
        "image_id": data.get("Image"),
        "image_reference": config.get("Image"),
        "revision": labels.get("org.opencontainers.image.revision"),
        "running": state.get("Running") is True,
        "compose_project": labels.get("com.docker.compose.project"),
        "compose_service": labels.get("com.docker.compose.service"),
        "compose_oneoff": labels.get("com.docker.compose.oneoff"),
        "user": config.get("User"),
        "port_bindings": ports.get("8000/tcp"),
    }


def validate_container_ownership(
    config: DeploymentConfig,
    observed: dict[str, Any],
    *,
    require_running: bool = True,
) -> str:
    if not observed.get("present"):
        return "absent"
    if require_running and not observed.get("running"):
        raise DeploymentError("existing application container is not running")
    if observed.get("compose_service") != config.service_name or observed.get("compose_oneoff") == "True":
        raise DeploymentError("existing container has unexpected Compose service ownership")
    project = observed.get("compose_project")
    if project == config.project_name:
        return "production"
    if project == config.legacy_project_name:
        return "legacy"
    raise DeploymentError("existing container has unexpected Compose project ownership")


def verify_image(docker: Docker, manifest: ReleaseManifest) -> None:
    data = docker_json(docker.run("image", "inspect", manifest.image_reference), "image inspection")
    if data.get("Id") != manifest.image_id:
        raise DeploymentError("pulled image configuration ID does not match the manifest")
    digests = data.get("RepoDigests")
    if not isinstance(digests, list) or manifest.image_reference not in digests:
        raise DeploymentError("pulled image does not record the authorized registry digest")
    if data.get("Architecture") != "amd64" or data.get("Os", "linux") != "linux":
        raise DeploymentError("pulled image platform is not linux/amd64")
    image_config = object_dict(data.get("Config"))
    labels = object_dict(image_config.get("Labels"))
    if labels.get("org.opencontainers.image.revision") != manifest.git_commit_sha:
        raise DeploymentError("pulled image revision label does not match the manifest")
    ports = image_config.get("ExposedPorts")
    if not isinstance(ports, dict) or "8000/tcp" not in ports:
        raise DeploymentError("pulled image does not expose the expected application port")
    if str(image_config.get("User", "")).split(":", 1)[0] not in {"10001", "appuser"}:
        raise DeploymentError("pulled image is not configured for the non-root application user")


def docker_storage_free_bytes(
    docker: Docker, configured_path: Path | None
) -> tuple[str, int]:
    info = docker_json(docker.run("info", "--format", "{{json .}}"), "daemon information")
    root = info.get("DockerRootDir")
    if not isinstance(root, str) or not root.startswith("/") or "\n" in root:
        raise DeploymentError("Docker storage filesystem could not be identified")
    storage_path = configured_path or Path(root)
    try:
        free = shutil.disk_usage(storage_path).free
    except OSError as exc:
        raise DeploymentError(
            "Docker storage filesystem is not accessible for capacity checks"
        ) from exc
    return root, free


def validate_docker_storage(
    config: DeploymentConfig, docker: Docker
) -> dict[str, Any]:
    root, free = docker_storage_free_bytes(docker, config.docker_storage_path)
    if free < config.min_free_disk_mb * 1024 * 1024:
        raise DeploymentError("Docker storage filesystem has insufficient free disk space")
    return {
        "docker_root": root,
        "checked_filesystem": str(config.docker_storage_path or Path(root)),
        "free_bytes_before_pull": free,
    }


def write_compose_interpolation(
    config: DeploymentConfig, image_reference: str, path: Path
) -> None:
    values = {
        "DOCSTORE_IMAGE": image_reference,
        "DOCSTORE_ENV_FILE": str(config.runtime_env_path.resolve()),
        "DOCSTORE_SECRETS_DIR": str(config.secrets_dir.resolve()),
        "DOCSTORE_HOST_PORT": str(config.host_port),
        "DOCSTORE_CONTAINER_NAME": config.container_name,
    }
    if any("\n" in value or "\r" in value or "\x00" in value for value in values.values()):
        raise DeploymentError("Compose interpolation value is malformed")
    write_text_atomic(path, "".join(f"{key}={value}\n" for key, value in values.items()))


def compose_args(config: DeploymentConfig, interpolation_path: Path) -> list[str]:
    return [
        "compose", "--project-name", config.project_name, "--file", str(config.compose_path),
        "--env-file", str(interpolation_path),
    ]


def sanitized_compose_process_environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.startswith("DOCSTORE_")}


def validate_rendered_compose(
    config: DeploymentConfig, image_reference: str, result: CommandResult
) -> None:
    try:
        rendered: Any = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise DeploymentError("Docker Compose returned invalid rendered configuration") from exc
    if not isinstance(rendered, dict):
        raise DeploymentError("Docker Compose returned invalid rendered configuration")
    services = object_dict(rendered.get("services"))
    service = object_dict(services.get(config.service_name))
    if not service or "build" in service:
        raise DeploymentError("rendered Compose service is missing or contains a build")
    if service.get("image") != image_reference or service.get("pull_policy") != "never":
        raise DeploymentError("rendered Compose image identity is not immutable")
    if service.get("container_name") != config.container_name or str(service.get("user")) != "10001:10001":
        raise DeploymentError("rendered Compose container identity or user is unsafe")
    ports = service.get("ports")
    expected_port = {
        "mode": "ingress", "target": 8000, "published": str(config.host_port),
        "protocol": "tcp", "host_ip": "127.0.0.1",
    }
    if not isinstance(ports, list) or expected_port not in ports:
        raise DeploymentError("rendered Compose port is not loopback-only")
    volumes = service.get("volumes")
    expected_source = str(config.secrets_dir.resolve())
    if not isinstance(volumes, list) or not any(
        isinstance(item, dict)
        and item.get("type") == "bind"
        and item.get("source") == expected_source
        and item.get("target") == "/app/secrets"
        and item.get("read_only") is True
        for item in volumes
    ):
        raise DeploymentError("rendered Compose secret mount is not read-only")
    if service.get("pids_limit") != 128 or service.get("mem_limit") not in {
        681574400,
        "681574400",
        "650m",
        "650M",
    }:
        raise DeploymentError("rendered Compose resource limits are missing")


def verify_running_target(
    docker: Docker,
    config: DeploymentConfig,
    *,
    image_reference: str,
    image_id: str,
    revision: str | None,
) -> dict[str, Any]:
    data = docker_json(docker.run("container", "inspect", config.container_name), "running container inspection")
    state = object_dict(data.get("State"))
    container_config = object_dict(data.get("Config"))
    labels = object_dict(container_config.get("Labels"))
    ports = object_dict(object_dict(data.get("NetworkSettings")).get("Ports"))
    expected_binding = {"HostIp": "127.0.0.1", "HostPort": str(config.host_port)}
    checks = (
        (state.get("Running") is True, "candidate container is not running"),
        (data.get("Image") == image_id, "running container image ID does not match the tested image"),
        (container_config.get("Image") == image_reference, "running container was not created from the expected image reference"),
        (labels.get("com.docker.compose.project") == config.project_name, "running container has unexpected Compose project ownership"),
        (labels.get("com.docker.compose.service") == config.service_name, "running container has unexpected Compose service ownership"),
        (str(container_config.get("User", "")).split(":", 1)[0] == "10001", "running container is not configured as uid 10001"),
        (ports.get("8000/tcp") == [expected_binding], "application port is not bound only to the expected loopback address"),
    )
    for passed, message in checks:
        if not passed:
            raise DeploymentError(message)
    if revision is not None and labels.get("org.opencontainers.image.revision") != revision:
        raise DeploymentError("running container revision label does not match the release")
    return {
        "container_id": data.get("Id"), "image_id": data.get("Image"),
        "image_reference": container_config.get("Image"),
        "revision": labels.get("org.opencontainers.image.revision"),
        "compose_project": labels.get("com.docker.compose.project"),
        "compose_service": labels.get("com.docker.compose.service"),
        "host_port": config.host_port, "running": True,
    }


def verify_running_container(
    docker: Docker, config: DeploymentConfig, manifest: ReleaseManifest
) -> dict[str, Any]:
    return verify_running_target(
        docker,
        config,
        image_reference=manifest.image_reference,
        image_id=manifest.image_id,
        revision=manifest.git_commit_sha,
    )


def http_json(url: str, timeout: float) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body: Any = json.load(response)
    except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
        raise DeploymentError(f"readiness request failed for {url.rsplit('/', 1)[-1] or 'root'}") from exc
    if not isinstance(body, dict):
        raise DeploymentError("readiness response was not a JSON object")
    return body


def wait_for_readiness(host_port: int, timeout: int) -> None:
    deadline = time.monotonic() + timeout
    last_error: DeploymentError | None = None
    while time.monotonic() < deadline:
        try:
            health = http_json(f"http://127.0.0.1:{host_port}/health", 3)
            root = http_json(f"http://127.0.0.1:{host_port}/", 3)
            if health == {"status": "ok"} and root.get("status") == "ok":
                return
            last_error = DeploymentError("readiness endpoints returned unexpected JSON")
        except DeploymentError as exc:
            last_error = exc
        time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))
    raise DeploymentError("candidate did not become ready before the timeout") from last_error


def candidate_record(manifest: ReleaseManifest, deployment_id: str) -> dict[str, Any]:
    return {
        "deployment_id": deployment_id, "git_commit_sha": manifest.git_commit_sha,
        "image_repository": manifest.image_repository, "image_digest": manifest.image_digest,
        "image_reference": manifest.image_reference, "image_id": manifest.image_id,
        "publication_run_id": manifest.publication_run_id,
        "publication_run_attempt": manifest.publication_run_attempt,
        "status": "validated", "updated_at": utc_now(),
    }


def manifest_identity(manifest: ReleaseManifest) -> dict[str, Any]:
    return {
        "git_commit_sha": manifest.git_commit_sha,
        "image_reference": manifest.image_reference,
        "image_id": manifest.image_id,
        "publication_run_id": manifest.publication_run_id,
        "publication_run_attempt": manifest.publication_run_attempt,
    }


def history_dir(config: DeploymentConfig) -> Path:
    return config.state_dir / "history" / config.deployment_id


def record_transition(
    config: DeploymentConfig,
    *,
    component: str,
    previous: str | None,
    current: str,
) -> None:
    """Write one immutable transition record before the mutable state advances."""
    transition = {
        "deployment_id": config.deployment_id,
        "component": component,
        "from": previous,
        "to": current,
        "recorded_at": utc_now(),
    }
    path = history_dir(config) / "transitions" / f"{time.time_ns()}-{component}.json"
    write_json_atomic(path, transition)


def reservation_path(config: DeploymentConfig) -> Path:
    return config.state_dir / "reservation.json"


def ensure_no_reservation(config: DeploymentConfig) -> None:
    path = reservation_path(config)
    if path.exists():
        reservation = read_json_object(path, "deployment reservation")
        owner = reservation.get("deployment_id", "unknown")
        raise DeploymentError(f"unresolved deployment reservation exists for {owner}")


def create_reservation(config: DeploymentConfig, manifest: ReleaseManifest) -> dict[str, Any]:
    reservation = {
        "deployment_id": config.deployment_id, **manifest_identity(manifest),
        "status": "preparing", "created_at": utc_now(), "updated_at": utc_now(),
    }
    record_transition(config, component="reservation", previous=None, current="preparing")
    write_json_atomic(reservation_path(config), reservation)
    return reservation


def update_reservation(config: DeploymentConfig, reservation: dict[str, Any], status: str) -> None:
    previous = reservation.get("status")
    if previous != status:
        record_transition(
            config,
            component="reservation",
            previous=str(previous) if previous is not None else None,
            current=status,
        )
    reservation.update({"status": status, "updated_at": utc_now()})
    write_json_atomic(reservation_path(config), reservation)


def clear_reservation(config: DeploymentConfig) -> None:
    path = reservation_path(config)
    if not path.exists():
        return
    current = read_json_object(path, "deployment reservation")
    if current.get("deployment_id") != config.deployment_id:
        raise DeploymentError("refusing to clear another deployment's reservation")
    record_transition(
        config,
        component="reservation",
        previous=str(current.get("status")),
        current="released",
    )
    path.unlink()
    if os.name == "posix":
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def verify_observed_known_good(
    config: DeploymentConfig,
    observed: Mapping[str, Any],
    known_good: Mapping[str, Any],
) -> None:
    """Refuse to replace an unrecorded candidate left by an earlier attempt."""
    expected_reference = rollback_image_reference(known_good)
    checks = (
        (observed.get("running") is True, "recorded known-good container is not running"),
        (
            observed.get("image_id") == known_good.get("image_id"),
            "running production image does not match known-good state",
        ),
        (
            observed.get("image_reference") == expected_reference,
            "running production image reference does not match known-good state",
        ),
        (
            observed.get("compose_project") == config.project_name,
            "running known-good container has unexpected project ownership",
        ),
    )
    for passed, message in checks:
        if not passed:
            raise DeploymentError(message)


def verify_legacy_baseline(
    config: DeploymentConfig,
    observed: Mapping[str, Any],
    readiness: Callable[[int, int], None],
) -> dict[str, Any]:
    if str(observed.get("user", "")).split(":", 1)[0] not in {"10001", "appuser"}:
        raise DeploymentError("legacy baseline is not configured for the application user")
    expected = [{"HostIp": "127.0.0.1", "HostPort": str(config.host_port)}]
    if observed.get("port_bindings") != expected:
        raise DeploymentError("legacy baseline is not bound only to the expected loopback port")
    started = time.monotonic()
    readiness(config.host_port, config.readiness_timeout)
    return {
        "ownership_verified": True,
        "running_identity_verified": True,
        "root_and_health_verified": True,
        "loopback_binding_verified": True,
        "non_root_verified": True,
        "verified_at": utc_now(),
        "verification_duration_seconds": round(time.monotonic() - started, 3),
    }


def verify_legacy_runtime_environment(
    docker: Docker,
    config: DeploymentConfig,
    observed: Mapping[str, Any],
    runtime: Mapping[str, str],
) -> None:
    """Prove the running baseline uses exactly what a rollback would provide."""
    inspected = docker.run(
        "container", "inspect", config.container_name, check=False, redact=False
    )
    if inspected.returncode != 0:
        raise DeploymentError("cannot inspect the legacy container environment")
    container = docker_json(inspected, "legacy container inspection")
    if container.get("Id") != observed.get("container_id"):
        raise DeploymentError("existing container changed after pre-replacement verification")
    image = docker_json(
        docker.run("image", "inspect", str(observed.get("image_id"))),
        "legacy image inspection",
    )
    expected = {
        **environment_map(object_dict(image.get("Config")).get("Env")),
        **runtime,
    }
    actual = environment_map(object_dict(container.get("Config")).get("Env"))
    differing = sorted(
        name for name in set(expected) | set(actual) if expected.get(name) != actual.get(name)
    )
    if differing:
        raise DeploymentError(
            "legacy container environment does not match the runtime configuration a "
            f"rollback would use (variables: {', '.join(differing)})"
        )


def preserve_legacy_image(
    docker: Docker,
    config: DeploymentConfig,
    observed: dict[str, Any],
    compatibility: Mapping[str, Any],
    verification: Mapping[str, Any],
) -> dict[str, Any]:
    image_id = observed.get("image_id")
    if not isinstance(image_id, str) or not image_id.startswith("sha256:"):
        raise DeploymentError("existing legacy image identity is invalid")
    suffix = re.sub(r"[^a-z0-9_.-]", "-", config.deployment_id.lower())
    backup = f"document-storage-rollback:legacy-{suffix}"
    docker.run("image", "tag", image_id, backup)
    tagged = docker_json(docker.run("image", "inspect", backup), "legacy backup image inspection")
    if tagged.get("Id") != image_id:
        raise DeploymentError("legacy image backup tag does not preserve the observed image")
    return {
        "kind": "legacy_compose_baseline", "verified_status": "operator-established_baseline",
        "image_id": image_id, "local_backup_tag": backup,
        "original_image_reference": observed.get("image_reference"),
        "container_id": observed.get("container_id"),
        "compose_project": observed.get("compose_project"),
        "compose_service": observed.get("compose_service"),
        "revision": observed.get("revision"),
        "compatibility": dict(compatibility),
        "baseline_verification": dict(verification),
        "recorded_at": utc_now(),
    }


def rollback_image_reference(target: Mapping[str, Any]) -> str:
    kind = target.get("kind")
    if kind == "legacy_compose_baseline":
        reference = target.get("local_backup_tag")
    else:
        reference = target.get("image_reference")
    if not isinstance(reference, str) or not reference:
        raise DeploymentError("known-good release has no usable image reference")
    return reference


def verify_rollback_image(docker: Docker, target: Mapping[str, Any]) -> tuple[str, str]:
    """Return the exact rollback reference and where it came from.

    The local image is preferred. The registry is used only when the digest
    reference is absent locally; a local mismatch or inspection error fails.
    """
    reference = rollback_image_reference(target)
    legacy = target.get("kind") == "legacy_compose_baseline"
    if not legacy and "@sha256:" not in reference:
        raise DeploymentError("known-good registry release is not digest-qualified")
    source = "local"
    result = docker.run("image", "inspect", reference, check=False)
    if result.returncode != 0:
        if not NO_SUCH_IMAGE_RE.search(result.stderr + result.stdout):
            raise DeploymentError("cannot establish local rollback image state")
        if legacy:
            raise DeploymentError("rollback image is missing: legacy backup tag not found")
        try:
            docker.run("pull", reference)
        except DeploymentError as exc:
            raise DeploymentError(
                f"rollback image is missing locally and could not be pulled by digest: {exc}"
            ) from exc
        source = "registry"
        result = docker.run("image", "inspect", reference)
    data = docker_json(result, "rollback image inspection")
    if data.get("Id") != target.get("image_id"):
        raise DeploymentError("rollback image configuration ID does not match known-good state")
    if not legacy:
        digests = data.get("RepoDigests")
        if not isinstance(digests, list) or reference not in digests:
            raise DeploymentError("rollback image does not record its immutable registry digest")
        labels = object_dict(object_dict(data.get("Config")).get("Labels"))
        if labels.get("org.opencontainers.image.revision") != target.get("git_commit_sha"):
            raise DeploymentError("rollback image revision does not match known-good state")
    return reference, source


def redact_error(message: str, runtime: Mapping[str, str]) -> str:
    result = message
    for key in CREDENTIAL_KEYS:
        value = runtime.get(key)
        if value:
            result = result.replace(value, "[REDACTED]")
    return result


def rollback_path(config: DeploymentConfig) -> Path:
    return history_dir(config) / "rollback.json"


def rollback_target_path(config: DeploymentConfig) -> Path:
    return history_dir(config) / "rollback-target.json"


def candidate_outcome_path(config: DeploymentConfig) -> Path:
    return history_dir(config) / "candidate-outcome.json"


def write_json_once(path: Path, value: object) -> None:
    """Write a record that is never rewritten (the caller holds the lock)."""
    if path.exists():
        raise DeploymentError(f"immutable record already exists: {path.name}")
    write_json_atomic(path, value)
    path.chmod(0o400)


def preserve_rollback_target(
    config: DeploymentConfig, known_good: Mapping[str, Any] | None
) -> str:
    path = rollback_target_path(config)
    write_json_once(path, dict(known_good) if known_good else {"present": False})
    return sha256_file(path)


def load_rollback_target(
    config: DeploymentConfig, attempt: Mapping[str, Any]
) -> dict[str, Any]:
    """Load this deployment's own target, never the mutable known-good.json."""
    path = rollback_target_path(config)
    expected = attempt.get("rollback_target_sha256")
    if not expected or not path.is_file():
        raise DeploymentError("no preserved rollback target exists for this deployment")
    if sha256_file(path) != expected:
        raise DeploymentError("preserved rollback target has been modified")
    target = read_json_object(path, "rollback target")
    if target.get("present") is False:
        raise DeploymentError("no verified known-good rollback target exists")
    if (
        target.get("image_id") == attempt.get("image_id")
        or target.get("deployment_id") == config.deployment_id
    ):
        raise DeploymentError("refusing to use the failed candidate as its own rollback target")
    return target


def mark_candidate_failed(
    config: DeploymentConfig, attempt: Mapping[str, Any], trigger: str
) -> None:
    """Durably decide that this candidate failed; promotion is then forbidden."""
    path = candidate_outcome_path(config)
    if path.exists():
        return
    keys = ("git_commit_sha", "image_reference", "image_id", "publication_run_id")
    write_json_once(
        path,
        {
            "deployment_id": config.deployment_id,
            "result": "failed",
            "trigger": trigger,
            **{key: attempt.get(key) for key in keys},
            "recorded_at": utc_now(),
        },
    )


def update_attempt(config: DeploymentConfig, changes: Mapping[str, Any]) -> None:
    path = history_dir(config) / "attempt.json"
    attempt = read_json_object(path, "deployment attempt")
    attempt.update({**changes, "updated_at": utc_now()})
    write_json_atomic(path, attempt)


def promotion_committed(
    config: DeploymentConfig, manifest: ReleaseManifest
) -> dict[str, Any] | None:
    """known-good.json naming this deployment is the promotion commit point."""
    path = config.state_dir / "known-good.json"
    if not path.exists():
        return None
    known_good = read_json_object(path, "known-good release")
    if known_good.get("deployment_id") != config.deployment_id:
        return None
    identity = manifest_identity(manifest)
    if known_good.get("status") != "succeeded" or any(
        known_good.get(key) != value for key, value in identity.items()
    ):
        raise DeploymentError("known-good state for this deployment is inconsistent")
    return known_good


def complete_promotion_records(
    config: DeploymentConfig,
    committed: dict[str, Any],
    *,
    reported_failure: str | None = None,
) -> dict[str, Any]:
    """Roll a committed promotion forward. Safe to repeat after interruption."""
    write_json_atomic(config.state_dir / "candidate.json", committed)
    write_json_atomic(config.state_dir / "current.json", committed)
    update_attempt(
        config,
        {"status": "succeeded", "phase": "complete", "running": committed.get("running")},
    )
    attempt_path = history_dir(config) / "attempt.json"
    outcome: dict[str, Any] = {
        "deployment_id": config.deployment_id,
        "result": "succeeded",
        "candidate": committed,
        "external_checks": "passed_by_protected_workflow",
        "history_file": str(attempt_path.relative_to(config.state_dir)),
        "recorded_at": committed.get("updated_at"),
    }
    if reported_failure:
        outcome["failure_reported_after_commit"] = reported_failure
    write_json_atomic(config.state_dir / "last-outcome.json", outcome)
    clear_reservation(config)
    return outcome


def complete_rollback_records(
    config: DeploymentConfig, rollback: Mapping[str, Any]
) -> dict[str, Any]:
    """rollback.json=rollback_succeeded is committed; finish everything else."""
    update_attempt(
        config, {"status": "deployment_failed", "rollback_status": "rollback_succeeded"}
    )
    current = dict(object_dict(rollback.get("target")))
    current.update(
        {
            "status": "restored_known_good",
            "running": rollback.get("running"),
            "restored_by_deployment_id": config.deployment_id,
            "updated_at": rollback.get("completed_at"),
        }
    )
    write_json_atomic(config.state_dir / "current.json", current)
    outcome = {
        "deployment_id": config.deployment_id,
        "result": "deployment_failed",
        "rollback_result": "rollback_succeeded",
        "candidate_result": "failed",
        "host_recovery": "succeeded",
        "external_recovery_verification": "passed",
        "known_good_preserved": True,
        "host_recovery_duration_seconds": rollback.get("host_recovery_duration_seconds"),
        "recorded_at": rollback.get("completed_at"),
    }
    write_json_atomic(config.state_dir / "last-outcome.json", outcome)
    clear_reservation(config)
    return outcome


def complete_manual_recovery_records(
    config: DeploymentConfig,
    reservation: dict[str, Any],
    rollback: Mapping[str, Any],
) -> dict[str, Any]:
    """Finish recording an unsuccessful rollback. The reservation is retained."""
    status = rollback.get("status")
    update_attempt(config, {"status": "manual_recovery_required", "rollback_status": status})
    update_reservation(config, reservation, "manual_recovery_required")
    outcome = {
        "deployment_id": config.deployment_id,
        "result": "deployment_failed",
        "rollback_result": status,
        "candidate_result": "failed",
        "trigger": rollback.get("trigger"),
        "error": rollback.get("error"),
        "host_recovery": rollback.get("host_recovery"),
        "external_recovery_verification": rollback.get("external_recovery_verification"),
        "manual_recovery_required": True,
        "known_good_preserved": True,
        "recorded_at": rollback.get("updated_at"),
    }
    if rollback.get("external_failure_kind"):
        outcome["failure_kind"] = rollback["external_failure_kind"]
    write_json_atomic(config.state_dir / "last-outcome.json", outcome)
    return outcome


def read_rollback(config: DeploymentConfig) -> dict[str, Any] | None:
    path = rollback_path(config)
    if not path.exists():
        return None
    rollback = read_json_object(path, "rollback state")
    if rollback.get("deployment_id") != config.deployment_id:
        raise DeploymentError("rollback state does not match the deployment ID")
    return rollback


def settle_committed(
    config: DeploymentConfig,
    manifest: ReleaseManifest,
    *,
    reported_failure: str | None = None,
) -> dict[str, Any] | None:
    """Roll forward a promotion or successful rollback already committed."""
    committed = promotion_committed(config, manifest)
    if committed is not None:
        return complete_promotion_records(
            config, committed, reported_failure=reported_failure
        )
    rollback = read_rollback(config)
    if rollback is not None and rollback.get("status") == "rollback_succeeded":
        return complete_rollback_records(config, rollback)
    return None


def terminal_outcome(config: DeploymentConfig) -> dict[str, Any]:
    """Answer a repeated request after the reservation has been released."""
    rollback = read_rollback(config)
    if rollback is not None and rollback.get("status") == "rollback_succeeded":
        return {
            "deployment_id": config.deployment_id,
            "result": "deployment_failed",
            "rollback_result": "rollback_succeeded",
            "idempotent": True,
        }
    attempt_path = history_dir(config) / "attempt.json"
    if attempt_path.exists():
        attempt = read_json_object(attempt_path, "deployment attempt")
        if attempt.get("status") == "succeeded":
            return {
                "deployment_id": config.deployment_id,
                "result": "succeeded",
                "idempotent": True,
            }
    raise DeploymentError("no unresolved deployment reservation exists")


def perform_rollback(
    config: DeploymentConfig,
    *,
    trigger: str,
    runner: Runner,
    readiness: Callable[[int, int], None],
) -> dict[str, Any]:
    """Restore known-good and leave it pending independent external checks."""
    reservation = read_json_object(reservation_path(config), "deployment reservation")
    attempt = read_json_object(history_dir(config) / "attempt.json", "deployment attempt")
    candidate_path = config.state_dir / "candidate.json"
    candidate = read_json_object(candidate_path, "candidate state")
    mark_candidate_failed(config, attempt, trigger)
    candidate.update(
        {"status": "failed", "failure_trigger": trigger, "updated_at": utc_now()}
    )
    write_json_atomic(candidate_path, candidate)

    started = time.monotonic()
    runtime: dict[str, str] = {}
    rollback: dict[str, Any] = {
        "deployment_id": config.deployment_id,
        "status": "rollback_pending",
        "trigger": trigger,
        "host_recovery": "pending",
        "external_recovery_verification": "not_started",
        "started_at": utc_now(),
        "updated_at": utc_now(),
    }

    def failed(status: str, exc: Exception) -> DeploymentError:
        error = redact_error(str(exc), runtime)
        rollback.update(
            {
                "status": status,
                "error": error,
                "host_recovery": "failed",
                "updated_at": utc_now(),
                "duration_seconds": round(time.monotonic() - started, 3),
            }
        )
        write_json_atomic(rollback_path(config), rollback)
        complete_manual_recovery_records(config, reservation, rollback)
        return DeploymentError(error)

    try:
        target = load_rollback_target(config, attempt)
        rollback["target"] = target
        runtime = validate_runtime(config)
        if isinstance(runner, CommandRunner):
            for key in CREDENTIAL_KEYS:
                runner.add_secret(runtime.get(key, ""))
        verify_rollback_compatibility(target, compatibility_record(config, runtime))
    except DeploymentError as exc:
        raise failed("manual_recovery_required", exc) from exc

    write_json_atomic(rollback_path(config), rollback)
    update_attempt(
        config,
        {
            "status": "deployment_failed",
            "failure_trigger": trigger,
            "rollback_status": "rollback_pending",
        },
    )
    update_reservation(config, reservation, "rollback_pending")

    try:
        rollback.update({"status": "rollback_in_progress", "updated_at": utc_now()})
        write_json_atomic(rollback_path(config), rollback)
        update_reservation(config, reservation, "rollback_in_progress")
        with isolated_docker_config(
            config.authorized_repository, config.registry_auth, runner
        ) as docker_config:
            docker = Docker(
                runner,
                docker_config,
                sudo=config.docker_sudo,
                timeout=config.command_timeout,
            )
            reference, image_source = verify_rollback_image(docker, target)
            rollback["image_source"] = image_source
            interpolation = history_dir(config) / "rollback.interpolation.env"
            write_compose_interpolation(config, reference, interpolation)
            base = compose_args(config, interpolation)
            rendered = docker.run(
                *base,
                "config",
                "--no-env-resolution",
                "--format",
                "json",
                env=sanitized_compose_process_environment(),
            )
            validate_rendered_compose(config, reference, rendered)
            current = capture_container(docker, config.container_name)
            already_target = False
            if current.get("present"):
                validate_container_ownership(config, current, require_running=False)
                already_target = (
                    current.get("image_id") == target.get("image_id")
                    and current.get("image_reference") == reference
                    and current.get("running") is True
                )
                if not already_target:
                    if current.get("running"):
                        docker.run(
                            "container",
                            "stop",
                            "--time",
                            "30",
                            str(current["container_id"]),
                        )
                    docker.run("container", "rm", str(current["container_id"]))
            if not already_target:
                docker.run(
                    *base,
                    "up",
                    "--detach",
                    "--no-build",
                    "--no-deps",
                    config.service_name,
                    env=sanitized_compose_process_environment(),
                )
            revision = (
                str(target["git_commit_sha"])
                if target.get("kind") != "legacy_compose_baseline"
                else None
            )
            running = verify_running_target(
                docker,
                config,
                image_reference=reference,
                image_id=str(target["image_id"]),
                revision=revision,
            )
            readiness(config.host_port, config.readiness_timeout)
    except (DeploymentError, ManifestError) as exc:
        raise failed("rollback_failed", exc) from exc

    duration = round(time.monotonic() - started, 3)
    rollback.update(
        {
            "status": "rollback_host_verified_pending_external_checks",
            "running": running,
            "host_recovery": "succeeded",
            "external_recovery_verification": "pending",
            "host_recovery_duration_seconds": duration,
            "updated_at": utc_now(),
        }
    )
    write_json_atomic(rollback_path(config), rollback)
    update_attempt(
        config, {"status": "deployment_failed", "rollback_status": rollback["status"]}
    )
    update_reservation(config, reservation, "rollback_external_verification")
    outcome = {
        "deployment_id": config.deployment_id,
        "result": "deployment_failed",
        "rollback_result": rollback["status"],
        "candidate_result": "failed",
        "trigger": trigger,
        "host_recovery": "succeeded",
        "external_recovery_verification": "pending",
        "rollback_image_source": image_source,
        "known_good_preserved": True,
        "host_recovery_duration_seconds": duration,
        "recorded_at": utc_now(),
    }
    write_json_atomic(config.state_dir / "last-outcome.json", outcome)
    return outcome


def deploy_release(
    config: DeploymentConfig,
    *,
    runner: Runner | None = None,
    readiness: Callable[[int, int], None] = wait_for_readiness,
) -> dict[str, Any]:
    if not DEPLOYMENT_ID_RE.fullmatch(config.deployment_id):
        raise DeploymentError("deployment ID is malformed")
    config.state_dir.mkdir(parents=True, exist_ok=True)
    active_runner = runner or CommandRunner()
    replacement_started = False
    reservation: dict[str, Any] | None = None
    runtime: dict[str, str] = {}
    phase = "authorization"
    attempt_path = history_dir(config) / "attempt.json"

    with DeploymentLock(config.state_dir / "deployment.lock"):
        ensure_no_reservation(config)
        if history_dir(config).exists():
            raise DeploymentError("deployment ID already has immutable history")
        try:
            manifest, _origin = validate_release(
                config.manifest_path, config.origin_path, image_repository=config.authorized_repository
            )
            reservation = create_reservation(config, manifest)
            candidate = candidate_record(manifest, config.deployment_id)
            attempt: dict[str, Any] = {
                **candidate, "status": "preparing", "phase": phase,
                "started_at": utc_now(), "replacement_started": False,
            }
            write_json_atomic(attempt_path, attempt)
            write_json_atomic(config.state_dir / "candidate.json", candidate)

            phase = "runtime_configuration"
            validate_compose_source(config.compose_path)
            runtime = validate_runtime(config)
            compatibility = compatibility_record(config, runtime)
            candidate["kind"] = "registry_release"
            candidate["compatibility"] = compatibility
            attempt["compatibility"] = compatibility
            write_json_atomic(config.state_dir / "candidate.json", candidate)
            write_json_atomic(attempt_path, attempt)
            if isinstance(active_runner, CommandRunner):
                for key in CREDENTIAL_KEYS:
                    active_runner.add_secret(runtime.get(key, ""))
            validate_host_resources(config)

            with isolated_docker_config(manifest.image_repository, config.registry_auth, active_runner) as docker_config:
                docker = Docker(active_runner, docker_config, sudo=config.docker_sudo, timeout=config.command_timeout)
                phase = "inspect_existing"
                observed = capture_container(docker, config.container_name)
                ownership = validate_container_ownership(config, observed)
                observed.update({"ownership": ownership, "recorded_at": utc_now()})
                write_json_atomic(history_dir(config) / "observed-before.json", observed)
                write_json_atomic(config.state_dir / "observed.json", observed)

                phase = "resources"
                storage = validate_docker_storage(config, docker)
                attempt["resource_checks"] = storage
                write_json_atomic(attempt_path, attempt)

                phase = "pull"
                docker.run("pull", manifest.image_reference)
                phase = "image_verification"
                verify_image(docker, manifest)

                interpolation = history_dir(config) / "compose.interpolation.env"
                write_compose_interpolation(config, manifest.image_reference, interpolation)
                base = compose_args(config, interpolation)
                phase = "compose_validation"
                rendered = docker.run(
                    *base, "config", "--no-env-resolution", "--format", "json",
                    env=sanitized_compose_process_environment(),
                )
                validate_rendered_compose(config, manifest.image_reference, rendered)

                known_good_path = config.state_dir / "known-good.json"
                known_good = read_json_object(known_good_path, "known-good release") if known_good_path.exists() else None
                if known_good is None and ownership == "legacy":
                    phase = "preserve_legacy"
                    baseline_verification = verify_legacy_baseline(
                        config, observed, readiness
                    )
                    verify_legacy_runtime_environment(docker, config, observed, runtime)
                    if observed.get("image_id") == manifest.image_id:
                        raise DeploymentError("candidate image is identical to the rollback target")
                    known_good = preserve_legacy_image(
                        docker,
                        config,
                        observed,
                        compatibility,
                        baseline_verification,
                    )
                    verify_rollback_image(docker, known_good)
                    write_json_atomic(known_good_path, known_good)
                    write_json_atomic(config.state_dir / "current.json", known_good)
                elif known_good is None and observed.get("present"):
                    raise DeploymentError("existing non-legacy container has no verified known-good state")
                elif known_good is not None and ownership == "production":
                    verify_observed_known_good(config, observed, known_good)
                elif (
                    known_good is not None
                    and ownership == "legacy"
                    and known_good.get("kind") == "legacy_compose_baseline"
                    and observed.get("container_id") == known_good.get("container_id")
                    and observed.get("image_id") == known_good.get("image_id")
                ):
                    pass  # the recorded baseline itself was never replaced
                elif known_good is not None and ownership != "absent":
                    raise DeploymentError(
                        "running container ownership does not match recorded known-good state"
                    )
                # With no known-good release and no container this is a first
                # install: nothing is replaced and there is no rollback target.
                if known_good is not None:
                    phase = "rollback_readiness"
                    verify_rollback_compatibility(known_good, compatibility)
                    if known_good.get("image_id") == manifest.image_id:
                        raise DeploymentError("candidate image is identical to the rollback target")
                    _reference, image_source = verify_rollback_image(docker, known_good)
                    attempt["rollback_readiness"] = {
                        "image_source": image_source, "verified_at": utc_now(),
                    }
                write_json_atomic(config.state_dir / "previous.json", known_good or {"present": False})
                attempt["known_good_before"] = known_good
                attempt["rollback_target_sha256"] = preserve_rollback_target(config, known_good)

                phase = "replacement"
                replacement_started = True
                attempt.update({"status": "replacement_started", "phase": phase, "replacement_started": True, "updated_at": utc_now()})
                write_json_atomic(attempt_path, attempt)
                update_reservation(config, reservation, "replacement_started")
                if observed.get("present"):
                    current = capture_container(docker, config.container_name)
                    if current.get("container_id") != observed.get("container_id"):
                        raise DeploymentError("existing container changed after pre-replacement verification")
                    docker.run("container", "stop", "--time", "30", str(observed["container_id"]))
                    docker.run("container", "rm", str(observed["container_id"]))
                docker.run(
                    *base, "up", "--detach", "--no-build", "--no-deps", config.service_name,
                    env=sanitized_compose_process_environment(),
                )
                phase = "running_identity"
                running = verify_running_container(docker, config, manifest)
                phase = "readiness"
                readiness(config.host_port, config.readiness_timeout)

            candidate.update({"status": "host_verified_pending_external_checks", "running": running, "updated_at": utc_now()})
            write_json_atomic(config.state_dir / "candidate.json", candidate)
            attempt.update({"status": candidate["status"], "phase": "external_verification", "running": running, "updated_at": utc_now()})
            write_json_atomic(attempt_path, attempt)
            update_reservation(config, reservation, "external_verification")
            outcome: dict[str, Any] = {
                "deployment_id": config.deployment_id,
                "result": "host_verified_pending_external_checks",
                "candidate": manifest_identity(manifest),
                "known_good_preserved": known_good,
                "history_file": str(attempt_path.relative_to(config.state_dir)),
                "recorded_at": utc_now(),
            }
            write_json_atomic(config.state_dir / "last-outcome.json", outcome)
            return outcome
        except (DeploymentError, ManifestError) as exc:
            error = redact_error(str(exc), runtime)
            failure: dict[str, Any] = {
                "deployment_id": config.deployment_id, "result": "failed", "phase": phase,
                "error": error, "replacement_started": replacement_started,
                "existing_service_preserved": not replacement_started, "recorded_at": utc_now(),
            }
            write_json_atomic(config.state_dir / "last-outcome.json", failure)
            if reservation is not None and not replacement_started:
                if attempt_path.exists():
                    attempt = read_json_object(attempt_path, "deployment attempt")
                    attempt.update({"status": "failed", "phase": phase, "error": error, "updated_at": utc_now()})
                    write_json_atomic(attempt_path, attempt)
                clear_reservation(config)
                raise DeploymentError(error) from exc
            if reservation is not None:
                return perform_rollback(
                    config, trigger=phase, runner=active_runner, readiness=readiness
                )
            raise DeploymentError(error) from exc


def load_bound_pending(
    config: DeploymentConfig,
    manifest: ReleaseManifest,
    *,
    require_external_verification: bool = True,
) -> tuple[dict[str, Any], dict[str, Any], Path]:
    reservation = read_json_object(reservation_path(config), "deployment reservation")
    candidate = read_json_object(config.state_dir / "candidate.json", "candidate state")
    attempt_path = history_dir(config) / "attempt.json"
    attempt = read_json_object(attempt_path, "deployment attempt")
    identity = manifest_identity(manifest)
    for record_name, record in (("reservation", reservation), ("candidate", candidate), ("attempt", attempt)):
        if record.get("deployment_id") != config.deployment_id:
            raise DeploymentError(f"{record_name} does not match the deployment ID")
        for key, value in identity.items():
            if record.get(key) != value:
                raise DeploymentError(f"{record_name} does not match the authorized manifest identity")
    if require_external_verification:
        if reservation.get("status") != "external_verification":
            raise DeploymentError("deployment reservation is not awaiting external verification")
        if candidate.get("status") != "host_verified_pending_external_checks":
            raise DeploymentError("candidate is not awaiting external verification")
    elif reservation.get("status") not in {
        "preparing",
        "replacement_started",
        "external_verification",
        "finalization_in_progress",
        "rollback_pending",
        "rollback_in_progress",
        "rollback_external_verification",
        "rollback_finalization_in_progress",
        "manual_recovery_required",
    }:
        raise DeploymentError("deployment reservation is not in a recoverable state")
    return reservation, candidate, attempt_path


def finalize_rollback(
    config: DeploymentConfig,
    manifest: ReleaseManifest,
    reservation: dict[str, Any],
    *,
    runner: Runner,
) -> dict[str, Any]:
    rollback = read_rollback(config)
    if rollback is None or rollback.get("status") not in ROLLBACK_PENDING_STATES:
        raise DeploymentError("rollback is not awaiting external verification")
    attempt = read_json_object(history_dir(config) / "attempt.json", "deployment attempt")
    target = load_rollback_target(config, attempt)
    update_reservation(config, reservation, "rollback_finalization_in_progress")
    rollback.update(
        {"status": "rollback_finalization_in_progress", "updated_at": utc_now()}
    )
    write_json_atomic(rollback_path(config), rollback)
    with isolated_docker_config(manifest.image_repository, None, runner) as docker_config:
        docker = Docker(
            runner,
            docker_config,
            sudo=config.docker_sudo,
            timeout=config.command_timeout,
        )
        reference = rollback_image_reference(target)
        revision = (
            str(target["git_commit_sha"])
            if target.get("kind") != "legacy_compose_baseline"
            else None
        )
        running = verify_running_target(
            docker,
            config,
            image_reference=reference,
            image_id=str(target.get("image_id")),
            revision=revision,
        )
    expected = object_dict(rollback.get("running"))
    if expected and running.get("container_id") != expected.get("container_id"):
        raise DeploymentError("restored container changed before rollback finalization")
    now = utc_now()
    rollback.update(
        {
            "status": "rollback_succeeded",
            "running": running,
            "external_checks": "passed_by_protected_workflow",
            "external_recovery_verification": "passed",
            "completed_at": now,
            "updated_at": now,
        }
    )
    write_json_atomic(rollback_path(config), rollback)  # commit point
    return complete_rollback_records(config, rollback)


def complete_candidate_finalization(
    config: DeploymentConfig,
    manifest: ReleaseManifest,
    reservation: dict[str, Any],
    candidate: dict[str, Any],
    *,
    runner: Runner,
) -> dict[str, Any]:
    if candidate_outcome_path(config).exists():
        raise DeploymentError("candidate already failed and cannot be promoted; run recover")
    update_reservation(config, reservation, "finalization_in_progress")
    candidate.update(
        {"status": "finalization_in_progress", "updated_at": utc_now()}
    )
    write_json_atomic(config.state_dir / "candidate.json", candidate)
    with isolated_docker_config(manifest.image_repository, None, runner) as docker_config:
        docker = Docker(
            runner,
            docker_config,
            sudo=config.docker_sudo,
            timeout=config.command_timeout,
        )
        running = verify_running_container(docker, config, manifest)
    expected_running = object_dict(candidate.get("running"))
    if running.get("container_id") != expected_running.get("container_id"):
        raise DeploymentError("running container changed after host verification")
    candidate.update(
        {"status": "succeeded", "running": running, "updated_at": utc_now()}
    )
    write_json_atomic(config.state_dir / "known-good.json", candidate)  # commit point
    return complete_promotion_records(config, candidate)


def finalize_release(config: DeploymentConfig, *, runner: Runner | None = None) -> dict[str, Any]:
    """Record success only after the protected workflow's external checks pass."""
    active_runner = runner or CommandRunner()
    config.state_dir.mkdir(parents=True, exist_ok=True)
    with DeploymentLock(config.state_dir / "deployment.lock"):
        manifest, _origin = validate_release(config.manifest_path, config.origin_path, image_repository=config.authorized_repository)
        if not reservation_path(config).exists():
            return terminal_outcome(config)
        reservation, candidate, _attempt_path = load_bound_pending(
            config, manifest, require_external_verification=False
        )
        settled = settle_committed(config, manifest)
        if settled is not None:
            return settled
        rollback = read_rollback(config)
        if rollback is not None and rollback.get("status") in ROLLBACK_FAILED_STATES:
            complete_manual_recovery_records(config, reservation, rollback)
            raise DeploymentError(
                f"rollback failed and requires manual recovery: {rollback.get('error')}"
            )
        status = reservation.get("status")
        if status in {
            "rollback_external_verification",
            "rollback_finalization_in_progress",
        }:
            return finalize_rollback(
                config, manifest, reservation, runner=active_runner
            )
        if candidate_outcome_path(config).exists():
            raise DeploymentError("candidate already failed and cannot be promoted; run recover")
        if status != "finalization_in_progress":
            load_bound_pending(config, manifest)
        return complete_candidate_finalization(
            config, manifest, reservation, candidate, runner=active_runner
        )


def record_external_failure(
    config: DeploymentConfig,
    failure_kind: str,
    *,
    runner: Runner | None = None,
    readiness: Callable[[int, int], None] = wait_for_readiness,
) -> dict[str, Any]:
    if failure_kind not in FAILURE_KINDS:
        raise DeploymentError("external failure kind is invalid")
    config.state_dir.mkdir(parents=True, exist_ok=True)
    active_runner = runner or CommandRunner()
    with DeploymentLock(config.state_dir / "deployment.lock"):
        manifest, _origin = validate_release(config.manifest_path, config.origin_path, image_repository=config.authorized_repository)
        if not reservation_path(config).exists():
            return terminal_outcome(config)
        reservation, candidate, attempt_path = load_bound_pending(
            config, manifest, require_external_verification=False
        )
        settled = settle_committed(config, manifest, reported_failure=failure_kind)
        if settled is not None:
            return settled
        rollback = read_rollback(config)
        if rollback is not None and rollback.get("status") in ROLLBACK_FAILED_STATES:
            return complete_manual_recovery_records(config, reservation, rollback)
        reservation_status = reservation.get("status")
        if reservation_status in {
            "rollback_external_verification",
            "rollback_finalization_in_progress",
        }:
            if rollback is None or rollback.get("status") not in ROLLBACK_PENDING_STATES:
                raise DeploymentError("deployment reservation requires explicit recovery")
            checked = failure_kind in EXTERNAL_CHECK_KINDS
            rollback.update(
                {
                    "status": "rollback_failed",
                    "external_failure_kind": failure_kind,
                    "error": f"restored known-good service failed {failure_kind} verification",
                    "host_recovery": "succeeded",
                    "external_recovery_verification": "failed" if checked else "unconfirmed",
                    "updated_at": utc_now(),
                }
            )
            write_json_atomic(rollback_path(config), rollback)
            return complete_manual_recovery_records(config, reservation, rollback)
        if reservation_status not in {
            "preparing",
            "replacement_started",
            "external_verification",
            "finalization_in_progress",
        }:
            raise DeploymentError("deployment reservation requires explicit recovery")
        if reservation_status == "preparing" and failure_kind not in {
            "workflow_interrupted",
            "cancelled",
        }:
            raise DeploymentError("only interruption or cancellation can resolve this reservation phase")
        attempt = read_json_object(attempt_path, "deployment attempt")
        mark_candidate_failed(config, attempt, failure_kind)
        attempt.update({"status": "failed_external", "phase": failure_kind, "updated_at": utc_now()})
        write_json_atomic(attempt_path, attempt)
        candidate.update({"status": "failed_external", "failure_kind": failure_kind, "updated_at": utc_now()})
        write_json_atomic(config.state_dir / "candidate.json", candidate)
        if reservation_status == "preparing" and not attempt.get("replacement_started"):
            outcome = {
                "deployment_id": config.deployment_id,
                "result": "deployment_failed",
                "rollback_result": "not_required",
                "existing_service_preserved": True,
                "phase": failure_kind,
                "recorded_at": utc_now(),
            }
            write_json_atomic(config.state_dir / "last-outcome.json", outcome)
            clear_reservation(config)
            return outcome
        return perform_rollback(
            config, trigger=failure_kind, runner=active_runner, readiness=readiness
        )


def recover_release(
    config: DeploymentConfig,
    *,
    runner: Runner | None = None,
    readiness: Callable[[int, int], None] = wait_for_readiness,
) -> dict[str, Any]:
    """Reconcile an interrupted reservation without assuming success."""
    active_runner = runner or CommandRunner()
    config.state_dir.mkdir(parents=True, exist_ok=True)
    with DeploymentLock(config.state_dir / "deployment.lock"):
        if not reservation_path(config).exists():
            return terminal_outcome(config)

        manifest, _origin = validate_release(
            config.manifest_path,
            config.origin_path,
            image_repository=config.authorized_repository,
        )
        reservation, candidate, attempt_path = load_bound_pending(
            config, manifest, require_external_verification=False
        )
        settled = settle_committed(config, manifest)
        if settled is not None:
            return settled
        status = reservation.get("status")
        rollback = read_rollback(config)
        # A partly recorded failure is completed, not retried. A fully recorded
        # one (reservation already says manual) is retried by explicit recovery.
        if (
            rollback is not None
            and rollback.get("status") in ROLLBACK_FAILED_STATES
            and status != "manual_recovery_required"
        ):
            return complete_manual_recovery_records(config, reservation, rollback)
        if status == "rollback_finalization_in_progress":
            return finalize_rollback(
                config, manifest, reservation, runner=active_runner
            )
        if status == "finalization_in_progress" and not candidate_outcome_path(config).exists():
            return complete_candidate_finalization(
                config, manifest, reservation, candidate, runner=active_runner
            )
        attempt = read_json_object(attempt_path, "deployment attempt")
        if status == "preparing" and not attempt.get("replacement_started"):
            attempt.update(
                {
                    "status": "deployment_failed",
                    "phase": "workflow_interrupted",
                    "rollback_status": "not_required",
                    "updated_at": utc_now(),
                }
            )
            write_json_atomic(attempt_path, attempt)
            outcome = {
                "deployment_id": config.deployment_id,
                "result": "deployment_failed",
                "rollback_result": "not_required",
                "existing_service_preserved": True,
                "recorded_at": utc_now(),
            }
            write_json_atomic(config.state_dir / "last-outcome.json", outcome)
            clear_reservation(config)
            return outcome
        return perform_rollback(
            config, trigger="explicit_recovery", runner=active_runner, readiness=readiness
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("deploy", "finalize", "fail", "recover"))
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--trusted-origin", type=Path, required=True)
    parser.add_argument("--compose-file", type=Path, required=True)
    parser.add_argument("--runtime-env", type=Path, required=True)
    parser.add_argument("--secrets-dir", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--authorized-image-repository", required=True)
    parser.add_argument("--deployment-id", required=True)
    parser.add_argument("--project-name", default="document-storage-production")
    parser.add_argument("--legacy-project-name", default="sandbox")
    parser.add_argument("--container-name", default="document-storage-api")
    parser.add_argument("--host-port", type=int, default=8000)
    parser.add_argument("--readiness-timeout", type=int, default=90)
    parser.add_argument("--command-timeout", type=int, default=120)
    parser.add_argument("--min-free-disk-mb", type=int, default=512)
    parser.add_argument("--min-available-memory-mb", type=int, default=128)
    parser.add_argument("--docker-sudo", action="store_true")
    parser.add_argument("--registry-auth-stdin", action="store_true")
    parser.add_argument("--allow-unknown-memory", action="store_true")
    parser.add_argument("--docker-storage-path", type=Path)
    parser.add_argument("--failure-kind", choices=sorted(FAILURE_KINDS))
    return parser


def config_from_args(args: argparse.Namespace) -> DeploymentConfig:
    auth = read_registry_auth_stdin() if args.registry_auth_stdin else None
    if args.host_port < 1 or args.host_port > 65535:
        raise DeploymentError("host port is invalid")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", args.container_name):
        raise DeploymentError("container name is invalid")
    for attribute in ("project_name", "legacy_project_name"):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", getattr(args, attribute)):
            raise DeploymentError(f"{attribute.replace('_', ' ')} is invalid")
    for name in ("readiness_timeout", "command_timeout", "min_free_disk_mb", "min_available_memory_mb"):
        if getattr(args, name) < 1:
            raise DeploymentError(f"{name.replace('_', ' ')} must be positive")
    return DeploymentConfig(
        manifest_path=args.manifest, origin_path=args.trusted_origin, compose_path=args.compose_file,
        runtime_env_path=args.runtime_env, secrets_dir=args.secrets_dir, state_dir=args.state_dir,
        authorized_repository=args.authorized_image_repository, deployment_id=args.deployment_id,
        project_name=args.project_name, legacy_project_name=args.legacy_project_name,
        container_name=args.container_name, host_port=args.host_port,
        readiness_timeout=args.readiness_timeout, command_timeout=args.command_timeout,
        min_free_disk_mb=args.min_free_disk_mb,
        min_available_memory_mb=args.min_available_memory_mb, docker_sudo=args.docker_sudo,
        registry_auth=auth, allow_unknown_memory=args.allow_unknown_memory,
        docker_storage_path=args.docker_storage_path,
    )


def main() -> int:
    args = build_parser().parse_args()
    try:
        config = config_from_args(args)
        if args.mode == "deploy":
            if args.failure_kind:
                raise DeploymentError("deploy mode must not specify a failure kind")
            outcome = deploy_release(config)
        elif args.mode == "finalize":
            if args.failure_kind:
                raise DeploymentError("finalization does not accept a failure kind")
            outcome = finalize_release(config)
        elif args.mode == "fail":
            if not args.failure_kind:
                raise DeploymentError("failure recording requires a failure kind")
            outcome = record_external_failure(config, args.failure_kind)
        else:
            if args.failure_kind:
                raise DeploymentError("recovery does not accept a failure kind")
            outcome = recover_release(config)
    except (DeploymentError, ManifestError) as exc:
        print(f"deployment failed: {exc}", file=sys.stderr)
        return 1
    rollback = outcome.get("rollback_result")
    suffix = f"; rollback={rollback}" if rollback else ""
    print(
        f"deployment {outcome['deployment_id']}: {outcome['result']}{suffix}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
