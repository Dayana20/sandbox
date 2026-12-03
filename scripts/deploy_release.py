"""Deploy one verified image by digest, as the API and agent, without rebuilding it.

One release is two containers of the same image (compose.production.yaml): the
execution API and the agent. They are replaced, verified and rolled back
together. The database is a separate stack (compose.data.yaml) that this script
only reads: a release is refused, before anything is replaced, unless the
database is exactly at the schema revision the image expects. Migrations are a
separate, earlier step (scripts/release_data.sh) and nothing here downgrades.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import ipaddress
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
import urllib.parse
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
    # The agent's own environment file: its database role and model key.
    agent_env_path: Path | None = None
    agent_service_name: str = "agent"
    agent_container_name: str = "document-storage-agent"
    agent_port: int = 8001
    # The optional Slack bot (clients/slack): its own env file, or None when it is off.
    slack_env_path: Path | None = None
    slack_service_name: str = "slack"
    slack_container_name: str = "document-storage-slack"
    slack_port: int = 8002
    # A manual rehearsal with a registry on this host (release_manifest.py).
    rehearsal: bool = False
    # Who ran the external checks (public HTTPS, gateway, closed ports) before this finalization. The tool cannot see
    # them; it records what its caller states, and says so (external_checks_record).
    external_checks_source: str | None = None


# What the records say about the external checks, by who states that they passed. Nothing here is verified by this tool.
EXTERNAL_CHECK_RECORDS = {
    "protected_workflow": "passed_by_protected_workflow",
    "operator_manual": "passed_by_operator_manual_checks",
}
UNSTATED_EXTERNAL_CHECKS = "asserted_by_caller_source_not_stated"


def external_checks_record(config: DeploymentConfig) -> str:
    """The value recorded as `external_checks`: the caller's stated source, never a guess in favour of the workflow."""
    return EXTERNAL_CHECK_RECORDS.get(config.external_checks_source or "", UNSTATED_EXTERNAL_CHECKS)


@dataclass(frozen=True)
class Service:
    name: str
    container_name: str
    host_port: int
    container_port: int
    mem_limit_bytes: int
    pids_limit: int = 128


# These must equal the limits in compose.production.yaml.
API_MEMORY_BYTES = 512 * 1024 * 1024
AGENT_MEMORY_BYTES = 192 * 1024 * 1024
SLACK_MEMORY_BYTES = 128 * 1024 * 1024
# An image that contains the Slack bot says so (Dockerfile); no other image may run it.
SLACK_IMAGE_LABEL = "org.docstore.slack-bot"
# The bot's only route to the API (compose.production.yaml, network slack-api).
SLACK_TOKEN_URL = "http://execution-api:8000"
SLACK_NETWORKS = {"slack-api", "slack-egress"}
# The bot's fixed address on slack-api (compose.slack.yaml): the only address the API lets reach the token
# exchange directly, and one the API must never trust for forwarded headers.
SLACK_BOT_ADDRESS = "10.254.254.11"
# Read only with --slack-env, as a second --file next to compose.production.yaml.
SLACK_COMPOSE_NAME = "compose.slack.yaml"


def slack_compose_path(config: "DeploymentConfig") -> Path:
    return config.compose_path.with_name(SLACK_COMPOSE_NAME)


def api_service(config: DeploymentConfig) -> Service:
    return Service(config.service_name, config.container_name, config.host_port, 8000, API_MEMORY_BYTES)


def agent_service(config: DeploymentConfig) -> Service:
    return Service(
        config.agent_service_name, config.agent_container_name, config.agent_port, 8001, AGENT_MEMORY_BYTES
    )


def load_release(config: DeploymentConfig) -> ReleaseManifest:
    manifest, _origin = validate_release(
        config.manifest_path, config.origin_path,
        image_repository=config.authorized_repository, rehearsal=config.rehearsal,
    )
    return manifest


def require_same_kind(config: DeploymentConfig, known_good: Mapping[str, Any]) -> None:
    """A rehearsal release is never an official release's rollback target, or the reverse."""
    if known_good.get("kind") == "legacy_compose_baseline":
        return
    if bool(known_good.get("rehearsal")) != config.rehearsal:
        raise DeploymentError(
            "the known-good release is a manual rehearsal; repeat with --rehearsal"
            if known_good.get("rehearsal")
            else "the known-good release is an official release; a rehearsal may not replace it"
        )


def slack_service(config: DeploymentConfig) -> Service:
    return Service(
        config.slack_service_name, config.slack_container_name, config.slack_port, 8002, SLACK_MEMORY_BYTES,
        pids_limit=64,
    )


def release_services(config: DeploymentConfig) -> tuple[Service, ...]:
    """What this configuration runs: the API and the agent, and the Slack bot when it has an env file."""
    if config.slack_env_path is not None:
        return (api_service(config), agent_service(config), slack_service(config))
    return (api_service(config), agent_service(config))


def every_service(config: DeploymentConfig) -> tuple[Service, ...]:
    """Every service a release may have run. A replacement or rollback removes the ones its target does not run."""
    return (api_service(config), agent_service(config), slack_service(config))


def target_services(config: DeploymentConfig, target: Mapping[str, Any]) -> tuple[Service, ...]:
    """What a recorded release runs. The Milestone 1 baseline is the API alone; a release recorded without the
    Slack bot never gets one back on rollback, whatever the current configuration says."""
    if target.get("kind") == "legacy_compose_baseline":
        return (api_service(config),)
    recorded = object_dict(target.get("compatibility")).get("services")
    if not isinstance(recorded, list):
        return release_services(config)
    known = {spec.name: spec for spec in every_service(config)}
    if any(name not in known for name in recorded):
        raise DeploymentError("recorded release lists an unknown service")
    return tuple(known[name] for name in recorded)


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
    "TRELLO_APP_SECRET",
    "DATABASE_URL",
    "TOKEN_ENCRYPTION_KEY",
    "SLACK_CLIENT_SECRET",
    "SLACK_SESSION_SECRET",
    "GOOGLE_CLIENT_SECRET",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "SLACK_SIGNING_SECRET",
    "SLACK_BOT_API_SECRET",
}
LOCAL_ONLY_FLAGS = (
    "LOCAL_DROPBOX_OAUTH",
    "LOCAL_SLACK_SIGN_IN",
    "LOCAL_AUTH_DATABASE",
    "LOCAL_USER_DROPBOX_OAUTH",
    "LOCAL_USER_CALENDAR_OAUTH",
    "LOCAL_USER_TRELLO_OAUTH",
)
# Never given to the agent: it calls the API as the user and no provider.
PROVIDER_PREFIXES = ("DROPBOX_", "TRELLO_", "TEAM5_", "GOOGLE_", "SLACK_", "TOKEN_ENCRYPTION_KEY")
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


def require_database_role(values: Mapping[str, str], role: str, whose: str) -> None:
    url = values.get("DATABASE_URL", "")
    if not url:
        raise DeploymentError(f"{whose} environment has no DATABASE_URL")
    parts = urllib.parse.urlsplit(url)
    # Never quote the URL: it holds the password.
    if parts.scheme != "postgresql+psycopg" or not parts.hostname:
        raise DeploymentError(f"{whose} DATABASE_URL is not a postgresql+psycopg URL")
    if parts.username != role:
        raise DeploymentError(f"{whose} DATABASE_URL must use the {role} role")


def refuse_unsafe_proxy_trust(values: Mapping[str, str], whose: str) -> None:
    """FORWARDED_ALLOW_IPS says whose X-Forwarded-Proto and X-Forwarded-For the service believes.

    Uvicorn reads it from the environment. Anyone it trusts can claim "this arrived over HTTPS", which is what the API's
    production origin check rests on, so it is a short list of exact addresses: never `*`, a name or a network, and
    never absent when production sign-in is on (the default, 127.0.0.1, is not where Nginx is seen from, so every
    sign-in request would be refused as not HTTPS). Values are not quoted in the messages.
    """
    raw = values.get("FORWARDED_ALLOW_IPS")
    if raw is None:
        if whose == "runtime" and values.get("PRODUCTION_SLACK_SIGN_IN") == "1":
            raise DeploymentError(
                "runtime environment turns on production sign-in without FORWARDED_ALLOW_IPS "
                "(the gateway's address as the API sees it; docs/HW3-M2-GATEWAY-AUTH.md)"
            )
        return
    entries = [item.strip() for item in raw.split(",")]
    if not raw.strip() or any(not item for item in entries):
        raise DeploymentError(f"{whose} FORWARDED_ALLOW_IPS is empty or has an empty entry")
    for item in entries:
        try:
            address = ipaddress.ip_address(item)
        except ValueError:
            raise DeploymentError(
                f"{whose} FORWARDED_ALLOW_IPS must list exact IP addresses: no wildcard, name or network"
            ) from None
        if address.is_unspecified or address.is_multicast:
            raise DeploymentError(f"{whose} FORWARDED_ALLOW_IPS lists an address that can never be a gateway")


def refuse_unsafe_settings(values: Mapping[str, str], whose: str) -> None:
    """Compose overrides these; a file that disagrees is still a mistake."""
    refuse_unsafe_proxy_trust(values, whose)
    if values.get("ENV", "production") != "production":
        raise DeploymentError(f"{whose} environment sets ENV to something other than production")
    if values.get("AUTH_MODE", "session") != "session":
        raise DeploymentError(f"{whose} environment selects development sign-in")
    enabled = [name for name in LOCAL_ONLY_FLAGS if values.get(name) == "1"]
    if enabled:
        raise DeploymentError(f"{whose} environment enables local-only features: {', '.join(enabled)}")
    if "RELEASE" in values:
        raise DeploymentError(f"{whose} environment sets RELEASE, which the release provides")


def validate_agent_runtime(config: DeploymentConfig) -> dict[str, str]:
    if config.agent_env_path is None:
        raise DeploymentError("the agent environment file is required")
    values = parse_env_file(config.agent_env_path)
    refuse_unsafe_settings(values, "agent")
    require_database_role(values, "docstore_agent", "agent")
    leaked = sorted(name for name in values if name.startswith(PROVIDER_PREFIXES))
    if leaked:
        raise DeploymentError(f"agent environment holds provider settings: {', '.join(leaked)}")
    provider = values.get("AGENT_MODEL_PROVIDER", "fake")
    keys = {"fake": None, "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
    if provider not in keys:
        raise DeploymentError("agent environment selects an unsupported model provider")
    key = keys[provider]
    if key and not (values.get("AGENT_MODEL_NAME") and values.get(key)):
        raise DeploymentError(f"agent environment needs AGENT_MODEL_NAME and {key}")
    return values


# Never in the Slack bot's file: it holds Slack's signing secret, its own secret and the gateway's URLs, nothing else.
SLACK_FORBIDDEN_PREFIXES = (
    "DROPBOX_", "TRELLO_", "TEAM5_", "GOOGLE_", "TOKEN_ENCRYPTION_KEY", "ANTHROPIC_", "OPENAI_", "AGENT_",
)
SLACK_OWN_SECRETS = ("SLACK_SIGNING_SECRET", "SLACK_BOT_API_SECRET")


def validate_slack_runtime(config: DeploymentConfig, runtime: Mapping[str, str]) -> dict[str, str]:
    """The bot's env file, checked against the API's. Values are never quoted in the messages."""
    if config.slack_env_path is None:
        return {}
    values = parse_env_file(config.slack_env_path)
    refuse_unsafe_settings(values, "slack")
    leaked = sorted(
        name for name in values
        if name == "DATABASE_URL" or name.startswith(SLACK_FORBIDDEN_PREFIXES)
        or (name.startswith("SLACK_") and name not in SLACK_OWN_SECRETS)
    )
    if leaked:
        raise DeploymentError(f"slack environment holds settings that are not the bot's: {', '.join(leaked)}")
    for name in ("DOCBOT_TOKEN_URL", "DOCBOT_DEV_SIGN_IN"):
        if name in values:
            raise DeploymentError(f"slack environment sets {name}, which compose.production.yaml sets")
    if len(values.get("SLACK_SIGNING_SECRET", "")) < 16:
        raise DeploymentError("slack environment needs SLACK_SIGNING_SECRET")
    if len(values.get("SLACK_BOT_API_SECRET", "")) < 32:
        raise DeploymentError("slack environment needs SLACK_BOT_API_SECRET of at least 32 characters")
    for name in SLACK_OWN_SECRETS:
        if not hmac.compare_digest(values[name].encode(), runtime.get(name, "").encode()):
            raise DeploymentError(f"the API's runtime environment does not hold the same {name} as the bot's")
    if runtime.get("PRODUCTION_SLACK_SIGN_IN") != "1":
        raise DeploymentError("the Slack bot needs production sign-in in the API's runtime environment")
    if "SLACK_BOT_PEER_ADDRESSES" in runtime:
        raise DeploymentError("the API's runtime environment sets SLACK_BOT_PEER_ADDRESSES, which compose.slack.yaml sets")
    if SLACK_BOT_ADDRESS in [item.strip() for item in runtime.get("FORWARDED_ALLOW_IPS", "").split(",")]:
        raise DeploymentError("the API's FORWARDED_ALLOW_IPS trusts the Slack bot's address; it must not")
    origin = runtime.get("PRODUCTION_AUTH_ORIGIN", "").rstrip("/")
    api_url = values.get("DOCBOT_API_URL", "").rstrip("/")
    parts = urllib.parse.urlsplit(api_url)
    if not origin or api_url != origin or parts.scheme != "https" or parts.path or parts.query:
        raise DeploymentError("slack environment's DOCBOT_API_URL must be the API's production origin (the HTTPS gateway)")
    if values.get("DOCBOT_AGENT_URL", "").rstrip("/") != api_url + "/agent":
        raise DeploymentError("slack environment's DOCBOT_AGENT_URL must be the gateway's /agent")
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
    refuse_unsafe_settings(values, "runtime")
    require_database_role(values, "docstore_app", "runtime")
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


def secret_file_sha256(config: DeploymentConfig, path: Path) -> str:
    """The digest of a secret file the environment names, without reading it into this process if it is not ours.

    Secret files belong to the container user (10001, mode 0400, in a root-owned 0711 directory: docs/DEPLOYMENT.md),
    so the operator account running this tool cannot open them. Production's first digest deployment (run
    47035316589) stopped here with "required compatibility file is unreadable". With --docker-sudo the tool already
    acts through non-interactive sudo, so it asks `sudo -n sha256sum` for the digest only; the contents are never read
    here or printed.
    """
    try:
        return sha256_file(path)
    except DeploymentError:
        if not config.docker_sudo:
            raise
    try:
        result = subprocess.run(
            ["sudo", "-n", "sha256sum", "--", str(path)],
            capture_output=True, text=True, timeout=config.command_timeout, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeploymentError("required compatibility file is unreadable") from exc
    fields = result.stdout.split()
    if result.returncode != 0 or not fields or not re.fullmatch(r"[0-9a-f]{64}", fields[0]):
        raise DeploymentError("required compatibility file is unreadable")
    return fields[0]


def runtime_fingerprint(
    config: DeploymentConfig, runtime: Mapping[str, str], path: Path | None = None
) -> str:
    """Keyed digest over one environment file and the secret files it names.

    Comment and blank-line edits are ignored. Any other change to the file,
    including quoting or order, counts as a different configuration.
    """
    try:
        text = (path or config.runtime_env_path).read_text(encoding="utf-8")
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
        referenced[value] = secret_file_sha256(config, config.secrets_dir.joinpath(*relative.parts))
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


# Compared by their relationship (is the target's schema part of this release's
# migration history?), not for equality.
DATABASE_FIELDS = ("database_schema_version", "migration_version", "database_revisions")


def compatibility_id(record: Mapping[str, Any]) -> str:
    content = {key: value for key, value in record.items() if key != "compatibility_id"}
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def compatibility_record(
    config: DeploymentConfig,
    runtime: Mapping[str, str],
    database: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Record non-secret controls required to run either release safely.

    `database` carries the release image's schema head and revision history,
    which are known only once the image has been pulled.
    """
    agent = validate_agent_runtime(config)
    assert config.agent_env_path is not None
    head = database.get("database_schema_version") if database else None
    record: dict[str, Any] = {
        "schema_version": 3,
        "compose_contract_version": 2,
        "compose_file_sha256": sha256_file(config.compose_path),
        "runtime_environment_path": str(config.runtime_env_path.resolve()),
        "runtime_variable_names": sorted(runtime),
        "runtime_configuration_fingerprint": runtime_fingerprint(config, runtime),
        "agent_environment_path": str(config.agent_env_path.resolve()),
        "agent_variable_names": sorted(agent),
        "agent_configuration_fingerprint": runtime_fingerprint(config, agent, config.agent_env_path),
        "calendar_implementation": runtime.get("CALENDAR_IMPL", "fake"),
        "tracker_implementation": runtime.get("TRACKER_IMPL", "fake"),
        "model_provider": agent.get("AGENT_MODEL_PROVIDER", "fake"),
        "secrets_directory": str(config.secrets_dir.resolve()),
        "project_name": config.project_name,
        "service_name": config.service_name,
        "container_name": config.container_name,
        "host_port": config.host_port,
        "container_port": 8000,
        "agent_container_name": config.agent_container_name,
        "agent_port": config.agent_port,
        "container_user": "10001:10001",
        "target_platform": "linux/amd64",
        "database_schema_version": head,
        "migration_version": head,
        "database_revisions": list(database.get("database_revisions", [])) if database else [],
        "services": [service.name for service in release_services(config)],
    }
    if config.slack_env_path is not None:
        # Only with the bot: without it the record is exactly what it was before the bot existed, so releases
        # recorded then stay compatible.
        slack = validate_slack_runtime(config, runtime)
        validate_slack_compose_source(slack_compose_path(config))
        record.update({
            "slack_compose_file_sha256": sha256_file(slack_compose_path(config)),
            "slack_environment_path": str(config.slack_env_path.resolve()),
            "slack_variable_names": sorted(slack),
            "slack_configuration_fingerprint": runtime_fingerprint(config, slack, config.slack_env_path),
            "slack_container_name": config.slack_container_name,
            "slack_port": config.slack_port,
        })
    record["compatibility_id"] = compatibility_id(record)
    return record


def database_fields(compatibility: Mapping[str, Any]) -> dict[str, Any]:
    return {key: compatibility[key] for key in DATABASE_FIELDS if key in compatibility}


def verify_rollback_compatibility(
    target: Mapping[str, Any], current: Mapping[str, Any]
) -> None:
    recorded = target.get("compatibility")
    if not isinstance(recorded, dict):
        raise DeploymentError("known-good release has no rollback compatibility evidence")
    if not recorded.get("runtime_configuration_fingerprint"):
        raise DeploymentError("known-good release has no runtime configuration value evidence")
    # Rolling back leaves the schema as it is. That is only safe when the
    # target's revision is an earlier point of the same additive history.
    revisions = current.get("database_revisions") or []
    for key in ("database_schema_version", "migration_version"):
        if recorded.get(key) not in revisions:
            raise DeploymentError(
                "known-good release's schema revision is not part of this release's migration "
                "history; schema-changing releases outside that history are not supported"
            )
    differing = sorted(
        key
        for key in set(recorded) | set(current)
        if key not in (*DATABASE_FIELDS, "compatibility_id") and recorded.get(key) != current.get(key)
    )
    if recorded.get("compatibility_id") != compatibility_id(recorded):
        differing = differing or ["compatibility_id"]
    if differing:
        raise DeploymentError(
            "known-good release is incompatible with current runtime configuration "
            f"(differs: {', '.join(differing)})"
        )


def environment_map(value: Any) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, list) or not all(
        isinstance(item, str) and "=" in item for item in value
    ):
        raise DeploymentError("Docker returned an invalid environment listing")
    return dict(item.split("=", 1) for item in value)


def validate_slack_compose_source(path: Path) -> None:
    """The overlay that adds the bot: no build, the release digest, uid 10001, its own env file, the API's restriction."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise DeploymentError("the Slack bot's Compose file is missing or unreadable") from exc
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    if re.search(r"^\s*build\s*:", code, re.MULTILINE):
        raise DeploymentError("the Slack bot's Compose file must not contain a build configuration")
    required = (
        "${DOCSTORE_IMAGE:?", "pull_policy: never", 'user: "10001:10001"', "${DOCSTORE_SLACK_ENV_FILE:?",
        f"SLACK_BOT_PEER_ADDRESSES: {SLACK_BOT_ADDRESS}", "read_only: true",
    )
    if any(item not in text for item in required):
        raise DeploymentError("the Slack bot's Compose file is missing a required safety control")


def validate_compose_source(path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise DeploymentError("production Compose file is unreadable") from exc
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    if re.search(r"^\s*build\s*:", code, re.MULTILINE):
        raise DeploymentError("production Compose must not contain a build configuration")
    required = (
        "${DOCSTORE_IMAGE:?", "pull_policy: never", 'user: "10001:10001"', "read_only: true",
        "${DOCSTORE_AGENT_ENV_FILE:?", "ENV: production", "AUTH_MODE: session",
    )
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


def capture_container(docker: Docker, name: str, container_port: int = 8000) -> dict[str, Any]:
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
        "port_bindings": ports.get(f"{container_port}/tcp"),
    }


def validate_container_ownership(
    config: DeploymentConfig,
    observed: dict[str, Any],
    *,
    require_running: bool = True,
    service_name: str | None = None,
) -> str:
    if not observed.get("present"):
        return "absent"
    if require_running and not observed.get("running"):
        raise DeploymentError("existing application container is not running")
    expected_service = service_name or config.service_name
    if observed.get("compose_service") != expected_service or observed.get("compose_oneoff") == "True":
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
    config: DeploymentConfig, image_reference: str, path: Path, release: str = "unknown"
) -> None:
    values = {
        "DOCSTORE_IMAGE": image_reference,
        "DOCSTORE_ENV_FILE": str(config.runtime_env_path.resolve()),
        "DOCSTORE_SECRETS_DIR": str(config.secrets_dir.resolve()),
        "DOCSTORE_HOST_PORT": str(config.host_port),
        "DOCSTORE_CONTAINER_NAME": config.container_name,
        "DOCSTORE_AGENT_ENV_FILE": str(config.agent_env_path.resolve()) if config.agent_env_path else "",
        "DOCSTORE_AGENT_PORT": str(config.agent_port),
        "DOCSTORE_AGENT_CONTAINER_NAME": config.agent_container_name,
        "DOCSTORE_RELEASE": release,
    }
    if config.slack_env_path is not None:
        values.update({
            "DOCSTORE_SLACK_ENV_FILE": str(config.slack_env_path.resolve()),
            "DOCSTORE_SLACK_PORT": str(config.slack_port),
            "DOCSTORE_SLACK_CONTAINER_NAME": config.slack_container_name,
        })
    if any("\n" in value or "\r" in value or "\x00" in value for value in values.values()):
        raise DeploymentError("Compose interpolation value is malformed")
    write_text_atomic(path, "".join(f"{key}={value}\n" for key, value in values.items()))


def compose_args(config: DeploymentConfig, interpolation_path: Path) -> list[str]:
    overlay = ["--file", str(slack_compose_path(config))] if config.slack_env_path is not None else []
    return [
        "compose", "--project-name", config.project_name, "--file", str(config.compose_path), *overlay,
        "--env-file", str(interpolation_path),
    ]


def require_slack_image(docker: Docker, config: DeploymentConfig, reference: str) -> None:
    """The Slack bot runs only from an image that contains it, so a rollback to an older image never starts it."""
    if config.slack_env_path is None:
        return
    image = docker_json(docker.run("image", "inspect", reference), "image inspection")
    labels = object_dict(object_dict(image.get("Config")).get("Labels"))
    if labels.get(SLACK_IMAGE_LABEL) != "1":
        raise DeploymentError(
            "this release's image does not contain the Slack bot: remove the Slack env file, or deploy a release that has it"
        )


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
    for spec in release_services(config):
        service = object_dict(services.get(spec.name))
        if not service or "build" in service:
            raise DeploymentError("rendered Compose service is missing or contains a build")
        if service.get("image") != image_reference or service.get("pull_policy") != "never":
            raise DeploymentError("rendered Compose image identity is not immutable")
        if service.get("container_name") != spec.container_name or str(service.get("user")) != "10001:10001":
            raise DeploymentError("rendered Compose container identity or user is unsafe")
        expected_port = {
            "mode": "ingress", "target": spec.container_port, "published": str(spec.host_port),
            "protocol": "tcp", "host_ip": "127.0.0.1",
        }
        if service.get("ports") != [expected_port]:
            raise DeploymentError("rendered Compose port is not loopback-only")
        environment = object_dict(service.get("environment"))
        if environment.get("ENV") != "production" or environment.get("AUTH_MODE") != "session":
            raise DeploymentError("rendered Compose does not force production sign-in settings")
        limit = spec.mem_limit_bytes
        if service.get("pids_limit") != spec.pids_limit or service.get("mem_limit") not in {limit, str(limit)}:
            raise DeploymentError("rendered Compose resource limits are missing")
    volumes = object_dict(services.get(config.service_name)).get("volumes")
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
    if object_dict(services.get(config.agent_service_name)).get("volumes"):
        raise DeploymentError("rendered Compose gives the agent a volume")
    slack = object_dict(services.get(config.slack_service_name))
    api_environment = object_dict(object_dict(services.get(config.service_name)).get("environment"))
    if config.slack_env_path is None:
        # Without --slack-env the overlay is not read: two services, as before.
        if slack or "SLACK_BOT_PEER_ADDRESSES" in api_environment:
            raise DeploymentError("rendered Compose contains the Slack bot although it is off")
        return
    slack_networks = object_dict(slack.get("networks"))
    if (
        api_environment.get("SLACK_BOT_PEER_ADDRESSES") != SLACK_BOT_ADDRESS
        or object_dict(slack_networks.get("slack-api")).get("ipv4_address") != SLACK_BOT_ADDRESS
    ):
        raise DeploymentError("rendered Compose does not restrict the Slack bot's address at the API")
    if slack.get("volumes"):
        raise DeploymentError("rendered Compose gives the Slack bot a volume")
    if set(object_dict(slack.get("networks"))) != SLACK_NETWORKS:
        raise DeploymentError("rendered Compose puts the Slack bot on a network other than slack-api and slack-egress")
    environment = object_dict(slack.get("environment"))
    if environment.get("DOCBOT_TOKEN_URL") != SLACK_TOKEN_URL or environment.get("DOCBOT_DEV_SIGN_IN") != "0":
        raise DeploymentError("rendered Compose does not fix the Slack bot's token address and sign-in")
    if slack.get("read_only") is not True:
        raise DeploymentError("rendered Compose gives the Slack bot a writable root file system")


def verify_running_target(
    docker: Docker,
    config: DeploymentConfig,
    *,
    image_reference: str,
    image_id: str,
    revision: str | None,
    service: Service | None = None,
) -> dict[str, Any]:
    spec = service or api_service(config)
    data = docker_json(docker.run("container", "inspect", spec.container_name), "running container inspection")
    state = object_dict(data.get("State"))
    container_config = object_dict(data.get("Config"))
    labels = object_dict(container_config.get("Labels"))
    ports = object_dict(object_dict(data.get("NetworkSettings")).get("Ports"))
    expected_binding = {"HostIp": "127.0.0.1", "HostPort": str(spec.host_port)}
    checks = (
        (state.get("Running") is True, "candidate container is not running"),
        (data.get("Image") == image_id, "running container image ID does not match the tested image"),
        (container_config.get("Image") == image_reference, "running container was not created from the expected image reference"),
        (labels.get("com.docker.compose.project") == config.project_name, "running container has unexpected Compose project ownership"),
        (labels.get("com.docker.compose.service") == spec.name, "running container has unexpected Compose service ownership"),
        (str(container_config.get("User", "")).split(":", 1)[0] == "10001", "running container is not configured as uid 10001"),
        (ports.get(f"{spec.container_port}/tcp") == [expected_binding], "application port is not bound only to the expected loopback address"),
    )
    for passed, message in checks:
        if not passed:
            raise DeploymentError(f"{spec.name}: {message}")
    if revision is not None and labels.get("org.opencontainers.image.revision") != revision:
        raise DeploymentError(f"{spec.name}: running container revision label does not match the release")
    return {
        "container_id": data.get("Id"), "image_id": data.get("Image"),
        "image_reference": container_config.get("Image"),
        "revision": labels.get("org.opencontainers.image.revision"),
        "compose_project": labels.get("com.docker.compose.project"),
        "compose_service": labels.get("com.docker.compose.service"),
        "host_port": spec.host_port, "running": True,
    }


def verify_running_services(
    docker: Docker,
    config: DeploymentConfig,
    services: Sequence[Service],
    *,
    image_reference: str,
    image_id: str,
    revision: str | None,
) -> dict[str, Any]:
    """Every service of the release. The API's facts stay at the top level."""
    found = {
        spec.name: verify_running_target(
            docker, config, image_reference=image_reference, image_id=image_id,
            revision=revision, service=spec,
        )
        for spec in services
    }
    primary = dict(found[config.service_name])
    if len(found) > 1:
        primary["companions"] = {name: value for name, value in found.items() if name != config.service_name}
    return primary


def verify_running_container(
    docker: Docker, config: DeploymentConfig, manifest: ReleaseManifest
) -> dict[str, Any]:
    return verify_running_services(
        docker,
        config,
        release_services(config),
        image_reference=manifest.image_reference,
        image_id=manifest.image_id,
        revision=manifest.git_commit_sha,
    )


REPORT_COMPOSE_NAME = "compose-report.yaml"


def report_compose_override(config: DeploymentConfig) -> Path:
    """A Compose file, last on the command line, that puts the one-off report container on the database network only.

    The API service has a fixed address on agent-api (10.254.254.2). `compose run` gives a one-off container the
    service's networks, address included, and Docker refuses it while the running API holds that address ("Address
    already in use"), so deploy, rebaseline and rollback all failed whenever such an API was up. The report needs
    the database and nothing else.
    """
    path = config.state_dir / REPORT_COMPOSE_NAME
    write_text_atomic(
        path, f"services:\n  {config.service_name}:\n    networks: !override\n      backend: {{}}\n"
    )
    return path


def database_report(
    docker: Docker, config: DeploymentConfig, base: Sequence[str]
) -> dict[str, Any]:
    """Ask a one-off container of the release image about its schema and database."""
    result = docker.run(
        *base, "--file", str(report_compose_override(config)),
        "run", "--rm", "--no-deps", "-T", config.service_name,
        "python", "-m", "app.db.schema", "--database",
        env=sanitized_compose_process_environment(), check=False,
    )
    lines = result.stdout.strip().splitlines()
    try:
        report: Any = json.loads(lines[-1]) if lines else None
    except json.JSONDecodeError:
        report = None
    if not isinstance(report, dict) or not isinstance(report.get("revisions"), list):
        raise DeploymentError("the release image could not report its database schema")
    if result.returncode != 0 or "state" not in report:
        raise DeploymentError("the database is not reachable from the release image")
    return report


def require_database_at(report: Mapping[str, Any], allowed: Sequence[str]) -> None:
    state = str(report.get("state"))
    if state not in allowed:
        raise DeploymentError(
            f"the database schema is {state} for this release; prepare it first "
            "(scripts/release_data.sh)"
        )


def database_of(report: Mapping[str, Any]) -> dict[str, Any]:
    head = report.get("head")
    return {
        "database_schema_version": head,
        "migration_version": head,
        "database_revisions": list(report["revisions"]),
    }


def http_probe(url: str, timeout: float) -> tuple[int, dict[str, Any]]:
    """Status and JSON body. A 404 is an answer, not a failure."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body: Any = json.load(response)
            return response.status, body if isinstance(body, dict) else {}
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return 404, {}
        raise DeploymentError(f"readiness request failed for {url.rsplit('/', 1)[-1] or 'root'}") from exc
    except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
        raise DeploymentError(f"readiness request failed for {url.rsplit('/', 1)[-1] or 'root'}") from exc


def http_json(url: str, timeout: float) -> dict[str, Any]:
    status, body = http_probe(url, timeout)
    if status != 200:
        raise DeploymentError(f"readiness request failed for {url.rsplit('/', 1)[-1] or 'root'}")
    return body


def wait_for_readiness(host_port: int, timeout: int) -> None:
    """Liveness, readiness and the root route of one service on loopback.

    404 is accepted for `/health/ready` and `/` only: the Milestone 1 image has
    no readiness route and the agent has no root route. Which image is running
    is verified separately, by its identity.
    """
    deadline = time.monotonic() + timeout
    last_error: DeploymentError | None = None
    while time.monotonic() < deadline:
        try:
            base = f"http://127.0.0.1:{host_port}"
            health = http_json(f"{base}/health", 3)
            ready_status, ready = http_probe(f"{base}/health/ready", 12)
            root_status, root = http_probe(f"{base}/", 3)
            if (
                health == {"status": "ok"}
                and (ready_status == 404 or ready.get("status") == "ok")
                and (root_status == 404 or root.get("status") == "ok")
            ):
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


def verify_observed_companions(
    config: DeploymentConfig,
    companions: Mapping[str, Mapping[str, Any]],
    known_good: Mapping[str, Any] | None,
) -> None:
    """The agent (and the Slack bot) must be exactly what the recorded known-good release runs."""
    expected_names = {spec.name for spec in target_services(config, known_good)} if known_good else set()
    for name, observed in companions.items():
        if name not in expected_names:
            if observed.get("present"):
                raise DeploymentError(f"a {name} container exists that no known-good release recorded")
            continue
        assert known_good is not None
        if (
            observed.get("running") is not True
            or observed.get("image_id") != known_good.get("image_id")
            or observed.get("image_reference") != rollback_image_reference(known_good)
            or observed.get("compose_project") != config.project_name
        ):
            raise DeploymentError(f"running {name} container does not match known-good state")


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
        "external_checks": external_checks_record(config),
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
            register_secrets(runner, runtime, validate_agent_runtime(config))
        failed_release = object_dict(attempt.get("compatibility"))
        verify_rollback_compatibility(
            target, compatibility_record(config, runtime, database_fields(failed_release))
        )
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
            legacy = target.get("kind") == "legacy_compose_baseline"
            revision = None if legacy else str(target["git_commit_sha"])
            write_compose_interpolation(config, reference, interpolation, revision or "legacy")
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
            if not legacy:
                # The schema stays as it is. A newer one is served; an older or
                # unreachable one is not.
                require_database_at(database_report(docker, config, base), ("current", "ahead"))
            wanted = target_services(config, target)
            pending: list[Service] = []
            for spec in every_service(config):
                current = capture_container(docker, spec.container_name, spec.container_port)
                keep = spec in wanted
                already_target = False
                if current.get("present"):
                    validate_container_ownership(
                        config, current, require_running=False, service_name=spec.name
                    )
                    already_target = (
                        keep
                        and current.get("image_id") == target.get("image_id")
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
                if keep and not already_target:
                    pending.append(spec)
            if pending:
                docker.run(
                    *base,
                    "up",
                    "--detach",
                    "--no-build",
                    "--no-deps",
                    *(spec.name for spec in pending),
                    env=sanitized_compose_process_environment(),
                )
            running = verify_running_services(
                docker,
                config,
                wanted,
                image_reference=reference,
                image_id=str(target["image_id"]),
                revision=revision,
            )
            for spec in wanted:
                readiness(spec.host_port, config.readiness_timeout)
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
            manifest = load_release(config)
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
            agent_runtime = validate_agent_runtime(config)
            compatibility = compatibility_record(config, runtime)
            candidate["kind"] = "registry_release"
            if config.rehearsal:
                candidate["rehearsal"] = True
                attempt["rehearsal"] = True
            candidate["compatibility"] = compatibility
            attempt["compatibility"] = compatibility
            write_json_atomic(config.state_dir / "candidate.json", candidate)
            write_json_atomic(attempt_path, attempt)
            if isinstance(active_runner, CommandRunner):
                register_secrets(active_runner, runtime, agent_runtime)
            validate_host_resources(config)

            with isolated_docker_config(manifest.image_repository, config.registry_auth, active_runner) as docker_config:
                docker = Docker(active_runner, docker_config, sudo=config.docker_sudo, timeout=config.command_timeout)
                phase = "inspect_existing"
                observed = capture_container(docker, config.container_name)
                ownership = validate_container_ownership(config, observed)
                observed.update({"ownership": ownership, "recorded_at": utc_now()})
                # Every companion, the Slack bot included even when this release does not run it: one left from
                # an earlier release is removed with the rest, never left running against a newer API.
                companions = {
                    companion.name: capture_container(
                        docker, companion.container_name, companion.container_port
                    )
                    for companion in every_service(config)[1:]
                }
                for name, found in companions.items():
                    if found.get("present") and validate_container_ownership(
                        config, found, service_name=name
                    ) != "production":
                        raise DeploymentError(f"existing {name} container has unexpected Compose project ownership")
                observed["companions"] = companions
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
                require_slack_image(docker, config, manifest.image_reference)

                interpolation = history_dir(config) / "compose.interpolation.env"
                write_compose_interpolation(
                    config, manifest.image_reference, interpolation, manifest.git_commit_sha
                )
                base = compose_args(config, interpolation)
                phase = "compose_validation"
                rendered = docker.run(
                    *base, "config", "--no-env-resolution", "--format", "json",
                    env=sanitized_compose_process_environment(),
                )
                validate_rendered_compose(config, manifest.image_reference, rendered)

                # Before anything is replaced: the database must already be at
                # exactly this release's schema head.
                phase = "database"
                report = database_report(docker, config, base)
                require_database_at(report, ("current",))
                compatibility = compatibility_record(config, runtime, database_of(report))
                candidate["compatibility"] = compatibility
                attempt["compatibility"] = compatibility
                write_json_atomic(config.state_dir / "candidate.json", candidate)
                write_json_atomic(attempt_path, attempt)

                known_good_path = config.state_dir / "known-good.json"
                known_good = read_json_object(known_good_path, "known-good release") if known_good_path.exists() else None
                if known_good is not None:
                    require_same_kind(config, known_good)
                verify_observed_companions(config, companions, known_good)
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
                existing = {config.service_name: observed, **companions}
                for spec in every_service(config):
                    before = existing[spec.name]
                    if not before.get("present"):
                        continue
                    current = capture_container(docker, spec.container_name, spec.container_port)
                    if current.get("container_id") != before.get("container_id"):
                        raise DeploymentError("existing container changed after pre-replacement verification")
                    docker.run("container", "stop", "--time", "30", str(before["container_id"]))
                    docker.run("container", "rm", str(before["container_id"]))
                docker.run(
                    *base, "up", "--detach", "--no-build", "--no-deps",
                    *(spec.name for spec in release_services(config)),
                    env=sanitized_compose_process_environment(),
                )
                phase = "running_identity"
                running = verify_running_container(docker, config, manifest)
                phase = "readiness"
                for spec in release_services(config):
                    readiness(spec.host_port, config.readiness_timeout)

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
        running = verify_running_services(
            docker,
            config,
            target_services(config, target),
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
            "external_checks": external_checks_record(config),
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
    if (
        running.get("container_id") != expected_running.get("container_id")
        or running.get("companions") != expected_running.get("companions")
    ):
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
        manifest = load_release(config)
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
        manifest = load_release(config)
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

        manifest = load_release(config)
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


def register_secrets(
    runner: CommandRunner, *environments: Mapping[str, str]
) -> None:
    for values in environments:
        for key in CREDENTIAL_KEYS:
            runner.add_secret(values.get(key, ""))


def rebaseline_release(
    config: DeploymentConfig,
    confirm: str,
    *,
    runner: Runner | None = None,
    readiness: Callable[[int, int], None] = wait_for_readiness,
) -> dict[str, Any]:
    """Recreate the known-good release with the current configuration.

    The authorized way to change runtime settings, secrets or the Compose file
    once a release is recorded. The operator names the compatibility evidence
    being replaced. The record changes only after the recreated containers are
    verified; if they are not, restore the previous files and run it again.
    """
    active_runner = runner or CommandRunner()
    config.state_dir.mkdir(parents=True, exist_ok=True)
    with DeploymentLock(config.state_dir / "deployment.lock"):
        ensure_no_reservation(config)
        path = config.state_dir / "known-good.json"
        if not path.exists():
            raise DeploymentError("there is no known-good release to re-baseline")
        known_good = read_json_object(path, "known-good release")
        require_same_kind(config, known_good)
        previous = object_dict(known_good.get("compatibility"))
        if not confirm or confirm != previous.get("compatibility_id"):
            raise DeploymentError(
                "confirmation does not name the recorded compatibility id; nothing was changed"
            )
        validate_compose_source(config.compose_path)
        runtime = validate_runtime(config)
        agent_runtime = validate_agent_runtime(config)
        if isinstance(active_runner, CommandRunner):
            register_secrets(active_runner, runtime, agent_runtime)
        legacy = known_good.get("kind") == "legacy_compose_baseline"
        revision = None if legacy else str(known_good["git_commit_sha"])
        with isolated_docker_config(
            config.authorized_repository, config.registry_auth, active_runner
        ) as docker_config:
            docker = Docker(active_runner, docker_config, sudo=config.docker_sudo, timeout=config.command_timeout)
            reference, _source = verify_rollback_image(docker, known_good)
            interpolation = history_dir(config) / "rebaseline.interpolation.env"
            write_compose_interpolation(config, reference, interpolation, revision or "legacy")
            base = compose_args(config, interpolation)
            rendered = docker.run(
                *base, "config", "--no-env-resolution", "--format", "json",
                env=sanitized_compose_process_environment(),
            )
            validate_rendered_compose(config, reference, rendered)
            database = database_fields(previous)
            if not legacy:
                report = database_report(docker, config, base)
                require_database_at(report, ("current", "ahead"))
                database = database_of(report)
            compatibility = compatibility_record(config, runtime, database)
            if legacy:
                if config.slack_env_path is not None:
                    raise DeploymentError("the Milestone 1 baseline cannot run the Slack bot; remove the Slack env file")
                wanted = target_services(config, known_good)
            else:
                # Re-baselining records the current configuration, so it also decides what runs: turning the
                # Slack bot on or off is a configuration change like any other.
                require_slack_image(docker, config, reference)
                wanted = release_services(config)
            for spec in every_service(config):
                current = capture_container(docker, spec.container_name, spec.container_port)
                if current.get("present"):
                    validate_container_ownership(config, current, require_running=False, service_name=spec.name)
                    if current.get("compose_project") != config.project_name:
                        raise DeploymentError("re-baselining applies only to containers a release created")
                    if spec not in wanted:
                        docker.run("container", "stop", "--time", "30", str(current["container_id"]))
                        docker.run("container", "rm", str(current["container_id"]))
            write_json_once(
                history_dir(config) / "rebaseline.json",
                {
                    "deployment_id": config.deployment_id, "image_reference": reference,
                    "previous_compatibility": previous, "new_compatibility": compatibility,
                    "recorded_at": utc_now(),
                },
            )
            docker.run(
                *base, "up", "--detach", "--no-build", "--no-deps", "--force-recreate",
                *(spec.name for spec in wanted), env=sanitized_compose_process_environment(),
            )
            running = verify_running_services(
                docker, config, wanted, image_reference=reference,
                image_id=str(known_good["image_id"]), revision=revision,
            )
            for spec in wanted:
                readiness(spec.host_port, config.readiness_timeout)
        known_good.update(
            {"compatibility": compatibility, "running": running, "rebaselined_by": config.deployment_id,
             "updated_at": utc_now()}
        )
        write_json_atomic(path, known_good)
        write_json_atomic(config.state_dir / "current.json", known_good)
        return {"deployment_id": config.deployment_id, "result": "rebaselined",
                "compatibility_id": compatibility["compatibility_id"]}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("deploy", "finalize", "fail", "recover", "rebaseline"))
    # Required for every mode except rebaseline, which uses the known-good record.
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--trusted-origin", type=Path)
    parser.add_argument("--compose-file", type=Path, required=True)
    parser.add_argument("--runtime-env", type=Path, required=True)
    parser.add_argument("--secrets-dir", type=Path, required=True)
    parser.add_argument("--agent-env", type=Path, required=True)
    parser.add_argument("--agent-container-name", default="document-storage-agent")
    parser.add_argument("--agent-port", type=int, default=8001)
    parser.add_argument("--slack-env", type=Path,
                        help="the optional Slack bot's env file; without it the bot does not run and is removed")
    parser.add_argument("--slack-container-name", default="document-storage-slack")
    parser.add_argument("--slack-port", type=int, default=8002)
    parser.add_argument("--confirm", help="rebaseline: the compatibility id being replaced")
    parser.add_argument(
        "--rehearsal", action="store_true",
        help="manual rehearsal: accept a labelled rehearsal manifest from a registry on this host",
    )
    parser.add_argument(
        "--external-checks-source", choices=sorted(EXTERNAL_CHECK_RECORDS),
        help="who ran the external checks before finalize/recover; recorded as stated, never verified. "
        "protected_workflow is for the deployment workflow only and is refused with --rehearsal",
    )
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
    if any(port < 1 or port > 65535 for port in (args.host_port, args.agent_port, args.slack_port)):
        raise DeploymentError("host port is invalid")
    if len({args.host_port, args.agent_port, args.slack_port}) != 3:
        raise DeploymentError("the API, agent and Slack bot need different ports")
    if args.rehearsal and args.external_checks_source == "protected_workflow":
        raise DeploymentError("a manual rehearsal has no protected workflow; use --external-checks-source operator_manual")
    if args.mode != "rebaseline" and not (args.manifest and args.trusted_origin):
        raise DeploymentError(f"{args.mode} needs --manifest and --trusted-origin")
    for name in (args.agent_container_name, args.slack_container_name):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name):
            raise DeploymentError("container name is invalid")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", args.container_name):
        raise DeploymentError("container name is invalid")
    for attribute in ("project_name", "legacy_project_name"):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", getattr(args, attribute)):
            raise DeploymentError(f"{attribute.replace('_', ' ')} is invalid")
    for name in ("readiness_timeout", "command_timeout", "min_free_disk_mb", "min_available_memory_mb"):
        if getattr(args, name) < 1:
            raise DeploymentError(f"{name.replace('_', ' ')} must be positive")
    return DeploymentConfig(
        manifest_path=args.manifest or Path(), origin_path=args.trusted_origin or Path(),
        compose_path=args.compose_file, agent_env_path=args.agent_env,
        agent_container_name=args.agent_container_name, agent_port=args.agent_port,
        slack_env_path=args.slack_env, slack_container_name=args.slack_container_name, slack_port=args.slack_port,
        runtime_env_path=args.runtime_env, secrets_dir=args.secrets_dir, state_dir=args.state_dir,
        authorized_repository=args.authorized_image_repository, deployment_id=args.deployment_id,
        project_name=args.project_name, legacy_project_name=args.legacy_project_name,
        container_name=args.container_name, host_port=args.host_port,
        readiness_timeout=args.readiness_timeout, command_timeout=args.command_timeout,
        min_free_disk_mb=args.min_free_disk_mb,
        min_available_memory_mb=args.min_available_memory_mb, docker_sudo=args.docker_sudo,
        registry_auth=auth, allow_unknown_memory=args.allow_unknown_memory,
        docker_storage_path=args.docker_storage_path,
        rehearsal=args.rehearsal, external_checks_source=args.external_checks_source,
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
        elif args.mode == "rebaseline":
            if args.failure_kind or not args.confirm:
                raise DeploymentError("rebaseline needs --confirm and no failure kind")
            outcome = rebaseline_release(config, args.confirm)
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
