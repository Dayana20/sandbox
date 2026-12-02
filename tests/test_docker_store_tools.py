"""The Docker image-store migration tools: archive identity, secret-safe summaries, and the safety of the scripts."""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import docker_store_identity as identity  # type: ignore[import-not-found]  # noqa: E402

CHECK = (SCRIPTS / "docker_store_check.sh").read_text(encoding="utf-8")
REHEARSAL = (SCRIPTS / "rehearse_docker_store_migration.sh").read_text(encoding="utf-8")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_archive(path: Path, *, tamper: bool = False) -> str:
    """A `docker save` shaped archive: blobs named by their SHA-256, a manifest.json and an index.json."""
    config = b'{"architecture":"amd64","os":"linux"}'
    layer = b"layer bytes"
    index = b'{"schemaVersion":2}'
    with tarfile.open(path, "w") as archive:
        def add(name: str, data: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))

        add(f"blobs/sha256/{sha(config)}", config)
        add(f"blobs/sha256/{sha(layer)}", b"CHANGED BYTES" if tamper else layer)
        add("manifest.json", json.dumps([{"Config": f"blobs/sha256/{sha(config)}", "RepoTags": ["sandbox-api:latest"]}]).encode())
        add("index.json", json.dumps({"manifests": [{"digest": "sha256:" + sha(index), "mediaType": "application/vnd.oci.image.index.v1+json"}]}).encode())
    return "sha256:" + sha(config)


def test_the_configuration_digest_comes_from_blobs_that_hash_to_their_own_names(tmp_path: Path):
    expected = make_archive(tmp_path / "ok.tar")
    report = identity.archive_report(str(tmp_path / "ok.tar"))
    assert report["config_digests"] == [expected] and report["bad_blobs"] == [] and report["blobs"] == 2
    assert report["tags"] == ["sandbox-api:latest"]
    assert identity.main(["archive", str(tmp_path / "ok.tar")]) == 0


def test_a_tampered_archive_is_reported_and_fails_the_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    make_archive(tmp_path / "bad.tar", tamper=True)
    report = identity.archive_report(str(tmp_path / "bad.tar"))
    assert len(report["bad_blobs"]) == 1
    assert identity.main(["archive", str(tmp_path / "bad.tar")]) == 1
    capsys.readouterr()


def inspected(**env_changes: str) -> dict[str, Any]:
    env = {"PATH": "/usr/bin", "DROPBOX_REFRESH_TOKEN": "super-secret-token-value", "TRELLO_LIST_ID": "abc", **env_changes}
    return {
        "Name": "/document-storage-api",
        "Config": {"User": "appuser", "Cmd": ["python"], "Entrypoint": None, "Env": [f"{k}={v}" for k, v in env.items()],
                   "Labels": {"com.docker.compose.project": "sandbox", "com.docker.compose.service": "api",
                              "com.docker.compose.image": "sha256:aaa", "com.docker.compose.replace": "old"}},
        "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}, "Memory": 681574400, "MemorySwap": 1363148800, "PidsLimit": 128,
                       "PortBindings": {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8000"}]}, "NetworkMode": "sandbox_default",
                       "LogConfig": {"Type": "json-file"}, "Privileged": False, "ReadonlyRootfs": False},
        "Mounts": [{"Type": "bind", "Source": "/home/ubuntu/sandbox/secrets", "Destination": "/app/secrets", "RW": False}],
    }


def test_a_summary_never_contains_an_environment_value():
    text = json.dumps(identity.summary(inspected(), "salt1"))
    assert "super-secret-token-value" not in text
    summary = identity.summary(inspected(), "salt1")
    assert summary["env"]["DROPBOX_REFRESH_TOKEN"]["length"] == len("super-secret-token-value")
    assert set(summary["env"]["DROPBOX_REFRESH_TOKEN"]) == {"length", "salted_sha256"}


def test_the_same_container_recreated_compares_identical_and_a_real_change_is_named():
    before = identity.summary(inspected(), "s")
    recreated = inspected()
    recreated["Config"]["Labels"].update({"com.docker.compose.image": "sha256:bbb", "com.docker.compose.replace": "new"})
    assert identity.compare(before, identity.summary(recreated, "s")) == []           # only volatile Compose labels differ
    assert identity.compare(before, identity.summary(inspected(DROPBOX_REFRESH_TOKEN="another"), "s")) == ["env DROPBOX_REFRESH_TOKEN: changed"]
    assert identity.compare(before, identity.summary(inspected(NEW_VARIABLE="1"), "s")) == ["env NEW_VARIABLE: added"]
    smaller = inspected()
    smaller["HostConfig"]["Memory"] = 536870912
    assert any(p.startswith("memory:") for p in identity.compare(before, identity.summary(smaller, "s")))
    exposed = inspected()
    exposed["HostConfig"]["PortBindings"] = {"8000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8000"}]}
    assert any(p.startswith("ports:") for p in identity.compare(before, identity.summary(exposed, "s")))


def test_the_store_kind_is_read_from_docker_info():
    assert identity.store_kind("[[driver-type io.containerd.snapshotter.v1]]") == "containerd"
    assert identity.store_kind("[[Backing Filesystem extfs] [Supports d_type true]]") == "classic"


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("script", ["docker_store_check.sh", "rehearse_docker_store_migration.sh", "production_external_checks.sh"])
def test_the_scripts_are_valid_shell(script: str):
    assert subprocess.run(["bash", "-n", script], cwd=SCRIPTS, capture_output=True, check=False).returncode == 0


@pytest.mark.parametrize("forbidden", [
    "prune", "rm -rf", " rmi ", "docker rm", "volume rm", "compose down", "systemctl", "docker stop", "docker kill", " restart",
    "docker compose up", "docker build", "docker pull", " > /etc", "tee /etc",
])
def test_the_host_check_script_cannot_change_anything_but_its_one_archive(forbidden: str):
    code = "\n".join(line for line in CHECK.splitlines() if not line.lstrip().startswith("#"))
    assert forbidden not in code
    assert code.count("/etc/docker/daemon.json") == 1 and "[ -e /etc/docker/daemon.json ]" in code   # only asked whether it exists
    assert code.count('"${DOCKER[@]}" save ') == 1                      # the only write: one archive under the directory it is given
    assert "/var/lib/docker*" in CHECK                          # and never inside Docker's own storage


def test_the_rehearsal_can_only_drive_its_own_engine():
    code = "\n".join(line for line in REHEARSAL.splitlines() if not line.lstrip().startswith("#"))
    assert 'case "$RH" in /tmp/?*) ;;' in code and "dsam2lab* | document-storage-api*" in code and "unset DOCKER_HOST" in code
    assert "sudo " not in code and "systemctl" not in code and "/var/run/docker.sock" not in code
    assert '"$BIN/docker" -H "unix://$SOCK"' in code            # every Docker call names the rehearsal socket
    assert "rm -rf" not in code.replace('rm -rf "$RH"', "")    # the one recursive delete is of the marked rehearsal directory
    assert '[ -f "$RH/.rehearsal-engine" ] || die' in code


def test_the_external_checks_only_read_and_never_send_a_body_or_a_login():
    code = chr(10).join(line for line in (SCRIPTS / "production_external_checks.sh").read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#"))
    for forbidden in ("--data", " -d ", " -F ", " -T ", "-X PUT", "-X DELETE", "-X PATCH", " -u ", "--user", "-k ", "--insecure", "Authorization"):
        assert forbidden not in code
    assert code.count("-X POST") == 2 and "Content-Length: 158334977" in code   # one unauthenticated POST and one announced-size POST, no body sent


# --- the procedure's safety properties: bounded, halting, fail-closed ---------------------------------------------------

DOCS = SCRIPTS.parent / "docs"
PROCEDURE_DOCS = {name: (DOCS / name).read_text(encoding="utf-8") for name in ("HW3-M2-PRODUCTION-DOCKER-MIGRATION.md", "HW3-M2-DOCKER-MIGRATION-CHECKLIST.md")}


@pytest.mark.parametrize("name", sorted(PROCEDURE_DOCS))
def test_the_procedure_never_waits_for_ever_or_prints_a_stop_that_does_not_stop(name: str):
    text = PROCEDURE_DOCS[name]
    assert re.search(r"(until|while) [^\n]*; do", text) is None     # no polling loop in any command
    assert "while true" not in text
    for non_halting in ('|| echo "STOP', '|| { echo "STOP', "|| false"):
        assert non_halting not in text


@pytest.mark.parametrize("name", sorted(PROCEDURE_DOCS))
def test_the_slow_commands_run_under_a_timeout_and_the_rollback_never_overwrites_an_unknown_daemon_json(name: str):
    # The limits themselves, and that they are enforced and kept apart, are tested in test_docker_migration_deadlines.py.
    text = PROCEDURE_DOCS[name]
    assert "$CLK run rollback restart-docker 180 sudo systemctl restart docker" in text and "systemctl restart docker && until" not in text
    assert "$CLK run rollback recreate-original 300 sudo docker compose up -d --no-build --pull never" in text
    assert "$RB wait-docker 120" in text and "$RB wait-health 300" in text
    # the rollback checks that daemon.json is still exactly what the procedure wrote BEFORE it overwrites anything
    assert re.search(r"\$RB same ~/docker-migration/forward-daemon\.json /etc/docker/daemon\.json \\?\n?\s*&& \$CLK run rollback write-setting 20 sudo cp ~/docker-migration/rollback-daemon\.json", text)
    assert "--build " not in text.replace("Never `--build`", "").replace("never `--build`", "")


def test_the_plan_bounds_the_image_load_and_checks_both_guards_before_every_start():
    plan = PROCEDURE_DOCS["HW3-M2-PRODUCTION-DOCKER-MIGRATION.md"]
    assert "$CLK run forward load 600 sudo docker load -i" in plan
    assert plan.count("$FW guard none") >= 2 and plan.count("$FW guard running") + plan.count("$RB guard running") >= 3
    assert "$CLK run forward recreate 300 sudo docker compose up -d --no-build --pull never" in plan


def shim(directory: Path, name: str, body: str) -> None:
    path = directory / name
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8", newline="\n")
    path.chmod(0o755)


@pytest.fixture
def fake_host(tmp_path: Path) -> dict[str, str]:
    """A directory of stand-ins for docker, sudo, ss and curl, controlled by environment variables."""
    shim(tmp_path, "sudo", 'exec "$@"\n')
    shim(tmp_path, "docker", '[ "$FAKE_DOCKER" = down ] && exit 1\ncase "$1" in\n  info) exit 0 ;;\n  ps) case "$2" in -aq) printf "%s" "$FAKE_ALL" ;; *) printf "%s" "$FAKE_RUNNING" ;; esac ;;\nesac\n')
    shim(tmp_path, "ss", 'printf "%s" "$FAKE_LISTEN"\n')
    shim(tmp_path, "curl", '[ "$FAKE_HEALTH" = down ] && exit 7\nprintf \'{"status":"ok"}\'\n')
    import os
    return {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "FAKE_DOCKER": "up", "FAKE_RUNNING": "", "FAKE_ALL": "", "FAKE_LISTEN": "", "FAKE_HEALTH": "up"}


def run_check(env: dict[str, str], *args: str, **changes: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(SCRIPTS / "docker_store_check.sh"), *args], env={**env, **changes}, capture_output=True, text=True, timeout=60, check=False)


needs_posix = pytest.mark.skipif(sys.platform == "win32" or shutil.which("bash") is None, reason="runs the script with POSIX stand-ins")


@needs_posix
def test_the_guards_pass_only_when_nothing_runs_and_nothing_listens_and_fail_closed(fake_host: dict[str, str]):
    assert run_check(fake_host, "guard", "running").returncode == 0 and run_check(fake_host, "guard", "none").returncode == 0
    assert run_check(fake_host, "guard", "running", FAKE_RUNNING="abc\n").returncode == 1
    assert run_check(fake_host, "guard", "running", FAKE_LISTEN="LISTEN 0 4096 127.0.0.1:8000\n").returncode == 1
    stopped = {"FAKE_ALL": "abc\n"}                                                     # a stopped container exists
    assert run_check(fake_host, "guard", "running", **stopped).returncode == 0
    assert run_check(fake_host, "guard", "none", **stopped).returncode == 1
    down = run_check(fake_host, "guard", "running", FAKE_DOCKER="down")                 # cannot be evaluated: must NOT pass
    assert down.returncode == 1 and "cannot be evaluated" in down.stdout
    assert run_check(fake_host, "guard", "sometimes").returncode == 2


@needs_posix
def test_the_waits_succeed_at_once_and_give_up_on_time(fake_host: dict[str, str]):
    import time
    assert run_check(fake_host, "wait-docker", "3").returncode == 0 and run_check(fake_host, "wait-health", "3").returncode == 0
    for mode, change in (("wait-docker", {"FAKE_DOCKER": "down"}), ("wait-health", {"FAKE_HEALTH": "down"})):
        started = time.monotonic()
        result = run_check(fake_host, mode, "2", **change)
        assert result.returncode == 1 and "within 2s" in result.stderr
        assert time.monotonic() - started < 15


@needs_posix
def test_a_failed_guard_stops_a_chain_and_same_refuses_a_different_or_missing_file(fake_host: dict[str, str], tmp_path: Path):
    chain = subprocess.run(["bash", "-c", f'bash {SCRIPTS / "docker_store_check.sh"} guard running && echo SHOULD-NOT-PRINT'],
                           env={**fake_host, "FAKE_RUNNING": "abc\n"}, capture_output=True, text=True, timeout=60, check=False)
    assert "SHOULD-NOT-PRINT" not in chain.stdout and chain.returncode == 1
    (tmp_path / "a").write_text("x"), (tmp_path / "b").write_text("x"), (tmp_path / "c").write_text("y")
    assert run_check(fake_host, "same", str(tmp_path / "a"), str(tmp_path / "b")).returncode == 0
    assert run_check(fake_host, "same", str(tmp_path / "a"), str(tmp_path / "c")).returncode == 1
    assert run_check(fake_host, "same", str(tmp_path / "a"), str(tmp_path / "missing")).returncode == 1
