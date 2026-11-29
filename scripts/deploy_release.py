"""Deploy one verified API image by digest without rebuilding it."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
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
        result = CommandResult(
            done.returncode, self._redact(done.stdout), self._redact(done.stderr)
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


DEPLOYMENT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
NO_SUCH_CONTAINER_RE = re.compile(r"(?:No such (?:object|container):?\s+)(\S+)", re.I)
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

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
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

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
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

    def run(self, *args: str, env: Mapping[str, str] | None = None, check: bool = True) -> CommandResult:
        command = [*self.prefix, "--config", str(self.config_dir), *args]
        return self.runner.run(command, env=env, timeout=self.timeout, check=check)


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
    }


def validate_container_ownership(config: DeploymentConfig, observed: dict[str, Any]) -> str:
    if not observed.get("present"):
        return "absent"
    if not observed.get("running"):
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


def docker_storage_free_bytes(docker: Docker, probe_image: str) -> tuple[str, int]:
    info = docker_json(docker.run("info", "--format", "{{json .}}"), "daemon information")
    root = info.get("DockerRootDir")
    if not isinstance(root, str) or not root.startswith("/") or "\n" in root:
        raise DeploymentError("Docker storage filesystem could not be identified")
    probe = (
        "import os; s=os.statvfs('/docker-root'); "
        "print(s.f_bavail*s.f_frsize)"
    )
    result = docker.run(
        "run", "--rm", "--network", "none", "--read-only", "--user", "10001:10001",
        "--mount", f"type=bind,source={root},target=/docker-root,readonly",
        "--entrypoint", "python", probe_image, "-c", probe,
    )
    try:
        free = int(result.stdout.strip())
    except ValueError as exc:
        raise DeploymentError("Docker storage filesystem free space could not be determined") from exc
    return root, free


def validate_docker_storage(config: DeploymentConfig, docker: Docker, observed: dict[str, Any]) -> dict[str, Any]:
    probe_image = observed.get("image_id") if observed.get("present") else None
    if not isinstance(probe_image, str) or not probe_image:
        raise DeploymentError("Docker storage check requires an existing application image")
    root, free = docker_storage_free_bytes(docker, probe_image)
    if free < config.min_free_disk_mb * 1024 * 1024:
        raise DeploymentError("Docker storage filesystem has insufficient free disk space")
    return {"docker_root": root, "free_bytes_before_pull": free}


def write_compose_interpolation(config: DeploymentConfig, manifest: ReleaseManifest, path: Path) -> None:
    values = {
        "DOCSTORE_IMAGE": manifest.image_reference,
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


def validate_rendered_compose(config: DeploymentConfig, manifest: ReleaseManifest, result: CommandResult) -> None:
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
    if service.get("image") != manifest.image_reference or service.get("pull_policy") != "never":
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


def verify_running_container(docker: Docker, config: DeploymentConfig, manifest: ReleaseManifest) -> dict[str, Any]:
    data = docker_json(docker.run("container", "inspect", config.container_name), "running container inspection")
    state = object_dict(data.get("State"))
    container_config = object_dict(data.get("Config"))
    labels = object_dict(container_config.get("Labels"))
    ports = object_dict(object_dict(data.get("NetworkSettings")).get("Ports"))
    expected_binding = {"HostIp": "127.0.0.1", "HostPort": str(config.host_port)}
    checks = (
        (state.get("Running") is True, "candidate container is not running"),
        (data.get("Image") == manifest.image_id, "running container image ID does not match the tested image"),
        (container_config.get("Image") == manifest.image_reference, "running container was not created from the digest reference"),
        (labels.get("org.opencontainers.image.revision") == manifest.git_commit_sha, "running container revision label does not match the release"),
        (labels.get("com.docker.compose.project") == config.project_name, "running container has unexpected Compose project ownership"),
        (labels.get("com.docker.compose.service") == config.service_name, "running container has unexpected Compose service ownership"),
        (str(container_config.get("User", "")).split(":", 1)[0] == "10001", "running container is not configured as uid 10001"),
        (ports.get("8000/tcp") == [expected_binding], "application port is not bound only to the expected loopback address"),
    )
    for passed, message in checks:
        if not passed:
            raise DeploymentError(message)
    return {
        "container_id": data.get("Id"), "image_id": data.get("Image"),
        "image_reference": container_config.get("Image"),
        "revision": labels.get("org.opencontainers.image.revision"),
        "compose_project": labels.get("com.docker.compose.project"),
        "compose_service": labels.get("com.docker.compose.service"),
        "host_port": config.host_port, "running": True,
    }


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
    write_json_atomic(reservation_path(config), reservation)
    return reservation


def update_reservation(config: DeploymentConfig, reservation: dict[str, Any], status: str) -> None:
    reservation.update({"status": status, "updated_at": utc_now()})
    write_json_atomic(reservation_path(config), reservation)


def clear_reservation(config: DeploymentConfig) -> None:
    path = reservation_path(config)
    if not path.exists():
        return
    current = read_json_object(path, "deployment reservation")
    if current.get("deployment_id") != config.deployment_id:
        raise DeploymentError("refusing to clear another deployment's reservation")
    path.unlink()


def preserve_legacy_image(docker: Docker, config: DeploymentConfig, observed: dict[str, Any]) -> dict[str, Any]:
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
        "revision": observed.get("revision"), "recorded_at": utc_now(),
    }


def redact_error(message: str, runtime: Mapping[str, str]) -> str:
    result = message
    for key in CREDENTIAL_KEYS:
        value = runtime.get(key)
        if value:
            result = result.replace(value, "[REDACTED]")
    return result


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
                storage = validate_docker_storage(config, docker, observed)
                attempt["resource_checks"] = storage
                write_json_atomic(attempt_path, attempt)

                phase = "pull"
                docker.run("pull", manifest.image_reference)
                phase = "image_verification"
                verify_image(docker, manifest)

                interpolation = history_dir(config) / "compose.interpolation.env"
                write_compose_interpolation(config, manifest, interpolation)
                base = compose_args(config, interpolation)
                phase = "compose_validation"
                rendered = docker.run(
                    *base, "config", "--no-env-resolution", "--format", "json",
                    env=sanitized_compose_process_environment(),
                )
                validate_rendered_compose(config, manifest, rendered)

                known_good_path = config.state_dir / "known-good.json"
                known_good = read_json_object(known_good_path, "known-good release") if known_good_path.exists() else None
                if known_good is None and ownership == "legacy":
                    phase = "preserve_legacy"
                    known_good = preserve_legacy_image(docker, config, observed)
                    write_json_atomic(known_good_path, known_good)
                    write_json_atomic(config.state_dir / "current.json", known_good)
                elif known_good is None and observed.get("present"):
                    raise DeploymentError("existing non-legacy container has no verified known-good state")
                write_json_atomic(config.state_dir / "previous.json", known_good or {"present": False})
                attempt["known_good_before"] = known_good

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
            if reservation is not None:
                if attempt_path.exists():
                    attempt = read_json_object(attempt_path, "deployment attempt")
                    attempt.update({"status": "failed", "phase": phase, "error": error, "updated_at": utc_now()})
                    write_json_atomic(attempt_path, attempt)
                clear_reservation(config)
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
    }:
        raise DeploymentError("deployment reservation is not in a recoverable state")
    return reservation, candidate, attempt_path


def finalize_release(config: DeploymentConfig, *, runner: Runner | None = None) -> dict[str, Any]:
    """Record success only after the protected workflow's external checks pass."""
    active_runner = runner or CommandRunner()
    config.state_dir.mkdir(parents=True, exist_ok=True)
    with DeploymentLock(config.state_dir / "deployment.lock"):
        manifest, _origin = validate_release(config.manifest_path, config.origin_path, image_repository=config.authorized_repository)
        _reservation, candidate, attempt_path = load_bound_pending(config, manifest)
        with isolated_docker_config(manifest.image_repository, None, active_runner) as docker_config:
            docker = Docker(active_runner, docker_config, sudo=config.docker_sudo, timeout=config.command_timeout)
            running = verify_running_container(docker, config, manifest)
        expected_running = object_dict(candidate.get("running"))
        if running.get("container_id") != expected_running.get("container_id"):
            raise DeploymentError("running container changed after host verification")
        candidate.update({"status": "succeeded", "running": running, "updated_at": utc_now()})
        write_json_atomic(config.state_dir / "candidate.json", candidate)
        write_json_atomic(config.state_dir / "known-good.json", candidate)
        write_json_atomic(config.state_dir / "current.json", candidate)
        attempt = read_json_object(attempt_path, "deployment attempt")
        attempt.update({"status": "succeeded", "phase": "complete", "running": running, "updated_at": utc_now()})
        write_json_atomic(attempt_path, attempt)
        outcome = {
            "deployment_id": config.deployment_id, "result": "succeeded", "candidate": candidate,
            "external_checks": "passed_by_protected_workflow",
            "history_file": str(attempt_path.relative_to(config.state_dir)), "recorded_at": utc_now(),
        }
        write_json_atomic(config.state_dir / "last-outcome.json", outcome)
        clear_reservation(config)
        return outcome


def record_external_failure(config: DeploymentConfig, failure_kind: str) -> dict[str, Any]:
    if failure_kind not in FAILURE_KINDS:
        raise DeploymentError("external failure kind is invalid")
    config.state_dir.mkdir(parents=True, exist_ok=True)
    with DeploymentLock(config.state_dir / "deployment.lock"):
        manifest, _origin = validate_release(config.manifest_path, config.origin_path, image_repository=config.authorized_repository)
        reservation, candidate, attempt_path = load_bound_pending(
            config, manifest, require_external_verification=False
        )
        if (
            reservation.get("status") != "external_verification"
            and failure_kind not in {"workflow_interrupted", "cancelled"}
        ):
            raise DeploymentError("only interruption or cancellation can resolve this reservation phase")
        attempt = read_json_object(attempt_path, "deployment attempt")
        attempt.update({"status": "failed_external", "phase": failure_kind, "updated_at": utc_now()})
        write_json_atomic(attempt_path, attempt)
        candidate.update({"status": "failed_external", "failure_kind": failure_kind, "updated_at": utc_now()})
        write_json_atomic(config.state_dir / "candidate.json", candidate)
        outcome = {
            "deployment_id": config.deployment_id, "result": "failed", "phase": failure_kind,
            "known_good_preserved": True,
            "history_file": str(attempt_path.relative_to(config.state_dir)), "recorded_at": utc_now(),
        }
        write_json_atomic(config.state_dir / "last-outcome.json", outcome)
        clear_reservation(config)
        return outcome


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("deploy", "finalize", "fail"))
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
            if args.registry_auth_stdin or args.failure_kind:
                raise DeploymentError("finalization accepts neither registry credentials nor failure kind")
            outcome = finalize_release(config)
        else:
            if args.registry_auth_stdin or not args.failure_kind:
                raise DeploymentError("failure recording requires only a failure kind")
            outcome = record_external_failure(config, args.failure_kind)
    except (DeploymentError, ManifestError) as exc:
        print(f"deployment failed: {exc}", file=sys.stderr)
        return 1
    print(f"deployment {outcome['deployment_id']}: {outcome['result']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
