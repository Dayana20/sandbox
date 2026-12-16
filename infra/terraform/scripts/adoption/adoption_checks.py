#!/usr/bin/env python3
"""Configuration and read-only checks for the production adoption.

Subcommands:
    config      print the resolved settings as JSON (for the PowerShell scripts)
    get KEY     print one setting (for the shell scripts)
    review      review the saved preview plan
    preflight   gates before the import, including live drift since the plan
    check-plan  run the safety checker on a saved plan
    state       verify the state after the import
    backup-state DEST   write `terraform state pull` to a new file
    run-logged --log FILE COMMAND...   run a command, showing and saving output

Nothing here calls OCI, applies a plan or writes Terraform state. Paths and
infrastructure identifiers come from the local configuration file
(adoption.example.json), terraform.tfvars and ~/.oci/config, never from code.
Identifiers are compared but not printed.
"""

from __future__ import annotations

import argparse
import configparser
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parents[3]
CHECKER = HERE.parent / "check_plan.py"

ADDRESSES = (
    "oci_core_vcn.this",
    "oci_core_internet_gateway.this",
    "oci_core_default_route_table.this",
    "oci_core_default_security_list.this[0]",
    "oci_core_subnet.public",
    "oci_core_instance.api",
)
INVENTORY = (
    "vcn", "internet-gateway", "route-table", "security-list", "subnet", "instance", "instance-vnics",
    "boot-attachment", "boot-volume", "all-vcns", "all-instances", "vcn-subnets", "vcn-route-tables",
    "vcn-security-lists", "vcn-internet-gateways", "vcn-nat-gateways", "vcn-service-gateways",
    "vcn-peering-gateways", "vcn-drg-attachments", "vcn-nsgs", "subnet-private-ips",
)

REQUIRED_SETTINGS = ("store_dir", "ssh_key", "ssh_user", "remote_app_dir", "container_name", "certificate_name")
OPTIONAL_SETTINGS = ("remote_release_dir", "renewal_cron_file", "terraform_dir", "oci_config_file")
# Values that reach a remote shell or a regular expression.
PATTERNS = {
    "ssh_user": r"[a-z_][a-z0-9_-]*",
    "remote_app_dir": r"/[A-Za-z0-9._/-]+",
    "remote_release_dir": r"/[A-Za-z0-9._/-]+",
    "renewal_cron_file": r"/[A-Za-z0-9._/-]+",
    "container_name": r"[A-Za-z0-9][A-Za-z0-9_.-]*",
    "certificate_name": r"[A-Za-z0-9][A-Za-z0-9_.-]*",
}


class ConfigError(ValueError):
    pass


# --- configuration ------------------------------------------------------------


def config_path(explicit: str | None) -> Path:
    chosen = explicit or os.environ.get("DOCSTORE_ADOPTION_CONFIG") or "~/.docstore/adoption.json"
    return Path(chosen).expanduser()


def read_tfvars(path: Path) -> dict[str, Any]:
    """The string and boolean assignments of a simple tfvars file."""
    values: dict[str, Any] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        found = re.match(r'\s*([a-z_]+)\s*=\s*(?:"([^"]*)"|(true|false))\s*(?:#.*)?$', line)
        if found:
            values[found[1]] = found[2] if found[2] is not None else found[3] == "true"
        elif line.strip() and not line.strip().startswith("#"):
            raise ConfigError(f"{path.name}: only simple string and boolean assignments are supported")
    return values


def load_settings(explicit: str | None = None) -> dict[str, Any]:
    path = config_path(explicit)
    if not path.is_file():
        raise ConfigError(f"no configuration file at {path}; copy adoption.example.json there")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError:
        raise ConfigError(f"{path} is not valid JSON") from None
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must hold a JSON object")
    unknown = sorted(set(raw) - set(REQUIRED_SETTINGS) - set(OPTIONAL_SETTINGS))
    if unknown:
        raise ConfigError(f"unknown settings: {', '.join(unknown)} (no secret belongs in this file)")
    missing = [key for key in REQUIRED_SETTINGS if not raw.get(key)]
    if missing:
        raise ConfigError(f"missing settings: {', '.join(missing)}")
    for key, value in raw.items():
        if not isinstance(value, str):
            raise ConfigError(f"{key} must be a string")
        if value and key in PATTERNS and (not re.fullmatch(PATTERNS[key], value) or ".." in value):
            raise ConfigError(f"{key} has characters that are not allowed")

    def local(value: str) -> Path:
        return Path(value).expanduser().resolve()

    store = local(raw["store_dir"])
    if store == REPOSITORY or REPOSITORY in store.parents:
        raise ConfigError("store_dir must be outside the repository")
    terraform_dir = local(raw["terraform_dir"]) if raw.get("terraform_dir") else REPOSITORY / "infra/terraform/envs/production"
    production = store / "terraform" / "production"

    settings: dict[str, Any] = {key: raw.get(key, "") for key in (*REQUIRED_SETTINGS, *OPTIONAL_SETTINGS)}
    settings.update(
        store_dir=store.as_posix(),
        ssh_key=local(raw["ssh_key"]).as_posix(),
        terraform_dir=terraform_dir.as_posix(),
        production_store=production.as_posix(),
        plan=(production / "adopt.tfplan").as_posix(),
        verify_plan=(production / "verify.tfplan").as_posix(),
        preview_log=(production / "adopt-preview.log").as_posix(),
        state=(production / "production.tfstate").as_posix(),
        state_backups=(production / "backups").as_posix(),
        applied_imports=(production / "imports.tf.applied").as_posix(),
        inventory=(store / "inventory").as_posix(),
        health=(store / "health").as_posix(),
        host_backups=(store / "host-backups").as_posix(),
        auth_check=(store / "authcheck").as_posix(),
    )

    tfvars_path = terraform_dir / "terraform.tfvars"
    if not tfvars_path.is_file():
        raise ConfigError(f"no terraform.tfvars in {terraform_dir}")
    tfvars = read_tfvars(tfvars_path)
    for key in ("region", "compartment_ocid", "availability_domain", "expected_public_ip"):
        if not tfvars.get(key):
            raise ConfigError(f"terraform.tfvars does not set {key}")
    if not re.fullmatch(r"(\d{1,3}\.){3}\d{1,3}", tfvars["expected_public_ip"]):
        raise ConfigError("expected_public_ip is not an IPv4 address")
    settings.update(
        region=tfvars["region"],
        compartment_ocid=tfvars["compartment_ocid"],
        availability_domain=tfvars["availability_domain"],
        public_ip=tfvars["expected_public_ip"],
        oci_profile=tfvars.get("oci_config_profile", "DEFAULT"),
    )

    # The key's location comes from the operator's own OCI configuration.
    oci_config = local(raw.get("oci_config_file") or "~/.oci/config")
    settings["oci_key_file"] = ""
    if oci_config.is_file():
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(oci_config, encoding="utf-8")
        profile = settings["oci_profile"]
        section = parser[profile] if profile in parser else {}
        if section.get("key_file"):
            settings["oci_key_file"] = local(section["key_file"].strip()).as_posix()
    return settings


# --- terraform ----------------------------------------------------------------


def executable(name: str) -> str:
    found = shutil.which(name)
    if found is None:
        raise ConfigError(f"{name} is not on PATH")
    return found


def terraform(settings: dict[str, Any], *args: str) -> bytes:
    done = subprocess.run(
        [executable("terraform"), f"-chdir={settings['terraform_dir']}", *args],
        capture_output=True,
        check=False,
    )
    if done.returncode != 0:
        # Terraform's message can hold identifiers; show only the exit code.
        raise ConfigError(f"terraform {args[0]} failed with exit code {done.returncode}")
    return done.stdout


def show_json(settings: dict[str, Any], *args: str) -> dict[str, Any]:
    return json.loads(terraform(settings, "show", "-json", *args).decode("utf-8-sig"))


def run_checker(settings: dict[str, Any], plan: str, *, allow_import: bool) -> int:
    document = terraform(settings, "show", "-json", plan)
    flags = ["--allow-import"] if allow_import else []
    sys.stdout.flush()
    return subprocess.run([sys.executable, str(CHECKER), *flags, "-"], input=document, check=False).returncode


# --- reporting ----------------------------------------------------------------


class Report:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def check(self, label: str, ok: bool) -> bool:
        print(("ok    " if ok else "FAIL  ") + label)
        if not ok:
            self.failures.append(label)
        return ok

    def finish(self) -> int:
        print("failures:", len(self.failures))
        return 1 if self.failures else 0


def sha256(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def blank(value: Any) -> Any:
    return None if value in ("", [], {}) else value


def one(value: Any) -> dict[str, Any]:
    if isinstance(value, list):
        return value[0] if value else {}
    return value or {}


def flat_tags(tags: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in (tags or {}).items():
        if isinstance(value, dict):
            out.update({f"{key}.{inner}": item for inner, item in value.items()})
        else:
            out[key] = value
    return out


def imports_of(settings: dict[str, Any]) -> dict[str, str]:
    current = Path(settings["terraform_dir"]) / "imports.tf"
    path = current if current.is_file() else Path(settings["applied_imports"])
    return dict(re.findall(r'(?m)^\s*to = (\S+)\n\s*id = "([^"]+)"', path.read_text(encoding="utf-8")))


def inventory_data(directory: Path, name: str) -> Any:
    return json.loads((directory / f"{name}.json").read_text(encoding="utf-8-sig"))["data"]


def backend_state_path(settings: dict[str, Any]) -> Path | None:
    record = Path(settings["terraform_dir"]) / ".terraform" / "terraform.tfstate"
    try:
        backend = json.loads(record.read_text(encoding="utf-8"))["backend"]
        if backend["type"] != "local":
            return None
        return Path(backend["config"]["path"]).resolve()
    except (OSError, ValueError, KeyError, TypeError):
        return None


# --- the saved plan -------------------------------------------------------------


def check_archive(report: Report, settings: dict[str, Any]) -> None:
    """The configuration, lock file and variables must still be the planned ones."""
    directory = Path(settings["terraform_dir"])
    archive = zipfile.ZipFile(settings["plan"])

    def unix(data: bytes) -> bytes:
        return data.replace(b"\r\n", b"\n")

    embedded = {n.split("/")[-1]: unix(archive.read(n)) for n in archive.namelist() if n.startswith("tfconfig/m-/")}
    on_disk = {p.name: unix(p.read_bytes()) for pattern in ("*.tf", "*.tf.json") for p in directory.glob(pattern)}
    report.check("configuration on disk equals the configuration inside the plan", embedded == on_disk)
    report.check(
        "provider lock file equals the one inside the plan",
        unix(archive.read(".terraform.lock.hcl")) == unix((directory / ".terraform.lock.hcl").read_bytes()),
    )


def check_variables(report: Report, settings: dict[str, Any], plan: dict[str, Any]) -> None:
    directory = Path(settings["terraform_dir"])
    planned = {name: entry.get("value") for name, entry in plan.get("variables", {}).items()}
    differing = [name for name, value in read_tfvars(directory / "terraform.tfvars").items() if planned.get(name) != value]
    report.check(
        "terraform.tfvars equals the plan's variables" + (f" (differs: {', '.join(differing)})" if differing else ""),
        not differing and not list(directory.glob("*.auto.tfvars*")),
    )


def plan_age_hours(plan: dict[str, Any]) -> tuple[float, float]:
    made = datetime.strptime(plan["timestamp"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    return made, (time.time() - made) / 3600


def review(settings: dict[str, Any]) -> int:
    report = Report()
    plan = show_json(settings, settings["plan"])
    inventory = Path(settings["inventory"])
    print("plan SHA-256:", sha256(Path(settings["plan"])))
    print("plan made:", plan.get("timestamp"), "| terraform", plan.get("terraform_version"))
    report.check(
        "complete, applyable and not errored",
        plan.get("complete") is True and plan.get("applyable") is True and plan.get("errored") is False,
    )
    changes = {c["address"]: c for c in plan.get("resource_changes", [])}
    report.check("exactly the six intended addresses", sorted(changes) == sorted(ADDRESSES) and len(plan["resource_changes"]) == 6)
    wanted = imports_of(settings)
    names = dict(zip(ADDRESSES, ("vcn", "internet-gateway", "route-table", "security-list", "subnet", "instance")))
    for address in ADDRESSES:
        entry = changes.get(address)
        if entry is None:
            continue
        change = entry["change"]
        imported = (change.get("importing") or {}).get("id")
        report.check(
            f"{address}: import with no change, nothing unknown, no replacement",
            change["actions"] == ["no-op"] and bool(imported) and change["before"] == change["after"]
            and "true" not in json.dumps(change.get("after_unknown", {})) and not change.get("replace_paths"),
        )
        report.check(
            f"{address}: identity matches imports.tf and the inventory",
            imported is not None and imported == wanted.get(address) == change["after"]["id"] == inventory_data(inventory, names[address])["id"],
        )
    for key in ("resource_drift", "deferred_changes", "action_invocations"):
        report.check(f"no {key}", not plan.get(key))
    report.check("every configuration check passed", all(c.get("status") == "pass" for c in plan.get("checks", [])))
    for name, output in sorted(plan.get("output_changes", {}).items()):
        print(f"      output {name}: {output['actions']} (state only)")
    check_archive(report, settings)
    check_variables(report, settings, plan)

    archive = zipfile.ZipFile(settings["plan"])
    main = archive.read("tfconfig/m-/main.tf").decode("utf-8").replace("\r\n", "\n")
    blocks = re.findall(r'^resource "\w+" "\w+" \{\n(.*?)^\}', main, re.M | re.S)
    report.check("prevent_destroy in every resource block", bool(blocks) and all(re.search(r"prevent_destroy\s*=\s*true", b) for b in blocks))
    everything = b"".join(archive.read(n) for n in archive.namelist())
    report.check("no private key or passphrase setting inside the plan", not re.search(rb"PRIVATE KEY|private_key_password|pass_phrase", everything))
    log = Path(settings["preview_log"])
    if report.check("preview log present", log.is_file()):
        report.check("no warning or error in the preview log", not re.search(r"\b(Warning|Error):", log.read_text(encoding="utf-8", errors="replace")))
    return report.finish()


# --- preflight ------------------------------------------------------------------


def plan_rule(rule: dict[str, Any], end: str) -> str:
    tcp, udp, icmp = one(rule.get("tcp_options")), one(rule.get("udp_options")), one(rule.get("icmp_options"))
    return str((
        rule["protocol"], rule[end], rule[end + "_type"], bool(rule["stateless"]), blank(rule.get("description")),
        (tcp.get("min"), tcp.get("max")) if tcp else None,
        (udp.get("min"), udp.get("max")) if udp else None,
        (icmp.get("type"), icmp.get("code", -1)) if icmp else None,
    ))


def live_rule(rule: dict[str, Any], end: str) -> str:
    def ports(options: Any) -> Any:
        if not options:
            return None
        span = options.get("destination-port-range") or {}
        return (span.get("min"), span.get("max"))

    icmp = rule.get("icmp-options")
    code = None if not icmp else (-1 if icmp.get("code") is None else icmp["code"])
    return str((
        rule["protocol"], rule[end], rule[end + "-type"], bool(rule["is-stateless"]), blank(rule.get("description")),
        ports(rule.get("tcp-options")), ports(rule.get("udp-options")),
        (icmp["type"], code) if icmp else None,
    ))


def compare(report: Report, label: str, planned: dict[str, Any], live: dict[str, Any]) -> None:
    differing = [key for key in planned if blank(planned[key]) != blank(live.get(key))]
    report.check(f"{label} unchanged since the plan" + (f" (differs: {', '.join(differing)})" if differing else ""), not differing)


def common(planned: dict[str, Any], live: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return (
        {"id": planned["id"], "compartment": planned["compartment_id"], "name": planned["display_name"],
         "state": planned["state"], "freeform_tags": planned.get("freeform_tags"), "defined_tags": planned.get("defined_tags")},
        {"id": live["id"], "compartment": live["compartment-id"], "name": live["display-name"],
         "state": live["lifecycle-state"], "freeform_tags": live.get("freeform-tags"), "defined_tags": flat_tags(live.get("defined-tags"))},
    )


def same_fields(a: dict[str, Any], b: dict[str, Any], planned: dict[str, Any], live: dict[str, Any], *keys: str) -> None:
    for key in keys:
        a[key], b[key] = planned.get(key), live.get(key.replace("_", "-"))


def compare_live(report: Report, before: dict[str, Any], inventory: Path) -> None:
    def data(name: str) -> Any:
        return inventory_data(inventory, name)

    planned, live = before["oci_core_vcn.this"], data("vcn")
    a, b = common(planned, live)
    same_fields(a, b, planned, live, "cidr_blocks", "dns_label", "default_route_table_id", "default_security_list_id", "default_dhcp_options_id")
    compare(report, "VCN", a, b)

    planned, live = before["oci_core_internet_gateway.this"], data("internet-gateway")
    a, b = common(planned, live)
    same_fields(a, b, planned, live, "vcn_id", "route_table_id")
    a["enabled"], b["enabled"] = planned["enabled"], live["is-enabled"]
    compare(report, "internet gateway", a, b)

    planned, live = before["oci_core_default_route_table.this"], data("route-table")
    a, b = common(planned, live)
    a["rules"] = sorted(str((r["destination"], r["destination_type"], r["network_entity_id"], blank(r.get("description")))) for r in planned["route_rules"])
    b["rules"] = sorted(str((r["destination"], r["destination-type"], r["network-entity-id"], blank(r.get("description")))) for r in live["route-rules"])
    compare(report, "route table", a, b)

    planned, live = before["oci_core_default_security_list.this[0]"], data("security-list")
    a, b = common(planned, live)
    for kind, end in (("ingress", "source"), ("egress", "destination")):
        a[kind] = sorted(plan_rule(r, end) for r in planned[f"{kind}_security_rules"])
        b[kind] = sorted(live_rule(r, end) for r in live[f"{kind}-security-rules"])
    compare(report, "security list and its rules", a, b)

    planned, live = before["oci_core_subnet.public"], data("subnet")
    a, b = common(planned, live)
    same_fields(a, b, planned, live, "cidr_block", "dns_label", "route_table_id", "security_list_ids", "dhcp_options_id",
                "vcn_id", "prohibit_public_ip_on_vnic", "prohibit_internet_ingress")
    compare(report, "subnet", a, b)

    planned, live = before["oci_core_instance.api"], data("instance")
    a, b = common(planned, live)
    same_fields(a, b, planned, live, "shape", "availability_domain", "fault_domain", "metadata", "extended_metadata")
    shape, live_shape = one(planned.get("shape_config")), live.get("shape-config") or {}
    options, live_options = one(planned.get("launch_options")), live.get("launch-options") or {}
    a.update(
        image=planned["image"], system_tags=planned.get("system_tags"),
        imds=one(planned["instance_options"])["are_legacy_imds_endpoints_disabled"],
        recovery=one(planned["availability_config"])["recovery_action"],
        plugins=sorted((p["name"], p["desired_state"]) for p in one(planned["agent_config"]).get("plugins_config", [])),
        size=(shape.get("ocpus"), shape.get("memory_in_gbs")),
        launch=(options.get("boot_volume_type"), options.get("firmware"), options.get("network_type")),
    )
    b.update(
        image=live["image-id"], system_tags=flat_tags(live.get("system-tags")),
        imds=live["instance-options"]["are-legacy-imds-endpoints-disabled"],
        recovery=live["availability-config"]["recovery-action"],
        plugins=sorted((p["name"], p["desired-state"]) for p in (live.get("agent-config") or {}).get("plugins-config") or []),
        size=(live_shape.get("ocpus"), live_shape.get("memory-in-gbs")),
        launch=(live_options.get("boot-volume-type"), live_options.get("firmware"), live_options.get("network-type")),
    )
    compare(report, "VM", a, b)

    vnics, attachments, boot = data("instance-vnics"), data("boot-attachment"), data("boot-volume")
    if report.check("exactly one VNIC and one boot volume attachment", len(vnics) == 1 and len(attachments) == 1):
        nic, source, vnic = one(planned["create_vnic_details"]), one(planned["source_details"]), vnics[0]
        compare(
            report, "network interface and addresses",
            {"subnet": nic["subnet_id"], "name": nic["display_name"], "host": nic["hostname_label"], "nsgs": nic.get("nsg_ids"),
             "skip_check": bool(nic.get("skip_source_dest_check")), "private": planned["private_ip"], "public": planned["public_ip"]},
            {"subnet": vnic["subnet-id"], "name": vnic["display-name"], "host": vnic["hostname-label"], "nsgs": vnic.get("nsg-ids"),
             "skip_check": bool(vnic.get("skip-source-dest-check")), "private": vnic["private-ip"], "public": vnic["public-ip"]},
        )
        compare(
            report, "boot volume",
            {"id": planned["boot_volume_id"], "size": source["boot_volume_size_in_gbs"], "vpus": source["boot_volume_vpus_per_gb"]},
            {"id": attachments[0]["boot-volume-id"], "size": str(boot["size-in-gbs"]), "vpus": str(boot["vpus-per-gb"])},
        )

    print("## network is still used only by this project")
    vcn_id = before["oci_core_vcn.this"]["id"]
    report.check("the planned VCN is the only one", [v["id"] for v in data("all-vcns")] == [vcn_id])
    report.check("the planned VM is the only instance", [v["id"] for v in data("all-instances")] == [before["oci_core_instance.api"]["id"]])
    for name, address in (
        ("vcn-subnets", "oci_core_subnet.public"),
        ("vcn-route-tables", "oci_core_default_route_table.this"),
        ("vcn-security-lists", "oci_core_default_security_list.this[0]"),
        ("vcn-internet-gateways", "oci_core_internet_gateway.this"),
    ):
        report.check(f"{name}: only the planned one", [v["id"] for v in data(name)] == [before[address]["id"]])
    report.check(
        "the only private IP in the subnet is the VM's",
        [p["ip-address"] for p in data("subnet-private-ips")] == [before["oci_core_instance.api"]["private_ip"]],
    )
    for name in ("vcn-nat-gateways", "vcn-service-gateways", "vcn-peering-gateways", "vcn-drg-attachments", "vcn-nsgs"):
        report.check(f"{name}: none", data(name) == [])


def preflight(settings: dict[str, Any], reviewed_sha256: str, max_plan_age_hours: float, max_inventory_minutes: float) -> int:
    """Applying a saved import plan writes the values captured in the plan and
    does not read OCI again, so freshness has to be established here."""
    report = Report()
    directory, plan_file = Path(settings["terraform_dir"]), Path(settings["plan"])
    print("## local")
    if not report.check("saved plan present", plan_file.is_file()):
        return report.finish()
    if not report.check("plan SHA-256 equals the reviewed value", sha256(plan_file) == reviewed_sha256.strip().lower()):
        return report.finish()
    state = Path(settings["state"])
    report.check("the initialized backend writes to the configured state file", backend_state_path(settings) == state.resolve())
    report.check("no state file yet", not state.exists())
    report.check("no errored.tfstate from an earlier attempt", not (directory / "errored.tfstate").exists())
    report.check("imports.tf present and no leftover from an earlier attempt",
                 (directory / "imports.tf").is_file() and not Path(settings["applied_imports"]).exists())
    report.check("no old verify.tfplan", not Path(settings["verify_plan"]).exists())

    plan = show_json(settings, settings["plan"])
    report.check("plan complete, applyable and not errored",
                 plan.get("complete") is True and plan.get("applyable") is True and plan.get("errored") is False)
    made, age = plan_age_hours(plan)
    report.check(f"plan age {age:.1f} h, limit {max_plan_age_hours:g} h", 0 <= age <= max_plan_age_hours)
    check_archive(report, settings)
    check_variables(report, settings, plan)

    inventory = Path(settings["inventory"])
    files = [inventory / f"{name}.json" for name in INVENTORY]
    missing = [f.name for f in files if not f.is_file()]
    if not report.check(f"all {len(files)} inventory files present" + (f" (missing: {', '.join(missing)})" if missing else ""), not missing):
        return report.finish()
    first = min(f.stat().st_mtime for f in files)
    minutes = (time.time() - first) / 60
    report.check(f"inventory age {minutes:.0f} min, limit {max_inventory_minutes:g} min", minutes <= max_inventory_minutes)
    report.check("inventory was collected after the plan was made", first > made)

    before = {c["address"]: c["change"]["before"] for c in plan.get("resource_changes", [])}
    if report.check("plan holds the six intended addresses", sorted(before) == sorted(ADDRESSES)):
        print("## live resources against the plan")
        compare_live(report, before, inventory)
    return report.finish()


# --- after the import -------------------------------------------------------------


def verify_state(settings: dict[str, Any], plan_file: str) -> int:
    report = Report()
    root = show_json(settings).get("values", {}).get("root_module", {})
    found = {r["address"]: r["values"] for r in root.get("resources", []) if r.get("mode") == "managed"}
    report.check("state holds exactly the six intended addresses and no module",
                 sorted(found) == sorted(ADDRESSES) and len(root.get("resources", [])) == 6 and not root.get("child_modules"))
    wanted = imports_of(settings)
    planned = {c["address"]: c["change"]["after"] for c in show_json(settings, plan_file).get("resource_changes", [])}
    for address in ADDRESSES:
        values, after = found.get(address), planned.get(address)
        if values is None or after is None:
            report.check(f"{address}: present in state and plan", False)
            continue
        report.check(f"{address}: ID in state matches imports.tf", values.get("id") == wanted.get(address) is not None)
        keys = ["display_name", "compartment_id"]
        if address == "oci_core_instance.api":
            keys += ["public_ip", "private_ip", "boot_volume_id"]
        differing = [k for k in keys if values.get(k) != after.get(k)]
        report.check(f"{address}: key values equal the plan" + (f" (differs: {', '.join(differing)})" if differing else ""), not differing)
    return report.finish()


def backup_state(settings: dict[str, Any], destination: str) -> int:
    data = terraform(settings, "state", "pull")
    try:
        document = json.loads(data.decode("utf-8-sig"))
        count = len(document["resources"])
    except (ValueError, KeyError, TypeError):
        print("state pull did not return a state document", file=sys.stderr)
        return 1
    with open(destination, "xb") as handle:
        handle.write(data)
    print(f"state backed up ({count} resources, serial {document.get('serial')}) to {destination}")
    return 0


def run_logged(log: str, command: list[str]) -> int:
    if not command:
        raise ConfigError("run-logged needs a command")
    argv = [executable(command[0]), *command[1:]]
    # Ctrl+C reaches the child, which stops in order; this process keeps logging.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    with open(log, "wb") as handle, subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
        assert child.stdout is not None
        for line in child.stdout:
            handle.write(line)
            handle.flush()
            sys.stdout.buffer.write(line)
            sys.stdout.flush()
    return child.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", help="settings file (default: DOCSTORE_ADOPTION_CONFIG or ~/.docstore/adoption.json)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("config")
    sub.add_parser("get").add_argument("key")
    sub.add_parser("review")
    pre = sub.add_parser("preflight")
    pre.add_argument("--reviewed-sha256", required=True)
    pre.add_argument("--max-plan-age-hours", type=float, default=24)
    pre.add_argument("--max-inventory-minutes", type=float, default=30)
    checker = sub.add_parser("check-plan")
    checker.add_argument("plan")
    checker.add_argument("--allow-import", action="store_true")
    sub.add_parser("state").add_argument("--plan", required=True, help="the plan that was applied")
    sub.add_parser("backup-state").add_argument("destination")
    logged = sub.add_parser("run-logged")
    logged.add_argument("--log", required=True)
    logged.add_argument("argv", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    try:
        if args.command == "run-logged":
            return run_logged(args.log, args.argv)
        settings = load_settings(args.config)
        if args.command == "config":
            print(json.dumps(settings))
        elif args.command == "get":
            if args.key not in settings:
                raise ConfigError(f"no setting called {args.key}")
            # No carriage return: the shell scripts use the value as it is.
            sys.stdout.buffer.write(f"{settings[args.key]}\n".encode())
        elif args.command == "review":
            return review(settings)
        elif args.command == "preflight":
            return preflight(settings, args.reviewed_sha256, args.max_plan_age_hours, args.max_inventory_minutes)
        elif args.command == "check-plan":
            return run_checker(settings, args.plan, allow_import=args.allow_import)
        elif args.command == "state":
            return verify_state(settings, args.plan)
        elif args.command == "backup-state":
            return backup_state(settings, args.destination)
        return 0
    except ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # a traceback could quote identifiers
        print(f"ERROR: unexpected {type(exc).__name__}; nothing was verified", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
