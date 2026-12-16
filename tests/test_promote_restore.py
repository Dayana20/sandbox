"""
    scripts/db/promote_restore.sh, run unchanged against a fake `docker` that
    keeps containers and volumes in a JSON file and can be told to fail.
    Regression tests for the switch-over found in the independent recovery
    exercise (docs/evidence/recovery/independent-db-restore-laya-2026-12-02.md):
    a wrong Compose project or a stale DB_VOLUME_NAME is refused before anything
    changes; a failed switch rolls the database back and says whether that
    worked; .env changes only after the restored volume is verifiably live.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
TARGET = "docstore-restore-120000"
RESTORED = f"{TARGET}-data"
LIVE = "docstore-pgdata"
DB, API, AGENT = "document-storage-db", "document-storage-api", "document-storage-agent"

FAKE_DOCKER = r'''
import json, os, sys
path = os.environ["FAKE_DOCKER_STATE"]
state = json.load(open(path))
args = sys.argv[1:]
state["calls"].append(" ".join(args))

def save(code=0, out=""):
    json.dump(state, open(path, "w"))
    if out:
        print(out)
    sys.exit(code)

containers, volumes, fail = state["containers"], state["volumes"], state["fail"]
if args[:2] == ["compose", "stop"]:
    if not fail.get("compose_stop_noop"):
        containers[args[2] if args[2] != "db" else "document-storage-db"]["running"] = False
    save()
if args[:3] == ["compose", "up", "-d"]:
    volume = os.environ.get("DB_VOLUME_NAME", "docstore-pgdata")
    if volume in fail.get("up_error", []):
        print(f"Error response from daemon: cannot start on {volume}", file=sys.stderr)
        save(1)
    db = containers.setdefault("document-storage-db", {"labels": {}})
    db.update(running=True, volume=volume if not fail.get("wrong_mount") else db.get("volume"),
              health="unhealthy" if volume in fail.get("unhealthy", []) else "healthy")
    save()
if args[:2] == ["volume", "inspect"]:
    save(0 if args[2] in volumes else 1)
if args[:2] == ["network", "rm"]:
    save()
if args[0] == "stop":
    if args[1] in fail.get("stop", []):
        print(f"Error: cannot stop {args[1]}", file=sys.stderr)
        save(1)
    containers[args[1]]["running"] = False
    save()
if args[0] == "rm":
    containers.pop(args[1], None)
    save()
if args[0] == "inspect":
    if "--format" in args:
        fmt, name = args[args.index("--format") + 1], args[-1]
    else:
        fmt, name = "", args[1]
    if name not in containers:
        save(1)
    c = containers[name]
    if "config_files" in fmt:
        save(0, c["labels"].get("com.docker.compose.project.config_files", ""))
    if "docstore.restore" in fmt:
        save(0, c["labels"].get("docstore.restore", ""))
    if ".Mounts" in fmt:
        save(0, c.get("volume", ""))
    if ".State.Running" in fmt:
        save(0, "true" if c.get("running") else "false")
    if ".State.Health.Status" in fmt:
        save(0, c.get("health", "healthy") if c.get("running") else "exited")
    save()
print("fake docker: unhandled " + " ".join(args), file=sys.stderr)
save(2)
'''


class Host:
    """A copy of scripts/db in a temporary repository root, with the fake docker on PATH."""

    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "sandbox"
        (self.root / "scripts" / "db").mkdir(parents=True)
        for name in ("lib.sh", "promote_restore.sh", "start.sh"):
            shutil.copy(ROOT / "scripts" / "db" / name, self.root / "scripts" / "db" / name)
        (self.root / ".env").write_text("CALENDAR_IMPL=fake\n")
        (self.root / ".env").chmod(0o640)
        (self.root / "db.env").write_text("DOCSTORE_DB=docstore\n")
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        docker = bin_dir / "docker"
        docker.write_text(f"#!{sys.executable}\n{FAKE_DOCKER}")
        docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
        self.state_file = tmp_path / "docker.json"
        self.state: dict[str, Any] = {
            "calls": [],
            "fail": {},
            "volumes": [LIVE, RESTORED],
            "containers": {
                DB: {"running": True, "health": "healthy", "volume": LIVE,
                     "labels": {"com.docker.compose.project.config_files": "/home/ubuntu/sandbox/compose.data.yaml"}},
                API: {"running": True, "labels": {}},
                AGENT: {"running": True, "labels": {}},
                TARGET: {"running": True, "volume": RESTORED, "labels": {"docstore.restore": "true"}},
            },
        }
        self.env = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_DOCKER_STATE": str(self.state_file),
            "COMPOSE_FILE": "compose.data.yaml",
            "DOCSTORE_IMAGE": "registry.example/document-storage@sha256:" + "0" * 64,
            "PROMOTE_HEALTH_TIMEOUT": "2",
        }

    def promote(self, **env: str | None) -> subprocess.CompletedProcess[str]:
        return self.run("promote_restore.sh", TARGET, **env)

    def start(self, **env: str | None) -> subprocess.CompletedProcess[str]:
        return self.run("start.sh", **env)

    def run(self, script: str, *args: str, **env: str | None) -> subprocess.CompletedProcess[str]:
        self.state_file.write_text(json.dumps(self.state))
        run_env = {**self.env, **{k: v for k, v in env.items() if v is not None}}
        for key in [k for k, v in env.items() if v is None]:
            run_env.pop(key, None)
        result = subprocess.run(
            ["sh", f"scripts/db/{script}", *args], cwd=self.root, env=run_env,
            capture_output=True, text=True, timeout=60,
        )
        self.state = json.loads(self.state_file.read_text())
        return result

    @property
    def db(self) -> dict[str, Any]:
        return self.state["containers"].get(DB, {})

    def env_file(self) -> str:
        return (self.root / ".env").read_text()

    def changed_anything(self) -> bool:
        return any(call.split()[0] in ("stop", "rm") or call.startswith("compose") for call in self.state["calls"])


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


def test_a_successful_promotion_switches_volumes_and_records_it_last(host: Host) -> None:
    result = host.promote()
    assert result.returncode == 0, result.stderr
    assert "promote_ok live_volume=docstore-restore-120000-data previous_volume=docstore-pgdata" in result.stdout
    assert host.db["volume"] == RESTORED and host.db["running"]
    assert "DB_VOLUME_NAME=docstore-restore-120000-data" in host.env_file()
    assert stat.S_IMODE((host.root / ".env").stat().st_mode) == 0o640  # mode kept
    assert not host.state["containers"][API]["running"] and not host.state["containers"][AGENT]["running"]
    assert TARGET not in host.state["containers"] and LIVE in host.state["volumes"]  # old volume kept


def test_a_failed_promotion_rolls_back_to_the_previous_volume(host: Host) -> None:
    host.state["fail"]["unhealthy"] = [RESTORED]
    result = host.promote()
    assert result.returncode != 0
    assert "back on docstore-pgdata and healthy" in result.stderr
    assert host.db["volume"] == LIVE and host.db["running"] and host.db["health"] == "healthy"
    assert "DB_VOLUME_NAME" not in host.env_file()
    assert TARGET in host.state["containers"]  # the restored copy is kept


def test_a_failed_rollback_says_so_and_changes_nothing_else(host: Host) -> None:
    host.state["fail"]["unhealthy"] = [RESTORED]
    host.state["fail"]["up_error"] = [LIVE]
    result = host.promote()
    assert result.returncode != 0
    assert "ROLLBACK FAILED" in result.stderr and "back on" not in result.stderr
    assert "DB_VOLUME_NAME" not in host.env_file()
    assert LIVE in host.state["volumes"] and RESTORED in host.state["volumes"]


def test_the_restored_volume_must_be_the_one_mounted(host: Host) -> None:
    host.state["fail"]["wrong_mount"] = True
    result = host.promote()
    assert result.returncode != 0
    assert "does not have docstore-restore-120000-data mounted" in result.stderr
    assert "DB_VOLUME_NAME" not in host.env_file() and "promote_ok" not in result.stdout


def test_if_the_restore_target_cannot_be_stopped_the_database_comes_back(host: Host) -> None:
    host.state["fail"]["stop"] = [TARGET]
    result = host.promote()
    assert result.returncode != 0
    assert "could not stop docstore-restore-120000" in result.stderr
    assert host.db["volume"] == LIVE and host.db["running"]
    assert "DB_VOLUME_NAME" not in host.env_file()


def test_the_wrong_compose_project_is_refused_before_anything_changes(host: Host) -> None:
    result = host.promote(COMPOSE_FILE=None)
    assert result.returncode != 0
    assert "the database runs from compose.data.yaml, but these commands would use compose.yaml" in result.stderr
    assert not host.changed_anything()


def test_a_release_host_is_checked_even_without_a_database_container(host: Host) -> None:
    del host.state["containers"][DB]
    (host.root / ".release-state").mkdir()
    result = host.promote(COMPOSE_FILE=None)
    assert result.returncode != 0
    assert "compose.data.yaml" in result.stderr
    assert not host.changed_anything()


def test_a_release_host_needs_the_running_image(host: Host) -> None:
    result = host.promote(DOCSTORE_IMAGE=None)
    assert result.returncode != 0 and "set DOCSTORE_IMAGE" in result.stderr
    assert not host.changed_anything()


def test_a_stale_db_volume_name_is_refused_before_anything_changes(host: Host) -> None:
    (host.root / ".env").write_text("DB_VOLUME_NAME=some-old-volume\n")
    result = host.promote()
    assert result.returncode != 0
    assert "DB_VOLUME_NAME is some-old-volume" in result.stderr and "runs on docstore-pgdata" in result.stderr
    assert not host.changed_anything()
    assert host.env_file() == "DB_VOLUME_NAME=some-old-volume\n"


# start.sh (also run by scripts/release_data.sh) would otherwise switch the live data silently.


def test_start_refuses_a_stale_db_volume_name(host: Host) -> None:
    (host.root / ".env").write_text("DB_VOLUME_NAME=some-old-volume\n")
    result = host.start()
    assert result.returncode != 0
    assert "DB_VOLUME_NAME is some-old-volume" in result.stderr and "runs on docstore-pgdata" in result.stderr
    assert not any(call.startswith("compose") for call in host.state["calls"])
    assert host.db["volume"] == LIVE and host.db["running"]


def test_start_refuses_a_stale_db_volume_name_from_the_shell(host: Host) -> None:
    result = host.start(DB_VOLUME_NAME="some-old-volume")
    assert result.returncode != 0 and "DB_VOLUME_NAME is some-old-volume" in result.stderr
    assert not any(call.startswith("compose") for call in host.state["calls"])


def test_start_runs_when_the_configuration_matches_the_running_volume(host: Host) -> None:
    result = host.start()
    assert result.returncode == 0, result.stderr
    assert "db_ready" in result.stdout and host.db["volume"] == LIVE


def test_a_first_start_without_a_database_container_is_allowed(host: Host) -> None:
    del host.state["containers"][DB]
    result = host.start(DB_VOLUME_NAME="docstore-pgdata")
    assert result.returncode == 0, result.stderr
    assert host.db["volume"] == LIVE and host.db["running"]
