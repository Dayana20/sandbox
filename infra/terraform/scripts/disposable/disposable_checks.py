#!/usr/bin/env python3
"""Gates and checks for the disposable environment (used by disposable.ps1).

Subcommands:
    paths          print the environment's files as JSON
    prepare        write its variables, SSH key and expected identity
    capacity       read-only OCI queries: is there free capacity for it?
    review         judge a freshly made plan and record its hash
    gate           re-judge a plan immediately before it is applied
    verify-state   the state holds only this environment
    verify-cloud   read-only OCI view of the environment and of production
    verify-host    checks on the VM over SSH, and from outside. --state bootstrap (the default) is a
                   freshly provisioned VM; --state deployed is the VM with a release on it
    verify-destroyed  nothing of this environment is left
    evidence       write a summary without identifiers or addresses

Nothing here creates, changes or deletes anything in OCI. Every OCI CLI call is
a get, a list or a cost query. Production's state is never opened: its
identifiers come from the applied imports.tf and the saved inventory, and are
used only to refuse them.
"""

from __future__ import annotations

import argparse
import io
import ipaddress
import itertools
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path[:0] = [str(HERE), str(SCRIPTS), str(SCRIPTS / "adoption")]

import adoption_checks  # type: ignore[import-not-found]  # noqa: E402
import pinned_tls  # type: ignore[import-not-found]  # noqa: E402
import check_disposable_plan as guard  # type: ignore[import-not-found]  # noqa: E402
from adoption_checks import ConfigError, Report, sha256  # type: ignore[import-not-found]  # noqa: E402

REPOSITORY = SCRIPTS.parents[2]
CONFIG_DIR = REPOSITORY / "infra" / "terraform" / "envs" / "disposable"
CONFIG_FILES = frozenset({"main.tf", "outputs.tf", "providers.tf", "variables.tf", "versions.tf"})

SHAPE = "VM.Standard.E2.1.Micro"
BOOT_GBS = 50
VCN_CIDR, SUBNET_CIDR = "10.50.0.0/16", "10.50.1.0/24"
# Oracle's Always Free allowances, read 2026-12-01 from the Always Free page.
FREE_MICRO, FREE_STORAGE_GB, FREE_TIER_VCNS = 2, 200, 2
MAX_PLAN_AGE_HOURS = 24


def require(condition: object, message: str) -> None:
    if not condition:
        raise ConfigError(message)


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise ConfigError(f"cannot read {path.name}") from None


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- isolation ----------------------------------------------------------------


def environment_paths(settings: dict[str, Any], name: str) -> dict[str, str]:
    """Every file of one environment, in its own folder outside the repository."""
    require(
        re.fullmatch(r"[a-z][a-z0-9-]{1,18}[a-z0-9]", name) and "prod" not in name,
        "the environment name must be 3 to 20 lowercase letters, digits and hyphens, and not a production name",
    )
    store = Path(settings["store_dir"]).resolve()
    root = (store / "disposable" / name).resolve()
    state = root / "state" / f"{name}.tfstate"
    production = Path(settings["production_store"]).resolve()
    require(root.parent == store / "disposable", "the environment folder is not inside the disposable store")
    require(production not in (root, *root.parents) and root not in production.parents,
            "the environment folder overlaps the production folder")
    require(REPOSITORY != root and REPOSITORY not in root.parents, "the environment folder is inside the repository")
    files = {
        "root": root, "state": state, "data": root / "tfdata", "variables": root / "variables.tfvars.json",
        "expect": root / "expect.json", "key": root / "ssh" / "id_ed25519", "known_hosts": root / "ssh" / "known_hosts",
        "create_plan": root / "create.tfplan", "destroy_plan": root / "destroy.tfplan", "manifest": root / "manifest.json",
        "capacity": root / "capacity.json", "limit_names": root / "limit-names.json", "logs": root / "logs", "host_report": root / "host-verify.txt",
        "checks": root / "checks.json", "evidence": root / "evidence.json",
    }
    return {"name": name, "config_dir": CONFIG_DIR.as_posix(), **{k: v.as_posix() for k, v in files.items()}}


def check_config_dir(directory: Path = CONFIG_DIR) -> None:
    """Nothing in the working directory may add resources, imports or variables."""
    found = {p.name for p in directory.glob("*.tf")} | {p.name for p in directory.glob("*.tf.json")}
    require(found == set(CONFIG_FILES), f"unexpected or missing .tf files: {', '.join(sorted(found ^ set(CONFIG_FILES)))}")
    extra = [p.name for p in directory.glob("*.tfvars*") if p.name != "terraform.tfvars.example"]
    require(not extra, f"remove variable files from the configuration folder: {', '.join(extra)}")
    require(not (directory / "errored.tfstate").exists(), "errored.tfstate is present; see the runbook")
    for name in CONFIG_FILES:
        text = (directory / name).read_text(encoding="utf-8")
        require(not re.search(r"(?m)^\s*(import|moved|removed)\s*\{", text), f"{name} holds an import, moved or removed block")


def protected_identifiers(settings: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Production's identifiers and SSH keys. Missing evidence stops everything."""
    inventory = Path(settings["inventory"])

    def data(name: str) -> Any:
        try:
            return adoption_checks.inventory_data(inventory, name)
        except (OSError, ValueError, KeyError):
            raise ConfigError(f"production inventory {name}.json is missing; run adoption/check-oci.ps1") from None

    try:
        imports = adoption_checks.imports_of(settings)
    except OSError:
        raise ConfigError("production's applied imports.tf is missing") from None
    require(len(imports) == len(adoption_checks.ADDRESSES), "production's imports.tf does not list six resources")
    found = set(imports.values())
    for nic in data("instance-vnics"):
        found |= {nic["id"], nic["private-ip"], nic["public-ip"]}
    for attachment in data("boot-attachment"):
        found |= {attachment["id"], attachment["boot-volume-id"]}
    found |= {backup["id"] for backup in data("boot-backups")}
    for address in data("subnet-private-ips"):
        found |= {address["id"], address["ip-address"]}
    found.add(settings["public_ip"])
    keys = (data("instance").get("metadata") or {}).get("ssh_authorized_keys", "")
    return sorted(item for item in found if item), [line.split()[1] for line in keys.splitlines() if len(line.split()) > 1]


# --- preparation --------------------------------------------------------------


def disposable_key(key: Path, name: str) -> str:
    """The environment's public key, creating the pair only if there is none.

    An existing pair is reused as it is and never overwritten.
    """
    keygen = shutil.which("ssh-keygen")
    require(keygen, "ssh-keygen is not on PATH")
    public_file = Path(f"{key}.pub")
    if not key.exists() and not public_file.exists():
        key.parent.mkdir(parents=True, exist_ok=True)
        # No passphrase: the key opens only this throwaway host, from one address.
        subprocess.run([str(keygen), "-q", "-t", "ed25519", "-N", "", "-C", f"dsa-{name}", "-f", str(key)], check=True)
    require(key.is_file() and public_file.is_file(),
            f"the SSH key pair in {key.parent} is incomplete; move that folder aside to make a new one")
    public = public_file.read_text(encoding="utf-8").strip()
    derived = subprocess.run([str(keygen), "-y", "-P", "", "-f", str(key)], capture_output=True,
                             stdin=subprocess.DEVNULL, check=False)
    require(derived.returncode == 0 and derived.stdout.split()[:2] == public.encode().split()[:2] and public,
            f"the SSH private and public keys in {key.parent} do not match; move that folder aside to make a new one")
    return public


def prepare(settings: dict[str, Any], name: str, source_ip: str, owner: str, days: int, image: str) -> None:
    paths = environment_paths(settings, name)
    check_config_dir()
    try:
        address = ipaddress.ip_address(source_ip.strip())
    except ValueError:
        raise ConfigError("the SSH source is not an IP address") from None
    require(address.version == 4 and address.is_global, "the SSH source must be one public IPv4 address")
    require(owner.strip(), "name an owner")
    require(1 <= days <= 30, "keep the environment for 1 to 30 days")
    image = image or adoption_checks.read_tfvars(Path(settings["terraform_dir"]) / "terraform.tfvars").get("source_image_ocid", "")
    require(image.startswith("ocid1.image."), "no image OCID")
    protected, production_keys = protected_identifiers(settings)
    require(str(address) not in protected, "the SSH source is a production address")

    public = disposable_key(Path(paths["key"]), name)
    require(public.split()[1] not in production_keys, "this key is authorized on production; use a new one")

    previous = read_json(Path(paths["variables"])) if Path(paths["variables"]).is_file() else {}
    expires = previous.get("expires_on") or (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d")
    source = f"{address}/32"
    variables = {
        "region": settings["region"], "oci_config_profile": settings["oci_profile"], "oci_auth": "APIKey",
        "compartment_ocid": settings["compartment_ocid"], "availability_domain": settings["availability_domain"],
        "environment_name": name, "owner": owner.strip(), "purpose": "M2 deployment and recovery rehearsal",
        "expires_on": expires, "shape": SHAPE, "boot_volume_gbs": BOOT_GBS, "swap_size_gbs": 2,
        "vcn_cidr": VCN_CIDR, "subnet_cidr": SUBNET_CIDR, "ssh_source_cidr": source, "gateway_source_cidr": source,
        "image_ocid": image, "ssh_authorized_keys": [public],
        # Allowed only because `capacity` must pass before any plan is made.
        "cost_and_quota_reviewed": True,
    }
    write_json(Path(paths["variables"]), variables)
    write_json(Path(paths["expect"]), {
        "name": name, "compartment": settings["compartment_ocid"], "availability_domain": settings["availability_domain"],
        "image": image, "shape": SHAPE, "boot_volume_gbs": BOOT_GBS, "ssh_source_cidr": source,
        "gateway_source_cidr": source, "ssh_public_key": public, "protected": protected,
    })
    for folder in ("logs", "data"):
        Path(paths[folder]).mkdir(parents=True, exist_ok=True)
    Path(paths["state"]).parent.mkdir(parents=True, exist_ok=True)
    print(f"prepared {paths['root']}: SSH and gateway ports from {source} only, expires {expires}")


# --- read-only OCI ------------------------------------------------------------


class OutputError(ConfigError):
    """The CLI answered but its output cannot be read: never a capacity result."""


# The latest OCI command, for naming it if something unexpected goes wrong.
last_call = ""


class Oci:
    """The OCI CLI, restricted to calls that read."""

    VERBS = ("get", "list", "request-summarized-usages")

    def __init__(self, settings: dict[str, Any]) -> None:
        found = shutil.which("oci")
        require(found, "oci is not on PATH")
        self.command = [str(found)]
        self.options = ["--profile", settings["oci_profile"], "--region", settings["region"], "--output", "json"]
        # On Windows the CLI writes piped output in the ANSI code page (cp1252),
        # so a value such as a processor name with a trademark sign is not UTF-8.
        self.environment = {**os.environ, "PYTHONIOENCODING": "utf-8"}

    def __call__(self, *args: str) -> Any:
        global last_call
        # The command words only: option values are identifiers.
        words = list(itertools.takewhile(lambda a: not a.startswith("--"), args))
        require(any(word in self.VERBS for word in words), f"refusing a call that may not be read-only: {' '.join(words)}")
        name = last_call = f"oci {' '.join(words)}"
        try:
            done = subprocess.run([*self.command, *args, *self.options], capture_output=True, stdin=subprocess.DEVNULL,
                                  check=False, timeout=180, env=self.environment)
        except subprocess.TimeoutExpired:
            raise ConfigError(f"{name} did not answer within 180 s") from None
        if done.returncode != 0:
            # The CLI's message can hold identifiers.
            raise ConfigError(f"{name} failed with exit code {done.returncode}")
        # No message below quotes the output: it can hold identifiers.
        try:
            text = done.stdout.decode("utf-8-sig").strip()
        except UnicodeDecodeError as exc:
            raise OutputError(f"encoding fault: the output of {name} is not valid UTF-8 "
                              f"(byte 0x{exc.object[exc.start]:02x} at position {exc.start})") from None
        if not text:
            return []
        try:
            return json.loads(text)["data"]
        except (ValueError, KeyError, TypeError):
            raise OutputError(f"the output of {name} is not the expected JSON") from None


def alive(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [i for i in items if i.get("lifecycle-state") != "TERMINATED"]


def compartments(oci: Oci, tenancy: str) -> list[str]:
    children = oci("iam", "compartment", "list", "--compartment-id", tenancy, "--compartment-id-in-subtree", "true", "--all")
    return [tenancy, *(c["id"] for c in children if c.get("lifecycle-state") == "ACTIVE" and c["id"] != tenancy)]


def usage_of(oci: Oci, settings: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    tenancy = settings["compartment_ocid"]
    domains = [d["name"] for d in oci("iam", "availability-domain", "list", "--compartment-id", tenancy)]
    found: dict[str, list[dict[str, Any]]] = {"instances": [], "boot_volumes": [], "volumes": [], "vcns": [], "backups": []}
    for compartment in compartments(oci, tenancy):
        where = ("--compartment-id", compartment, "--all")
        found["instances"] += alive(oci("compute", "instance", "list", *where))
        for domain in domains:
            found["boot_volumes"] += alive(oci("bv", "boot-volume", "list", "--availability-domain", domain, *where))
        found["volumes"] += alive(oci("bv", "volume", "list", *where))
        found["vcns"] += alive(oci("network", "vcn", "list", *where))
        found["backups"] += alive(oci("bv", "boot-volume-backup", "list", *where))
        found["backups"] += alive(oci("bv", "backup", "list", *where))
    return found


def limits_of(oci: Oci, settings: dict[str, Any], names_file: str) -> dict[str, dict[str, Any]]:
    tenancy, domain = settings["compartment_ocid"], settings["availability_domain"]
    wanted = {"compute": ("e2-1-micro",), "block-storage": ("storage-gb", "backup-count"), "vcn": ("vcn-count",)}
    found: dict[str, dict[str, Any]] = {}
    Path(names_file).parent.mkdir(parents=True, exist_ok=True)
    seen: dict[str, list[str]] = {}
    for service, patterns in wanted.items():
        definitions = oci("limits", "definition", "list", "--compartment-id", tenancy, "--service-name", service, "--all")
        # Kept so that an unexpected limit name can be diagnosed.
        seen[service] = sorted(item["name"] for item in definitions)
        write_json(Path(names_file), seen)
        for item in definitions:
            if not any(pattern in item["name"] for pattern in patterns):
                continue
            query = ["limits", "resource-availability", "get", "--compartment-id", tenancy,
                     "--service-name", service, "--limit-name", item["name"]]
            if item.get("scope-type") == "AD":
                query += ["--availability-domain", domain]
            try:
                found[f"{service}/{item['name']}"] = oci(*query)
            except OutputError:
                raise
            except ConfigError:
                found[f"{service}/{item['name']}"] = {"available": None}
    return found


def judge_capacity(report: Report, name: str, usage: dict[str, list[dict[str, Any]]], limits: dict[str, dict[str, Any]],
                   *, exists: bool) -> dict[str, Any]:
    """`exists`: the environment's own resources are already counted in usage."""
    ours = f"dsa-{name}"

    def mine(item: dict[str, Any]) -> bool:
        return item.get("display-name", "").startswith(ours)

    others = {kind: [i for i in items if not mine(i)] for kind, items in usage.items()}
    if not exists:
        report.check("nothing named like this environment already exists",
                     all(len(others[k]) == len(usage[k]) for k in ("instances", "boot_volumes", "vcns")))
    micro = sum(1 for i in others["instances"] if i.get("shape") == SHAPE)
    storage = sum(int(v["size-in-gbs"]) for v in others["boot_volumes"] + others["volumes"])
    vcns = len(others["vcns"])
    report.check(f"free micro instances: {micro} of {FREE_MICRO} used by others", micro + 1 <= FREE_MICRO)
    report.check(f"free block storage: {storage} GB used, {BOOT_GBS} GB needed, {FREE_STORAGE_GB} GB allowed",
                 storage + BOOT_GBS <= FREE_STORAGE_GB)
    report.check(f"virtual networks: {vcns} used, free tier allows {FREE_TIER_VCNS}", vcns + 1 <= FREE_TIER_VCNS)

    def available(pattern: str) -> int | None:
        values = [v.get("available") for k, v in limits.items() if pattern in k]
        return max((v for v in values if v is not None), default=None)

    for label, pattern in (("micro instance service limit", "e2-1-micro"), ("VCN service limit", "vcn-count")):
        count = available(pattern)
        report.check(f"{label}: {'unknown' if count is None else count} available",
                     count is not None and (count >= 1 or exists))
    return {"micro_instances_used_by_others": micro, "block_storage_gb_used_by_others": storage,
            "vcns_used_by_others": vcns, "volume_backups": len(usage["backups"]),
            "limits_available": {k: v.get("available") for k, v in limits.items()}}


def capacity(settings: dict[str, Any], name: str) -> int:
    """Exit 0: there is room. 1: there is not. An exception: it could not be checked."""
    paths = environment_paths(settings, name)
    record = Path(paths["capacity"])
    record.unlink(missing_ok=True)  # a check that cannot run must not leave an old pass
    try:
        return check_capacity(settings, name, paths)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, ConfigError) else f"unexpected {type(exc).__name__}"
        write_json(record, {"checked_at": utc_now(), "passed": False, "could_not_run": reason, "last_call": last_call})
        raise


def check_capacity(settings: dict[str, Any], name: str, paths: dict[str, str]) -> int:
    variables = read_json(Path(paths["variables"]))
    oci, report = Oci(settings), Report()
    regions = oci("iam", "region-subscription", "list")
    report.check("the region is the tenancy's home region",
                 any(r.get("is-home-region") and r.get("region-name") == settings["region"] for r in regions))
    image = oci("compute", "image", "get", "--image-id", variables["image_ocid"])
    report.check("image is available Canonical Ubuntu 24.04",
                 image.get("lifecycle-state") == "AVAILABLE" and image.get("operating-system") == "Canonical Ubuntu"
                 and image.get("operating-system-version") == "24.04" and "aarch64" not in image.get("display-name", ""))
    shapes = oci("compute", "image-shape-compatibility-entry", "list", "--image-id", variables["image_ocid"], "--all")
    report.check(f"image supports {SHAPE}", any(entry.get("shape") == SHAPE for entry in shapes))
    state = Path(paths["state"])
    exists = state.is_file() and bool(read_json(state).get("resources"))
    numbers = judge_capacity(report, name, usage_of(oci, settings), limits_of(oci, settings, paths["limit_names"]), exists=exists)

    end = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        usage = oci("usage-api", "usage-summary", "request-summarized-usages", "--tenant-id", settings["compartment_ocid"],
                    "--time-usage-started", (end - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "--time-usage-ended", end.strftime("%Y-%m-%dT%H:%M:%SZ"), "--granularity", "DAILY", "--query-type", "COST")
        items = usage.get("items", []) if isinstance(usage, dict) else []
        cost: float | None = round(sum(float(i.get("computed-amount") or 0) for i in items), 4)
    except OutputError:
        raise
    except ConfigError:
        cost = None
    print(f"      recorded cost, last 30 days: {'not available' if cost is None else cost}")
    write_json(Path(paths["capacity"]), {"checked_at": utc_now(), "passed": not report.failures, "failures": report.failures,
                                          "cost_last_30_days": cost, **numbers})
    return report.finish()


# --- plans --------------------------------------------------------------------


def show_plan(paths: dict[str, str], plan: str) -> dict[str, Any]:
    os.environ["TF_DATA_DIR"] = paths["data"]  # this environment's own working data
    return adoption_checks.show_json({"terraform_dir": CONFIG_DIR.as_posix()}, plan)


def check_backend(report: Report, paths: dict[str, str]) -> None:
    record = Path(paths["data"]) / "terraform.tfstate"
    try:
        backend = json.loads(record.read_text(encoding="utf-8"))["backend"]
        recorded = Path(backend["config"]["path"]).resolve() if backend["type"] == "local" else None
    except (OSError, ValueError, KeyError, TypeError):
        recorded = None
    report.check("Terraform is initialized on this environment's own state file",
                 recorded == Path(paths["state"]).resolve())


def check_embedded_configuration(report: Report, plan_file: Path) -> None:
    def unix(data: bytes) -> bytes:
        return data.replace(b"\r\n", b"\n")

    archive = zipfile.ZipFile(plan_file)
    folders = {"m-": CONFIG_DIR, "m-network": CONFIG_DIR.parent.parent / "modules" / "network",
               "m-compute": CONFIG_DIR.parent.parent / "modules" / "compute"}
    embedded = {n.split("tfconfig/")[1]: unix(archive.read(n)) for n in archive.namelist()
                if n.startswith("tfconfig/m-") and n.endswith(".tf")}
    on_disk = {f"{key}/{p.name}": unix(p.read_bytes()) for key, folder in folders.items() for p in folder.glob("*.tf")}
    report.check("configuration on disk equals the configuration inside the plan", embedded == on_disk)
    report.check("provider lock file equals the one inside the plan",
                 unix(archive.read(".terraform.lock.hcl")) == unix((CONFIG_DIR / ".terraform.lock.hcl").read_bytes()))


def check_state(report: Report, paths: dict[str, str], expect: dict[str, Any], *, complete: bool = False) -> dict[str, Any]:
    """The state must be this environment's: its addresses, identity and lineage."""
    state_path = Path(paths["state"])
    if not state_path.is_file():
        report.check("no state yet", not complete)
        return {}
    state = read_json(state_path)
    found: dict[str, Any] = {}
    wrong: list[str] = []
    for resource in state.get("resources", []):
        address = ".".join(filter(None, (resource.get("module"), resource.get("type"), resource.get("name"))))
        if resource.get("mode") != "managed" or address not in guard.ADDRESSES or len(resource.get("instances", [])) != 1:
            wrong.append(f"{guard.safe(address)} does not belong to this environment")
            continue
        values = resource["instances"][0].get("attributes", {})
        found[address] = values
        wrong += [f"{address}: {reason}" for reason in guard.identity(values, expect)]
    report.check("state holds only this environment's resources" + (f" ({'; '.join(wrong)})" if wrong else ""), not wrong)
    manifest = read_json(Path(paths["manifest"])) if Path(paths["manifest"]).is_file() else {}
    if manifest.get("lineage") and found:
        report.check("state lineage is the one recorded for this environment", state.get("lineage") == manifest["lineage"])
    if complete:
        report.check("all six resources are in the state", set(found) == set(guard.ADDRESSES))
    return {"lineage": state.get("lineage"), "resources": found}


def judge_plan(report: Report, paths: dict[str, str], kind: str) -> dict[str, Any]:
    plan_file = Path(paths[f"{kind}_plan"])
    expect = read_json(Path(paths["expect"]))
    check_config_dir()
    check_backend(report, paths)
    check_state(report, paths, expect)
    plan = show_plan(paths, plan_file.as_posix())
    problems = guard.evaluate(plan, destroy=kind == "destroy", expect=expect)
    report.check(f"the guard accepts the {kind} plan" + (f" ({'; '.join(problems)})" if problems else ""), not problems)
    check_embedded_configuration(report, plan_file)
    planned = {k: v.get("value") for k, v in plan.get("variables", {}).items()}
    variables = read_json(Path(paths["variables"]))
    differing = [k for k, v in variables.items() if planned.get(k) != v]
    report.check("variables in the plan equal the prepared ones" + (f" (differs: {', '.join(differing)})" if differing else ""),
                 not differing)
    return plan


def review(settings: dict[str, Any], name: str, kind: str) -> int:
    paths = environment_paths(settings, name)
    report = Report()
    require(Path(paths[f"{kind}_plan"]).is_file(), f"there is no {kind} plan")
    plan = judge_plan(report, paths, kind)
    if report.finish():
        return 1
    manifest = read_json(Path(paths["manifest"])) if Path(paths["manifest"]).is_file() else {}
    digest = sha256(Path(paths[f"{kind}_plan"]))
    manifest[kind] = {"sha256": digest, "made": plan.get("timestamp"), "state": paths["state"]}
    write_json(Path(paths["manifest"]), manifest)
    variables = read_json(Path(paths["variables"]))
    usage = read_json(Path(paths["capacity"])) if Path(paths["capacity"]).is_file() else {}
    changes = plan["resource_changes"]
    print(f"\n=== {kind.upper()} PLAN for dsa-{name}")
    for entry in changes:
        print(f"  {'+'.join(entry['change']['actions']):8} {entry['address']}")
    print(f"  shape {variables['shape']}, boot volume {variables['boot_volume_gbs']} GB, swap {variables['swap_size_gbs']} GB")
    print(f"  network {variables['vcn_cidr']}, subnet {variables['subnet_cidr']}")
    print(f"  inbound: 22, 80, 443 from {variables['ssh_source_cidr']}; ICMP path discovery; nothing else")
    print(f"  owner {variables['owner']!r}, expires {variables['expires_on']}")
    print(f"  capacity checked {usage.get('checked_at', 'NOT CHECKED')}: passed={usage.get('passed')}")
    print(f"  recorded tenancy cost, last 30 days: {usage.get('cost_last_30_days', 'not available')}")
    print("  expected cost: none for compute and storage within Always Free; public IP price not confirmed")
    print(f"\n{kind.upper()} PLAN SHA-256: {digest}")
    return 0


def gate(settings: dict[str, Any], name: str, kind: str, approved: str, max_age: float = MAX_PLAN_AGE_HOURS) -> int:
    paths = environment_paths(settings, name)
    report = Report()
    plan_file = Path(paths[f"{kind}_plan"])
    if not report.check(f"saved {kind} plan present", plan_file.is_file()):
        return report.finish()
    recorded = read_json(Path(paths["manifest"])).get(kind, {})
    digest = sha256(plan_file)
    if not report.check("plan SHA-256 equals the approved and the reviewed one",
                        digest == approved.strip().lower() == recorded.get("sha256")):
        return report.finish()
    report.check("the plan was reviewed for this state file", recorded.get("state") == paths["state"])
    plan = judge_plan(report, paths, kind)
    made = datetime.strptime(plan["timestamp"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    age = (time.time() - made) / 3600
    report.check(f"plan age {age:.1f} h, limit {max_age:g} h", 0 <= age <= max_age)
    return report.finish()


# --- verification -------------------------------------------------------------


def record_checks(paths: dict[str, str], section: str, report: Report, values: dict[str, Any]) -> int:
    path = Path(paths["checks"])
    data = read_json(path) if path.is_file() else {}
    data[section] = {"checked_at": utc_now(), "passed": not report.failures, "failures": report.failures, **values}
    write_json(path, data)
    return report.finish()


def verify_state(settings: dict[str, Any], name: str) -> int:
    paths = environment_paths(settings, name)
    report = Report()
    expect = read_json(Path(paths["expect"]))
    state = check_state(report, paths, expect, complete=True)
    instance = state.get("resources", {}).get("module.compute.oci_core_instance.this", {})
    report.check("the instance has a public address that is not production's",
                 instance.get("public_ip") not in (None, "", settings["public_ip"]))
    if not report.failures:
        manifest = read_json(Path(paths["manifest"]))
        manifest["lineage"] = state["lineage"]
        write_json(Path(paths["manifest"]), manifest)
    return record_checks(paths, "state", report, {"resources": sorted(state.get("resources", {}))})


def state_attributes(paths: dict[str, str]) -> dict[str, dict[str, Any]]:
    report = Report()
    found = check_state(report, paths, read_json(Path(paths["expect"])), complete=True).get("resources", {})
    require(not report.failures, "the state does not hold the complete environment")
    return found


def check_production(report: Report, settings: dict[str, Any], oci: Oci) -> None:
    """Read-only: production's instance and firewall are as the inventory saw them."""
    inventory = Path(settings["inventory"])
    imports = adoption_checks.imports_of(settings)
    instance = oci("compute", "instance", "get", "--instance-id", imports["oci_core_instance.api"])
    report.check("production instance is RUNNING", instance.get("lifecycle-state") == "RUNNING")
    live = oci("network", "security-list", "get", "--security-list-id", imports["oci_core_default_security_list.this[0]"])
    saved = adoption_checks.inventory_data(inventory, "security-list")
    for kind, end in (("ingress", "source"), ("egress", "destination")):
        key = f"{kind}-security-rules"
        report.check(f"production {kind} rules are unchanged",
                     sorted(adoption_checks.live_rule(r, end) for r in live[key])
                     == sorted(adoption_checks.live_rule(r, end) for r in saved[key]))


def verify_cloud(settings: dict[str, Any], name: str) -> int:
    paths = environment_paths(settings, name)
    expect, found = read_json(Path(paths["expect"])), state_attributes(paths)
    oci, report = Oci(settings), Report()
    instance = oci("compute", "instance", "get", "--instance-id", found["module.compute.oci_core_instance.this"]["id"])
    report.check("OCI reports the instance RUNNING", instance.get("lifecycle-state") == "RUNNING")
    report.check(f"OCI reports shape {expect['shape']}", instance.get("shape") == expect["shape"])
    attachments = oci("compute", "boot-volume-attachment", "list", "--availability-domain", expect["availability_domain"],
                      "--compartment-id", expect["compartment"], "--instance-id", instance["id"])
    volume = oci("bv", "boot-volume", "get", "--boot-volume-id", attachments[0]["boot-volume-id"])
    report.check(f"OCI reports a {expect['boot_volume_gbs']} GB boot volume", int(volume["size-in-gbs"]) == expect["boot_volume_gbs"])
    live = oci("network", "security-list", "get", "--security-list-id",
               found["module.network.oci_core_security_list.this"]["id"])
    rules = sorted(
        (r["protocol"], r["source"],
         tuple(((r.get("tcp-options") or {}).get("destination-port-range") or {}).get(k) for k in ("min", "max"))
         if r.get("tcp-options") else tuple((r.get("icmp-options") or {}).get(k) for k in ("type", "code")))
        for r in live["ingress-security-rules"]
    )
    ssh, web = expect["ssh_source_cidr"], expect["gateway_source_cidr"]
    report.check("OCI reports only the expected inbound rules", rules == sorted(
        [("6", ssh, (22, 22)), ("6", web, (80, 80)), ("6", web, (443, 443)), ("1", "0.0.0.0/0", (3, 4))]))
    check_production(report, settings, oci)
    return record_checks(paths, "cloud", report, {})


def parse_host_report(text: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in text.splitlines() if re.match(r"^[a-z0-9_]+=", line))


def number(host: dict[str, str], key: str) -> int:
    return int(host.get(key, "0") or 0) if host.get(key, "0").isdigit() else 0


def words(host: dict[str, str], key: str) -> list[str]:
    return host.get(key, "").split()


def judge_shared(report: Report, host: dict[str, str]) -> None:
    """What holds on a fresh VM and on one with a release: the platform, the firewall, the SSH policy."""
    exact = {
        "cloud_init": "done", "os": "ubuntu 24.04", "arch": "x86_64", "docker": "29.9.3", "compose": "5.7.1",
        "docker_service": "active", "nginx_service": "active", "cron_service": "active", "nginx_config": "valid",
        "certbot": "5.10.0", "firewall_80": "accept", "firewall_443": "accept", "firewall_8000_rules": "0",
        "dir_sandbox": "ubuntu:750", "dir_secrets": "root:711", "dir_release_state": "ubuntu:700", "dir_m2": "ubuntu:700",
        "password_authentication": "no", "gateway_script": "present",
    }
    for key, wanted in exact.items():
        report.check(f"{key} = {wanted} (got {host.get(key) or 'nothing'})", host.get(key) == wanted)
    for key, least in (("memory_total_mib", 900), ("swap_mib", 2000), ("root_disk_gib", 45), ("root_free_gib", 35)):
        report.check(f"{key} at least {least} (got {host.get(key) or 'nothing'})", number(host, key) >= least)


def judge_host(report: Report, host: dict[str, str]) -> None:
    """The bootstrap state: a new VM with nothing deployed on it."""
    judge_shared(report, host)
    exact = {"docker_run": "ok", "containers_running": "0", "env_file": "absent"}
    for key, wanted in exact.items():
        report.check(f"{key} = {wanted} (got {host.get(key) or 'nothing'})", host.get(key) == wanted)
    listening = set(host.get("listening", "").split())
    report.check("SSH listens; nothing listens on 80, 443 or 8000",
                 "22" in listening and not listening & {"80", "443", "8000"})


STATES = ("bootstrap", "deployed")
MIB = 1024 * 1024
# The deployed layout: compose.production.yaml (api, agent) and compose.yaml (db). A test ties these to the files.
DEPLOYED_CONTAINERS: dict[str, dict[str, Any]] = {
    "api": {"name": "document-storage-api", "user": "10001:10001", "memory": 512 * MIB, "pids": 128,
            "published": ["127.0.0.1:8000->8000/tcp"], "mounts": ["/app/secrets"]},
    "agent": {"name": "document-storage-agent", "user": "10001:10001", "memory": 192 * MIB, "pids": 128,
              "published": ["127.0.0.1:8001->8001/tcp"], "mounts": []},
    "db": {"name": "document-storage-db", "user": "", "memory": 192 * MIB, "pids": 64, "published": [], "mounts": None},
}
LOCAL_ONLY_FLAGS = ("LOCAL_AUTH_DATABASE", "LOCAL_DROPBOX_OAUTH", "LOCAL_SLACK_SIGN_IN", "LOCAL_USER_CALENDAR_OAUTH",
                    "LOCAL_USER_DROPBOX_OAUTH", "LOCAL_USER_TRELLO_OAUTH")
# Listening on every address: the gateway and SSH, and rpcbind that the image ships with. Loopback: the two
# services behind the gateway, and the resolver.
PUBLIC_PORTS, ALLOWED_PUBLIC_PORTS = {22, 80, 443}, {22, 80, 443, 111}
LOOPBACK_PORTS, ALLOWED_LOOPBACK_PORTS = {8000, 8001}, {53, 8000, 8001}
# Never reachable from outside: the two services, the database, the temporary registry, rpcbind.
PRIVATE_PORTS = (8000, 8001, 5432, 5000, 111)


def load_release_expectation(path: Path) -> dict[str, str]:
    """The release the host must be running: the commit and image of the recorded rehearsal (a sanitized file)."""
    release = read_json(path).get("release") or {}
    expect = {"commit": release.get("git_commit_sha", ""), "image_id": release.get("image_id_config_digest", ""),
              "manifest_digest": release.get("registry_manifest_digest", "")}
    require(re.fullmatch(r"[0-9a-f]{40}", expect["commit"]), "the release evidence has no commit")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", expect["image_id"]), "the release evidence has no image id")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", expect["manifest_digest"]), "the release evidence has no manifest digest")
    return expect


def judge_deployed(report: Report, host: dict[str, str], release: dict[str, str]) -> None:
    """The deployed state: the host runs exactly the intended release, privately, behind the gateway.

    Nothing from the bootstrap list is dropped without a replacement that checks the deployment: no containers
    becomes exactly these three, no environment file becomes files that only their owner can read, SSH alone
    listening becomes the gateway and SSH on every address and the services on loopback only.
    """
    judge_shared(report, host)
    check = report.check

    # A value the host did not report is not a value of nothing: an empty list of mounts must be printed to count.
    required = ["state", "docker_driver", "containers_running_names", "backend_network_internal", "ctr_api_revision", "ctr_api_env",
                "ctr_agent_env", "release_record", "release_checkout_commit", "file_env", "file_agent_env", "file_db_env",
                "file_gateway_password", "file_htpasswd", "htpasswd_users", "file_tls_key", "gateway_login_files",
                "gateway_body_limit", "gateway_agent_route", "gateway_proxy_targets", "gateway_cert_valid_24h", "ready_api",
                "ready_agent", "listening", "loopback_listening", "firewall_private_rules"]
    required += [f"ctr_{key}_{field}" for key in DEPLOYED_CONTAINERS for field in (
        "state", "health", "restarts", "oom", "image", "user", "memory", "pids", "restart_policy", "published", "networks", "mounts")]
    if host.get("release_record") == "readable":
        required += [f"release_{field}" for field in ("deployment", "status", "kind", "rehearsal", "commit", "image_id", "manifest_digest",
                                                      "api_image", "agent_image", "current_is_known_good", "last_outcome",
                                                      "last_recovery")]
    missing = [key for key in required if key not in host]
    check(f"the host reported every value the deployed checks need (missing: {', '.join(missing) or 'none'})", not missing)

    # The containers: exactly these three, healthy, unrestarted, limited, and bound only where intended.
    expected_names = {spec["name"] for spec in DEPLOYED_CONTAINERS.values()}
    running = set(words(host, "containers_running_names"))
    check(f"exactly the three expected containers run (got {' '.join(sorted(running)) or 'none'})", running == expected_names)
    check(f"docker uses the classic image store (got {host.get('docker_driver') or 'nothing'})", host.get("docker_driver") == "overlay2")
    for key, spec in DEPLOYED_CONTAINERS.items():
        prefix, label = f"ctr_{key}_", spec["name"]
        got = lambda name: host.get(prefix + name, "")  # noqa: E731
        check(f"{label} is running and healthy (got {got('state') or 'nothing'}, {got('health') or 'nothing'})",
              got("state") == "running" and got("health") == "healthy")
        check(f"{label} has not restarted or been killed for memory (restarts {got('restarts') or '?'}, oom {got('oom') or '?'})",
              got("restarts") == "0" and got("oom") == "false")
        check(f"{label} runs as user {spec['user'] or '(the image default)'} (got {got('user') or '(the image default)'})",
              got("user") == spec["user"])
        check(f"{label} has its memory limit {spec['memory'] // MIB} MiB and {spec['pids']} processes "
              f"(got {number(host, prefix + 'memory') // MIB} MiB, {got('pids') or '?'})",
              got("memory") == str(spec["memory"]) and got("pids") == str(spec["pids"]))
        check(f"{label} restarts unless stopped (got {got('restart_policy') or 'nothing'})", got("restart_policy") == "unless-stopped")
        published = sorted(words(host, prefix + "published"))
        check(f"{label} publishes only {spec['published'] or 'nothing'} (got {published or 'nothing'})", published == spec["published"])
        mounts = words(host, prefix + "mounts")
        check(f"{label} has no Docker socket and no test directory mounted (mounts {mounts or 'none'})",
              "/var/run/docker.sock" not in mounts and "/app/tests" not in mounts)
        if spec["mounts"] is not None:
            check(f"{label} mounts only {spec['mounts'] or 'nothing'} (got {mounts or 'nothing'})", sorted(mounts) == sorted(spec["mounts"]))
        check(f"{label} is on the internal backend network", "docstore-backend" in words(host, prefix + "networks"))
    check(f"the backend network is internal (got {host.get('backend_network_internal') or 'nothing'})",
          host.get("backend_network_internal") == "true")

    # The release: the host's own record, the expected release, and what is running must all be one thing.
    check("the release record is readable", host.get("release_record") == "readable")
    check(f"the release record is a successful rehearsal deployment (got {host.get('release_deployment') or 'nothing'}, "
          f"{host.get('release_status') or 'nothing'}, rehearsal {host.get('release_rehearsal') or 'nothing'})",
          bool(host.get("release_deployment")) and host.get("release_status") == "succeeded"
          and host.get("release_kind") == "registry_release" and host.get("release_rehearsal") == "True")
    # The last attempt either succeeded, or failed and was rolled back to this release and verified from outside. A failed
    # attempt whose rollback is unfinished, failed or unverified is not a host in a known state, so it is not accepted.
    last, recovery = host.get("release_last_outcome"), host.get("release_last_recovery")
    check(f"the last deployment attempt succeeded, or failed and was rolled back and externally verified (got {last}, {recovery})",
          last == "succeeded" or (last == "deployment_failed" and recovery == "rollback_succeeded:passed"))
    check("the current record names the known-good release (equal, or restored by a rollback)",
          host.get("release_current_is_known_good") == "yes")
    check(f"the known-good commit is the expected {release['commit'][:12]} (got {host.get('release_commit', 'nothing')[:12]})",
          host.get("release_commit") == release["commit"])
    check("the checkout the scripts came from is at that commit", host.get("release_checkout_commit") == release["commit"])
    check(f"the known-good image is the expected {release['image_id'][:19]}... (got {host.get('release_image_id', 'nothing')[:19]}...)",
          host.get("release_image_id") == release["image_id"])
    check("the known-good registry digest is the expected one", host.get("release_manifest_digest") == release["manifest_digest"])
    check("the API and the agent run that image, and the record says so",
          {host.get("ctr_api_image"), host.get("ctr_agent_image"), host.get("release_api_image"),
           host.get("release_agent_image")} == {release["image_id"]})
    check("the image was built from that commit (its revision label)", host.get("ctr_api_revision") == release["commit"])

    # Runtime configuration: production mode, no development switch, and controlled providers on this disposable host.
    api = dict(item.split("=", 1) for item in words(host, "ctr_api_env"))
    agent = dict(item.split("=", 1) for item in words(host, "ctr_agent_env"))
    check(f"the API runs ENV=production, AUTH_MODE=session, release {release['commit'][:12]} "
          f"(got {api.get('ENV')}, {api.get('AUTH_MODE')}, {str(api.get('RELEASE'))[:12]})",
          api.get("ENV") == "production" and api.get("AUTH_MODE") == "session" and api.get("RELEASE") == release["commit"])
    check("the agent runs ENV=production, AUTH_MODE=session, the same release, and reaches the API on the internal network",
          agent.get("ENV") == "production" and agent.get("AUTH_MODE") == "session" and agent.get("RELEASE") == release["commit"]
          and agent.get("EXECUTION_API_URL") == "http://execution-api:8000")
    check("every local-only sign-in switch is off", all(api.get(flag) == "0" for flag in LOCAL_ONLY_FLAGS))
    check("the calendar, the issue tracker and the model are the controlled implementations (disposable host: no real providers)",
          api.get("CALENDAR_IMPL") == "fake" and api.get("TRACKER_IMPL") == "fake" and agent.get("AGENT_MODEL_PROVIDER") == "fake")

    # Secrets and the gateway login: who can read them, never what they say.
    for key, label in (("file_env", "the runtime environment file"), ("file_agent_env", "the agent environment file"),
                       ("file_db_env", "the database environment file"), ("file_gateway_password", "the gateway password file")):
        check(f"{label} is readable only by the deploy user (got {host.get(key) or 'nothing'})", host.get(key) == "ubuntu:600")
    check(f"the gateway login file is root:www-data 640 with at least one login (got {host.get('file_htpasswd') or 'nothing'})",
          host.get("file_htpasswd") == "root:www-data:640" and number(host, "htpasswd_users") >= 1)
    check(f"the TLS private key is readable only by root (got {host.get('file_tls_key') or 'nothing'})", host.get("file_tls_key") == "root:600")

    # The gateway as loaded: a login on everything not listed public, the upload limit, and only loopback upstreams.
    check("Nginx loads a login file", number(host, "gateway_login_files") >= 1)
    check(f"the gateway's upload limit is 151m (got {host.get('gateway_body_limit', '').strip() or 'nothing'})",
          words(host, "gateway_body_limit") == ["151m"])
    check("the gateway has the agent route and proxies only to the two loopback services",
          number(host, "gateway_agent_route") >= 1 and sorted(words(host, "gateway_proxy_targets")) == ["127.0.0.1:8000", "127.0.0.1:8001"])
    check("the gateway certificate is valid for at least another day", host.get("gateway_cert_valid_24h") == "yes")

    # Listeners and the firewall: the gateway and SSH are public, the services are loopback-only, nothing else listens.
    public = {int(port) for port in words(host, "listening") if port.isdigit()}
    loopback = {int(port) for port in words(host, "loopback_listening") if port.isdigit()}
    check(f"SSH and the gateway listen on every address and nothing unexpected does (got {sorted(public)})",
          PUBLIC_PORTS <= public <= ALLOWED_PUBLIC_PORTS)
    check(f"the API and the agent listen on loopback only and nothing else does (got {sorted(loopback)})",
          LOOPBACK_PORTS <= loopback <= ALLOWED_LOOPBACK_PORTS)
    check(f"the firewall has no rule for 8000, 8001, 5432 or 5000 (got {host.get('firewall_private_rules') or 'nothing'})",
          host.get("firewall_private_rules") == "0")

    # Readiness, from the host itself.
    try:
        api_ready, agent_ready = json.loads(host.get("ready_api") or "{}"), json.loads(host.get("ready_agent") or "{}")
    except ValueError:
        api_ready, agent_ready = {}, {}
    check("the API is ready and its schema is current", api_ready.get("status") == "ok" and api_ready.get("schema") == "current")
    check("the agent is ready on the controlled model", agent_ready.get("status") == "ok" and agent_ready.get("model_provider") == "fake")


def reachable(address: str, port: int, timeout: float = 6) -> bool:
    try:
        with socket.create_connection((address, port), timeout):
            return True
    except OSError:
        return False


def curl_program() -> str:
    """The operating system's curl.

    On Windows that is System32's, which verifies certificates with Windows
    itself, as health-check.ps1 does. Git's curl, often first on PATH, does not.
    """
    system = os.environ.get("SystemRoot")
    if system and Path(system, "System32", "curl.exe").is_file():
        return str(Path(system, "System32", "curl.exe"))
    found = shutil.which("curl")
    require(found, "curl is not available")
    return str(found)


def health_over_tls(url: str) -> tuple[bool, str]:
    """GET a health URL with curl's default certificate and host name checks.

    Python's verifier is not used: on Windows it also trusts the intermediate
    certificate store, where an expired copy of an issuer makes it reject a
    valid chain. The detail returned holds no address.
    """
    # -q first: no .curlrc, which could switch verification off.
    command = [curl_program(), "-q", "--silent", "--proto", "=https", "--connect-timeout", "10", "--max-time", "20",
               "--write-out", "\\n%{http_code}", url]
    done = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, check=False, timeout=60)
    if done.returncode != 0:
        reason = {7: "could not connect", 28: "timed out", 35: "TLS handshake failed",
                  60: "certificate not trusted"}.get(done.returncode, "request failed")
        return False, f"curl exit {done.returncode}: {reason}"
    body, _, code = done.stdout.rpartition(b"\n")
    if code.strip() != b"200":
        return False, f"HTTP {code.decode('ascii', errors='replace').strip()}"
    try:
        status = json.loads(body).get("status")
    except (ValueError, AttributeError):
        status = None
    return (True, "HTTP 200, status ok") if status == "ok" else (False, "HTTP 200 without status ok")


def judge_gateway_from_outside(report: Report, address: str, pem_b64: str) -> None:
    """The deployed host as a caller sees it. Every request is a read; the upload probe sends headers only."""
    check = report.check
    for port in (22, 80, 443):
        check(f"from outside: port {port} answers", reachable(address, port))
    for port in PRIVATE_PORTS:
        check(f"from outside: nothing answers on {port}", not reachable(address, port))
    context = pinned_tls.pinned_tls(pem_b64)
    check("the host published a certificate that can be used to verify its gateway", context is not None)
    if context is None:
        return
    status, detail = pinned_tls.get(address, context, "/health")
    check(f"GET /health over verified TLS answers 200 with status ok ({detail if status != 200 else detail.split(', ')[0]})",
          status == 200 and '"status":"ok"' in detail.replace(" ", ""))
    for path in ("/health/provider", "/agent/health"):
        status, detail = pinned_tls.get(address, context, path)
        check(f"GET {path} without a login is refused with 401 (got {status or detail})", status == 401)
    redirected, got = pinned_tls.redirects_to_https(address)
    check(f"http redirects to https with 301 (got {got})", redirected)
    line = pinned_tls.announced_oversize(address, context)
    check(f"a body announced as 151 MiB + 1 byte is refused by the gateway with 413 (got {line})", " 413 " in line)


def verify_host(settings: dict[str, Any], name: str, wait_minutes: float, state: str = "bootstrap",
                release_evidence: str | None = None) -> int:
    require(state in STATES, f"unknown state {state!r}")
    release = None
    if state == "deployed":
        require(release_evidence, "deployed verification needs the release evidence (--release-evidence)")
        release = load_release_expectation(Path(str(release_evidence)))
    paths = environment_paths(settings, name)
    address = state_attributes(paths)["module.compute.oci_core_instance.this"]["public_ip"]
    require(address != settings["public_ip"], "that is production's address; refusing to connect")
    ssh = shutil.which("ssh")
    require(ssh, "ssh is not on PATH")
    command = [str(ssh), "-i", paths["key"], "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
               "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={paths['known_hosts']}", f"ubuntu@{address}"]
    deadline = time.time() + wait_minutes * 60
    while subprocess.run([*command, "true"], capture_output=True, stdin=subprocess.DEVNULL, check=False).returncode != 0:
        require(time.time() < deadline, f"SSH did not answer within {wait_minutes:g} minutes")
        print("waiting for SSH...", flush=True)
        time.sleep(15)
    print(f"SSH answers; checking the host ({state} state)...", flush=True)
    script = (HERE / "host-verify.sh").read_bytes().replace(b"\r\n", b"\n")
    done = subprocess.run([*command, "sh -s" if state == "bootstrap" else f"sh -s -- {state}"], input=script,
                          capture_output=True, check=False, timeout=1800)
    text = done.stdout.decode("utf-8", errors="replace")
    # Local files hold addresses and the public certificate; the bootstrap record is kept next to the deployed one.
    report_path = Path(paths["host_report"])
    Path(report_path if state == "bootstrap" else report_path.with_name(f"host-verify-{state}.txt")).write_text(text, encoding="utf-8")
    report = Report()
    report.check("host checks ran to the end", done.returncode == 0 and "end=reached" in text)
    host = parse_host_report(text)
    certificate = host.pop("gateway_cert_b64", "")
    if state == "bootstrap":
        judge_host(report, host)
        report.check("from outside: SSH answers", reachable(address, 22))
        for port in (80, 443, 8000):
            report.check(f"from outside: nothing answers on {port}", not reachable(address, port))
    else:
        judge_deployed(report, host, release or {})
        judge_gateway_from_outside(report, address, certificate)
    healthy, detail = health_over_tls(f"https://{settings['public_ip']}/health")
    report.check(f"production /health answers over verified TLS ({detail})", healthy)
    host.pop("end", None)
    # The bootstrap record (taken when the VM was made) is kept; the deployed one is a section of its own.
    return record_checks(paths, "host" if state == "bootstrap" else state, report,
                         {"state": state, "observed": host, "production_health": detail})


def verify_destroyed(settings: dict[str, Any], name: str) -> int:
    paths = environment_paths(settings, name)
    report, oci = Report(), Oci(settings)
    state = Path(paths["state"])
    report.check("the state holds no resource", not state.is_file() or not read_json(state).get("resources"))
    for kind, items in usage_of(oci, settings).items():
        report.check(f"no {kind.replace('_', ' ')} named dsa-{name} remain",
                     not [i for i in items if i.get("display-name", "").startswith(f"dsa-{name}")])
    check_production(report, settings, oci)
    return record_checks(paths, "destroyed", report, {})


def evidence(settings: dict[str, Any], name: str) -> int:
    """A summary fit for the repository: no identifier, address or key."""
    paths = environment_paths(settings, name)
    variables = read_json(Path(paths["variables"]))
    manifest = read_json(Path(paths["manifest"]))
    document = {
        "environment": f"dsa-{name}", "written_at": utc_now(),
        "configuration": {k: variables[k] for k in
                          ("region", "shape", "boot_volume_gbs", "swap_size_gbs", "vcn_cidr", "subnet_cidr", "expires_on", "purpose")},
        "inbound": "TCP 22, 80, 443 from one operator address; ICMP type 3 code 4",
        "plans": {k: {"sha256": v["sha256"], "made": v["made"]} for k, v in manifest.items() if k in ("create", "destroy")},
        "capacity": read_json(Path(paths["capacity"])) if Path(paths["capacity"]).is_file() else None,
        "checks": read_json(Path(paths["checks"])) if Path(paths["checks"]).is_file() else None,
    }
    text = json.dumps(document, indent=2) + "\n"
    leaked = [a for a in re.findall(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", text) if ipaddress.ip_address(a).is_global]
    require(not leaked and "ocid1." not in text and "ssh-ed25519" not in text, "the summary would hold an identifier or address")
    Path(paths["evidence"]).write_text(text, encoding="utf-8")
    print(f"sanitized summary: {paths['evidence']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", help="adoption settings file")
    parser.add_argument("--name", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("paths", "capacity", "verify-state", "verify-cloud", "verify-destroyed", "evidence"):
        sub.add_parser(command)
    made = sub.add_parser("prepare")
    made.add_argument("--source-ip", required=True)
    made.add_argument("--owner", required=True)
    made.add_argument("--days", type=int, default=7)
    made.add_argument("--image", default="", help="default: production's source image")
    sub.add_parser("review").add_argument("--kind", choices=("create", "destroy"), required=True)
    gated = sub.add_parser("gate")
    gated.add_argument("--kind", choices=("create", "destroy"), required=True)
    gated.add_argument("--approved-sha256", required=True)
    verify = sub.add_parser("verify-host")
    verify.add_argument("--wait-minutes", type=float, default=10)
    verify.add_argument("--state", choices=STATES, default="bootstrap",
                        help="bootstrap: a new VM with nothing on it; deployed: the VM with a release")
    verify.add_argument("--release-evidence", help="deployed: the sanitized evidence file that names the expected release")
    args = parser.parse_args(argv)
    # Never fail on printing: -I ignores PYTHONIOENCODING, and a pipe is cp1252.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")

    try:
        settings = adoption_checks.load_settings(args.config)
        if args.command == "paths":
            check_config_dir()
            print(json.dumps(environment_paths(settings, args.name)))
        elif args.command == "prepare":
            prepare(settings, args.name, args.source_ip, args.owner, args.days, args.image)
        elif args.command == "capacity":
            return capacity(settings, args.name)
        elif args.command == "review":
            return review(settings, args.name, args.kind)
        elif args.command == "gate":
            return gate(settings, args.name, args.kind, args.approved_sha256)
        elif args.command == "verify-state":
            return verify_state(settings, args.name)
        elif args.command == "verify-cloud":
            return verify_cloud(settings, args.name)
        elif args.command == "verify-host":
            return verify_host(settings, args.name, args.wait_minutes, args.state, args.release_evidence)
        elif args.command == "verify-destroyed":
            return verify_destroyed(settings, args.name)
        elif args.command == "evidence":
            return evidence(settings, args.name)
        return 0
    except ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # a traceback could quote identifiers
        kind = "encoding fault" if isinstance(exc, UnicodeError) else f"unexpected {type(exc).__name__}"
        where = f"{args.command}" + (f", last OCI call: {last_call}" if last_call else "")
        print(f"ERROR: {kind} during {where}; nothing was verified", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
