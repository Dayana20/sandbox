"""Identity and configuration helpers for the Docker image-store migration (standard library only).

    python3 docker_store_identity.py archive <docker-save.tar>        verify every blob, print the config digests
    python3 docker_store_identity.py summary [--salt HEX] < inspect   a container's runtime configuration, no secret values
    python3 docker_store_identity.py compare <before.json> <after.json>
    python3 docker_store_identity.py kind <docker info DriverStatus text>

Why this exists: with the containerd image store Docker's image ID is the digest of the image's top-level object (an OCI
index or a manifest), not of its configuration, so it cannot be compared with the configuration digest the release tool
checks. The configuration digest is read here from immutable content instead: from the blobs of a `docker save` archive,
each of which is hashed and compared with its own name.

A container's environment holds secrets. The summary keeps each variable's NAME, the length of its value and a salted hash
of it, so two summaries can prove the environment did not change without either file revealing a value. Keep the file
private (mode 600, never in Git); a hash of a low-entropy value could still be guessed by whoever holds the file.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sys
import tarfile
from typing import Any

# Facts that legitimately differ when a container is recreated from an identical image configuration.
VOLATILE_LABELS = {"com.docker.compose.image", "com.docker.compose.config-hash", "com.docker.compose.replace"}


def archive_report(path: str) -> dict[str, Any]:
    """Hash every blob in a `docker save` archive; return what the archive says its image configuration is."""
    blobs = 0
    bad: list[str] = []
    with tarfile.open(path) as archive:
        names = archive.getnames()
        for member in archive.getmembers():
            if member.isfile() and member.name.startswith("blobs/sha256/"):
                blobs += 1
                digest = hashlib.sha256()
                handle = archive.extractfile(member)
                assert handle is not None
                read = handle.read
                for chunk in iter(lambda: read(1 << 20), b""):
                    digest.update(chunk)
                if digest.hexdigest() != member.name.rsplit("/", 1)[1]:
                    bad.append(member.name)
        configs: list[str] = []
        tags: list[str] = []
        if "manifest.json" in names:
            handle = archive.extractfile("manifest.json")
            assert handle is not None
            for entry in json.load(handle):
                configs.append("sha256:" + str(entry["Config"]).rsplit("/", 1)[1])
                tags.extend(entry.get("RepoTags") or [])
        tops: list[str] = []
        if "index.json" in names:
            handle = archive.extractfile("index.json")
            assert handle is not None
            tops = [str(m.get("digest")) for m in json.load(handle).get("manifests", [])]
    return {"blobs": blobs, "bad_blobs": bad, "config_digests": sorted(set(configs)), "tags": tags, "top_level_digests": tops}


def summary(inspected: dict[str, Any], salt: str) -> dict[str, Any]:
    """A container's runtime configuration with environment values replaced by (length, salted hash)."""
    config, host = inspected["Config"], inspected["HostConfig"]
    env = {}
    for item in config.get("Env") or []:
        name, _, value = item.partition("=")
        env[name] = {"length": len(value), "salted_sha256": hashlib.sha256((salt + value).encode()).hexdigest()[:16]}
    labels = {k: v for k, v in (config.get("Labels") or {}).items() if k.startswith("com.docker.compose") and k not in VOLATILE_LABELS}
    return {
        "name": inspected.get("Name"), "user": config.get("User"), "cmd": config.get("Cmd"), "entrypoint": config.get("Entrypoint"),
        "env": env, "restart_policy": host["RestartPolicy"]["Name"], "memory": host.get("Memory"), "memory_swap": host.get("MemorySwap"),
        "pids_limit": host.get("PidsLimit"), "ports": host.get("PortBindings"), "network": host.get("NetworkMode"),
        "mounts": sorted([m.get("Type"), m.get("Source"), m.get("Destination"), m.get("RW")] for m in inspected.get("Mounts") or []),
        "log_driver": (host.get("LogConfig") or {}).get("Type"), "privileged": host.get("Privileged"),
        "readonly_rootfs": host.get("ReadonlyRootfs"), "compose_labels": labels, "salt": salt,
    }


def compare(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """What differs between two summaries made with the same salt (empty means the same configuration)."""
    problems = []
    for key in sorted(set(before) | set(after)):
        if key == "salt":
            continue
        if key == "env":
            names = set(before[key]) | set(after[key])
            problems += [f"env {n}: {'added' if n not in before[key] else 'removed' if n not in after[key] else 'changed'}"
                         for n in sorted(names) if before[key].get(n) != after[key].get(n)]
        elif before.get(key) != after.get(key):
            problems.append(f"{key}: {before.get(key)!r} -> {after.get(key)!r}")
    return problems


def store_kind(driver_status: str) -> str:
    """'containerd' when Docker reports the containerd image store, otherwise 'classic'."""
    return "containerd" if "io.containerd.snapshotter" in driver_status else "classic"


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "archive":
        report = archive_report(argv[1])
        print(json.dumps(report, indent=1))
        return 1 if report["bad_blobs"] or not report["config_digests"] else 0
    if argv[:1] == ["summary"]:
        salt = argv[argv.index("--salt") + 1] if "--salt" in argv else secrets.token_hex(8)
        data = json.load(sys.stdin)
        print(json.dumps(summary(data[0] if isinstance(data, list) else data, salt), indent=1, sort_keys=True))
        return 0
    if len(argv) == 3 and argv[0] == "compare":
        problems = compare(json.load(open(argv[1], encoding="utf-8")), json.load(open(argv[2], encoding="utf-8")))
        print("\n".join(problems) if problems else "IDENTICAL runtime configuration")
        return 1 if problems else 0
    if len(argv) >= 2 and argv[0] == "kind":
        print(store_kind(" ".join(argv[1:])))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
