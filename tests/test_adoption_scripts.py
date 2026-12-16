"""Offline tests for infra/terraform/scripts/adoption.

Everything is synthetic and lives under tmp_path. `terraform`, `oci`, `ssh`,
`ssh-agent` and `ssh-add` are stand-ins: nothing contacts OCI or a VM, and the
real Terraform is never run.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "infra" / "terraform" / "scripts" / "adoption"
CHECKS = SCRIPTS / "adoption_checks.py"
WINDOWS = os.name == "nt"
POWERSHELL = shutil.which("powershell") if WINDOWS else None

PASSPHRASE = "synthetic-passphrase"
IP, PRIVATE_IP = "203.0.113.10", "10.0.1.10"
TENANCY = "ocid1.tenancy.oc1..synthetic"
IMAGE = "ocid1.image.oc1.iad.synthetic"
VCN = "ocid1.vcn.oc1.iad.synthetic"
IGW = "ocid1.internetgateway.oc1.iad.synthetic"
ROUTES = "ocid1.routetable.oc1.iad.synthetic"
LIST = "ocid1.securitylist.oc1.iad.synthetic"
SUBNET = "ocid1.subnet.oc1.iad.synthetic"
VM = "ocid1.instance.oc1.iad.synthetic"
BOOT = "ocid1.bootvolume.oc1.iad.synthetic"
DHCP = "ocid1.dhcpoptions.oc1.iad.synthetic"
IDS = {
    "oci_core_vcn.this": VCN,
    "oci_core_internet_gateway.this": IGW,
    "oci_core_default_route_table.this": ROUTES,
    "oci_core_default_security_list.this[0]": LIST,
    "oci_core_subnet.public": SUBNET,
    "oci_core_instance.api": VM,
}

# --- synthetic plan and inventory --------------------------------------------


def base(identifier: str, name: str) -> dict[str, Any]:
    return {"id": identifier, "compartment_id": TENANCY, "display_name": name, "state": "AVAILABLE",
            "freeform_tags": {}, "defined_tags": {"Oracle-Tags.CreatedBy": "synthetic"}}


def planned_values() -> dict[str, dict[str, Any]]:
    return {
        "oci_core_vcn.this": {**base(VCN, "net"), "cidr_blocks": ["10.0.0.0/16"], "dns_label": "net",
                              "default_route_table_id": ROUTES, "default_security_list_id": LIST,
                              "default_dhcp_options_id": DHCP},
        "oci_core_internet_gateway.this": {**base(IGW, "gw"), "enabled": True, "vcn_id": VCN, "route_table_id": None},
        "oci_core_default_route_table.this": {**base(ROUTES, "routes"), "route_rules": [
            {"destination": "0.0.0.0/0", "destination_type": "CIDR_BLOCK", "network_entity_id": IGW, "description": None}]},
        "oci_core_default_security_list.this[0]": {
            **base(LIST, "list"),
            "ingress_security_rules": [{"protocol": "6", "source": "0.0.0.0/0", "source_type": "CIDR_BLOCK",
                                        "stateless": False, "description": None, "tcp_options": [{"min": 22, "max": 22}],
                                        "udp_options": [], "icmp_options": []}],
            "egress_security_rules": [{"protocol": "all", "destination": "0.0.0.0/0", "destination_type": "CIDR_BLOCK",
                                       "stateless": False, "description": None, "tcp_options": [], "udp_options": [],
                                       "icmp_options": []}]},
        "oci_core_subnet.public": {**base(SUBNET, "subnet"), "cidr_block": "10.0.1.0/24", "dns_label": "sub",
                                   "route_table_id": ROUTES, "security_list_ids": [LIST], "dhcp_options_id": DHCP,
                                   "vcn_id": VCN, "prohibit_public_ip_on_vnic": False, "prohibit_internet_ingress": False},
        "oci_core_instance.api": {
            **base(VM, "api"), "state": "RUNNING", "shape": "VM.Standard.E2.1.Micro", "availability_domain": "AD-2",
            "fault_domain": "FAULT-DOMAIN-1", "image": IMAGE, "metadata": {"ssh_authorized_keys": "ssh-rsa synthetic"},
            "extended_metadata": {}, "system_tags": {}, "public_ip": IP, "private_ip": PRIVATE_IP, "boot_volume_id": BOOT,
            "instance_options": [{"are_legacy_imds_endpoints_disabled": True}],
            "availability_config": [{"recovery_action": "RESTORE_INSTANCE"}],
            "agent_config": [{"plugins_config": [{"name": "Bastion", "desired_state": "DISABLED"}]}],
            "shape_config": [{"ocpus": 1, "memory_in_gbs": 1}],
            "launch_options": [{"boot_volume_type": "PARAVIRTUALIZED", "firmware": "UEFI_64", "network_type": "PARAVIRTUALIZED"}],
            "create_vnic_details": [{"subnet_id": SUBNET, "display_name": "api", "hostname_label": "api", "nsg_ids": [],
                                     "skip_source_dest_check": False}],
            "source_details": [{"boot_volume_size_in_gbs": "50", "boot_volume_vpus_per_gb": "10"}]},
    }


def live(planned: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"id": planned["id"], "compartment-id": TENANCY, "display-name": planned["display_name"],
            "lifecycle-state": planned["state"], "freeform-tags": {},
            "defined-tags": {"Oracle-Tags": {"CreatedBy": "synthetic"}}, **extra}


def inventory() -> dict[str, Any]:
    p = planned_values()
    vcn = live(p["oci_core_vcn.this"], **{"cidr-blocks": ["10.0.0.0/16"], "dns-label": "net", "default-route-table-id": ROUTES,
                                          "default-security-list-id": LIST, "default-dhcp-options-id": DHCP})
    gateway = live(p["oci_core_internet_gateway.this"], **{"is-enabled": True, "vcn-id": VCN, "route-table-id": None})
    routes = live(p["oci_core_default_route_table.this"], **{"route-rules": [
        {"destination": "0.0.0.0/0", "destination-type": "CIDR_BLOCK", "network-entity-id": IGW, "description": None}]})
    rules = live(p["oci_core_default_security_list.this[0]"], **{
        "ingress-security-rules": [{"protocol": "6", "source": "0.0.0.0/0", "source-type": "CIDR_BLOCK", "is-stateless": False,
                                    "description": None, "udp-options": None, "icmp-options": None,
                                    "tcp-options": {"destination-port-range": {"min": 22, "max": 22}}}],
        "egress-security-rules": [{"protocol": "all", "destination": "0.0.0.0/0", "destination-type": "CIDR_BLOCK",
                                   "is-stateless": False, "description": None, "udp-options": None, "icmp-options": None,
                                   "tcp-options": None}]})
    subnet = live(p["oci_core_subnet.public"], **{
        "cidr-block": "10.0.1.0/24", "dns-label": "sub", "route-table-id": ROUTES, "security-list-ids": [LIST],
        "dhcp-options-id": DHCP, "vcn-id": VCN, "prohibit-public-ip-on-vnic": False, "prohibit-internet-ingress": False})
    instance = live(p["oci_core_instance.api"], **{
        "shape": "VM.Standard.E2.1.Micro", "availability-domain": "AD-2", "fault-domain": "FAULT-DOMAIN-1", "image-id": IMAGE,
        "metadata": {"ssh_authorized_keys": "ssh-rsa synthetic"}, "extended-metadata": {}, "system-tags": {},
        "instance-options": {"are-legacy-imds-endpoints-disabled": True},
        "availability-config": {"recovery-action": "RESTORE_INSTANCE"},
        "agent-config": {"plugins-config": [{"name": "Bastion", "desired-state": "DISABLED"}]},
        "shape-config": {"ocpus": 1.0, "memory-in-gbs": 1.0},
        "launch-options": {"boot-volume-type": "PARAVIRTUALIZED", "firmware": "UEFI_64", "network-type": "PARAVIRTUALIZED"}})
    vnic = {"subnet-id": SUBNET, "display-name": "api", "hostname-label": "api", "nsg-ids": [], "skip-source-dest-check": False,
            "private-ip": PRIVATE_IP, "public-ip": IP}
    data: dict[str, Any] = {
        "vcn": vcn, "internet-gateway": gateway, "route-table": routes, "security-list": rules, "subnet": subnet,
        "instance": instance, "instance-vnics": [vnic], "boot-attachment": [{"boot-volume-id": BOOT, "instance-id": VM}],
        "boot-volume": {"size-in-gbs": 50, "vpus-per-gb": 10}, "all-vcns": [vcn], "all-instances": [instance],
        "vcn-subnets": [subnet], "vcn-route-tables": [routes], "vcn-security-lists": [rules],
        "vcn-internet-gateways": [gateway], "subnet-private-ips": [{"ip-address": PRIVATE_IP}]}
    for name in ("vcn-nat-gateways", "vcn-service-gateways", "vcn-peering-gateways", "vcn-drg-attachments", "vcn-nsgs"):
        data[name] = []
    return data


FAKE_TERRAFORM = r'''
import json, os, sys
from pathlib import Path
work = Path(os.environ["FAKE_DIR"])
mode = os.environ.get("FAKE_MODE", "ok")
chdir = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("-chdir=")), ".")
args = [a for a in sys.argv[1:] if not a.startswith("-chdir=")]
command = args[0]
if command == "init":
    (Path(chdir) / ".terraform").mkdir(parents=True, exist_ok=True)
    sys.exit(0)
if command == "plan" and not any(a.startswith("-out=") for a in args):
    print("regions_visible = 1")  # check-oci.ps1's authentication check
    sys.exit(0)
with open(work / "calls.log", "a") as log:
    secret = "with-passphrase" if os.environ.get("OCI_private_key_password") else "no-passphrase"
    log.write("terraform " + " ".join(args) + " | " + secret + "\n")
state = Path(json.loads((Path(chdir) / ".terraform/terraform.tfstate").read_text())["backend"]["config"]["path"])
plan = json.loads((work / "plan.json").read_text())
if command == "show":
    files = [a for a in args[1:] if not a.startswith("-")]
    if files:
        if Path(files[0]).name == "verify.tfplan":
            for change in plan["resource_changes"]:
                change["change"].pop("importing")
                if mode == "verify-changes":
                    change["change"]["actions"] = ["update"]
        print(json.dumps(plan))
    else:
        print(json.dumps(json.loads(state.read_text())["show"]))
elif command == "state":
    sys.stdout.write(state.read_text())
elif command == "apply":
    resources = [{"address": c["address"], "mode": "managed", "values": c["change"]["after"]} for c in plan["resource_changes"]]
    saved = {"serial": 1, "resources": resources, "show": {"values": {"root_module": {"resources": resources}}}}
    if mode == "errored":
        (Path(chdir) / "errored.tfstate").write_text(json.dumps(saved))
        print("Error: Failed to save state"); sys.exit(1)
    state.write_text(json.dumps(saved))
    if mode == "apply-fails":
        print("Error: synthetic failure"); sys.exit(1)
    count = 5 if mode == "wrong-summary" else 6
    print(f"Apply complete! Resources: {count} imported, 0 added, 0 changed, 0 destroyed.")
elif command == "plan":
    out = next(a.split("=", 1)[1] for a in args if a.startswith("-out="))
    Path(out).write_text("synthetic")
    if mode == "plan-fails":
        print("Error: synthetic failure"); sys.exit(1)
    print("No changes.")
else:
    sys.exit(f"unexpected command {command}")
'''

FAKE_OCI = r'''
import os, sys
from pathlib import Path
with open(Path(os.environ["FAKE_DIR"]) / "calls.log", "a") as log:
    log.write("oci " + " ".join(sys.argv[1:]) + "\n")
if os.environ.get("OCI_CLI_PASSPHRASE") != "synthetic-passphrase":
    sys.exit("The provided passphrase is incorrect.")
print('{"data": []}')
'''


class Sandbox:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.tf = root / "with space" / "production"
        self.store = root / "store"
        self.fake = root / "fake"
        production = self.store / "terraform" / "production"
        for folder in (self.tf / ".terraform", production / "backups", self.store / "inventory", self.fake / "bin"):
            folder.mkdir(parents=True)
        self.plan = production / "adopt.tfplan"
        self.state = production / "production.tfstate"
        self.applied_imports = production / "imports.tf.applied"
        self.backups = production / "backups"
        self.log = production / "adopt-preview.log"

        (self.tf / "main.tf").write_text(
            'resource "oci_core_vcn" "this" {\n  lifecycle {\n    prevent_destroy = true\n  }\n}\n', encoding="utf-8")
        (self.tf / "imports.tf").write_text(
            "".join(f'import {{\n  to = {a}\n  id = "{i}"\n}}\n' for a, i in IDS.items()), encoding="utf-8")
        (self.tf / ".terraform.lock.hcl").write_text("# lock\n", encoding="utf-8")
        self.variables = {"region": "us-ashburn-1", "compartment_ocid": TENANCY, "availability_domain": "AD-2",
                          "expected_public_ip": IP, "network_ownership_confirmed": True}
        (self.tf / "terraform.tfvars").write_text("# synthetic\n" + "".join(
            f"{k} = {json.dumps(v)}\n" for k, v in self.variables.items()), encoding="utf-8")
        self.set_backend(self.state)

        key = root / "key.pem"
        key.write_text("not a key\n")
        (root / "oci-config").write_text(f"[DEFAULT]\nkey_file={key}\n", encoding="utf-8")
        self.settings = {
            "store_dir": str(self.store), "ssh_key": str(key), "ssh_user": "ubuntu", "remote_app_dir": "/home/ubuntu/app",
            "container_name": "api", "certificate_name": "cert.name", "terraform_dir": str(self.tf),
            "remote_release_dir": "/home/ubuntu/.releases", "renewal_cron_file": "/etc/cron.d/renew",
            "oci_config_file": str(root / "oci-config")}
        self.config = root / "adoption.json"
        self.write_config()

        self.write_plan()
        self.write_inventory(inventory())
        self.log.write_text("Plan: 6 to import, 0 to add, 0 to change, 0 to destroy.\n", encoding="utf-8")
        self.launcher("terraform", FAKE_TERRAFORM)
        self.launcher("oci", FAKE_OCI)

    def set_backend(self, path: Path) -> None:
        (self.tf / ".terraform" / "terraform.tfstate").write_text(
            json.dumps({"backend": {"type": "local", "config": {"path": str(path)}}}), encoding="utf-8")

    def write_config(self) -> None:
        self.config.write_text(json.dumps(self.settings), encoding="utf-8")

    def launcher(self, name: str, source: str) -> None:
        script = self.fake / f"fake_{name}.py"
        script.write_text(source, encoding="utf-8")
        if WINDOWS:
            (self.fake / "bin" / f"{name}.cmd").write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
        else:
            launcher = self.fake / "bin" / name
            launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
            launcher.chmod(0o755)

    def write_plan(self, *, age_hours: float = 1) -> None:
        values = planned_values()
        made = datetime.now(timezone.utc) - timedelta(hours=age_hours)
        document = {
            "format_version": "1.2", "terraform_version": "1.17.2", "planned_values": {}, "configuration": {},
            "errored": False, "complete": True, "applyable": True, "timestamp": made.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "variables": {k: {"value": v} for k, v in self.variables.items()},
            "resource_changes": [
                {"address": a, "mode": "managed", "provider_name": "registry.terraform.io/oracle/oci",
                 "change": {"actions": ["no-op"], "before": v, "after": v, "after_unknown": {}, "importing": {"id": v["id"]}}}
                for a, v in values.items()]}
        (self.fake / "plan.json").write_text(json.dumps(document), encoding="utf-8")
        with zipfile.ZipFile(self.plan, "w") as archive:
            for name in ("main.tf", "imports.tf"):
                archive.write(self.tf / name, f"tfconfig/m-/{name}")
            archive.write(self.tf / ".terraform.lock.hcl", ".terraform.lock.hcl")

    def write_inventory(self, data: dict[str, Any], *, age_minutes: float = 0) -> None:
        stamp = time.time() - age_minutes * 60
        for name, value in data.items():
            path = self.store / "inventory" / f"{name}.json"
            path.write_text(json.dumps({"data": value}), encoding="utf-8-sig")
            os.utime(path, (stamp, stamp))

    @property
    def sha256(self) -> str:
        import hashlib

        return hashlib.sha256(self.plan.read_bytes()).hexdigest()

    def environment(self, mode: str = "ok") -> dict[str, str]:
        blocked = re.compile(r"^(TF_|OCI_|CLIENT_HOST|DOCSTORE_)", re.I)
        env = {k: v for k, v in os.environ.items() if not blocked.match(k)}
        path_name = next(k for k in env if k.upper() == "PATH")
        env[path_name] = str(self.fake / "bin") + os.pathsep + env[path_name]
        env.update(FAKE_DIR=str(self.fake), FAKE_MODE=mode, DOCSTORE_ADOPTION_CONFIG=str(self.config))
        # The stand-ins must be what gets found, never a real tool.
        for name in ("terraform", "oci"):
            found = shutil.which(name, path=env[path_name])
            assert found and Path(found).parent == self.fake / "bin", name
        return env

    def checks(self, *args: str, mode: str = "ok") -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-I", str(CHECKS), "--config", str(self.config), *args],
                              env=self.environment(mode), capture_output=True, text=True, timeout=120)

    def preflight(self, *extra: str, sha: str | None = None) -> subprocess.CompletedProcess[str]:
        return self.checks("preflight", "--reviewed-sha256", sha or self.sha256, *extra)

    def calls(self) -> str:
        path = self.fake / "calls.log"
        return path.read_text() if path.exists() else ""


@pytest.fixture
def box(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


# --- repository hygiene -------------------------------------------------------


def test_scripts_hold_no_identifier_address_or_local_path():
    forbidden = {
        "OCID": r"ocid1\.[a-z]+\.oc1\.[a-z-]*\.[a-z0-9]{20,}",
        "IP address": r"\b(?!127\.0\.0\.1\b)(?:\d{1,3}\.){3}\d{1,3}\b",
        "home path": r"[Cc]:[\\/]+Users|/[a-z]/Users/|Desktop|Downloads",
        "key file": r"ssh-key-|oci-docstore|[\\/][\w.-]+\.key\b",
        "private key": r"-----BEGIN",
    }
    for path in SCRIPTS.iterdir():
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for label, pattern in forbidden.items():
            assert not re.search(pattern, text), f"{path.name}: {label}"


def test_shell_scripts_use_lf_and_parse():
    shell = bash_program()
    for path in SCRIPTS.glob("*.sh"):
        assert b"\r" not in path.read_bytes(), path.name
        if shell:
            assert subprocess.run([shell, "-n", path.as_posix()]).returncode == 0, path.name


@pytest.mark.skipif(not POWERSHELL, reason="needs Windows PowerShell")
@pytest.mark.parametrize("name", sorted(p.name for p in SCRIPTS.glob("*.ps1")))
def test_powershell_scripts_parse(name: str):
    command = (f"$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{SCRIPTS / name}',"
               "[ref]$null,[ref]$e); $e.Count")
    done = subprocess.run([str(POWERSHELL), "-NoProfile", "-Command", command], capture_output=True, text=True)
    assert done.stdout.strip() == "0", done.stdout + done.stderr


def test_example_configuration_lists_only_known_settings():
    example = json.loads((SCRIPTS / "adoption.example.json").read_text(encoding="utf-8"))
    source = CHECKS.read_text(encoding="utf-8")
    assert all(f'"{key}"' in source for key in example)
    assert "REPLACE" in example["ssh_key"]


# --- configuration ------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"ssh_key": ""}, "missing settings"),
        ({"passphrase": "x"}, "unknown settings"),
        ({"remote_app_dir": "/home/a; rm -rf /"}, "not allowed"),
        ({"remote_app_dir": "/home/../etc"}, "not allowed"),
        ({"container_name": "a'b"}, "not allowed"),
        ({"store_dir": str(ROOT / "store")}, "outside the repository"),
    ],
)
def test_unusable_configuration_is_refused(box: Sandbox, change: dict[str, str], message: str):
    box.settings.update(change)
    box.write_config()
    done = box.checks("config")
    assert done.returncode == 2 and message in done.stderr


def test_get_prints_one_value_without_a_carriage_return(box: Sandbox):
    done = subprocess.run([sys.executable, "-I", str(CHECKS), "--config", str(box.config), "get", "ssh_user"],
                          capture_output=True)
    assert done.stdout == b"ubuntu\n"


# --- review and preflight -----------------------------------------------------


def test_review_and_preflight_accept_an_unchanged_plan(box: Sandbox):
    done = box.checks("review")
    assert done.returncode == 0, done.stdout + done.stderr
    done = box.preflight()
    assert done.returncode == 0, done.stdout + done.stderr
    assert "ocid1." not in done.stdout and IP not in done.stdout


def test_a_different_plan_is_refused_before_anything_else(box: Sandbox):
    done = box.preflight(sha="0" * 64)
    assert done.returncode == 1 and "SHA-256" in done.stdout
    assert "terraform" not in box.calls()


def test_an_old_plan_is_refused_whatever_the_file_time_says(box: Sandbox):
    box.write_plan(age_hours=30)
    os.utime(box.plan)
    done = box.preflight()
    assert done.returncode == 1 and "FAIL  plan age" in done.stdout


def test_inventory_must_be_recent_and_newer_than_the_plan(box: Sandbox):
    box.write_plan(age_hours=0.1)
    box.write_inventory(inventory(), age_minutes=10)
    done = box.preflight()
    assert done.returncode == 1 and "FAIL  inventory was collected after the plan" in done.stdout
    box.write_plan(age_hours=5)
    box.write_inventory(inventory(), age_minutes=45)
    done = box.preflight()
    assert done.returncode == 1 and "FAIL  inventory age" in done.stdout


def drift_rule(data: dict[str, Any]) -> None:
    data["security-list"]["ingress-security-rules"][0]["tcp-options"]["destination-port-range"] = {"min": 8000, "max": 8000}


def drift_tags(data: dict[str, Any]) -> None:
    data["instance"]["freeform-tags"] = {"added": "later"}


def drift_vnic(data: dict[str, Any]) -> None:
    data["instance-vnics"][0]["skip-source-dest-check"] = True


def drift_other_subnet(data: dict[str, Any]) -> None:
    data["vcn-subnets"] = [{**data["subnet"], "id": "ocid1.subnet.oc1.iad.other"}]


def drift_new_member(data: dict[str, Any]) -> None:
    data["subnet-private-ips"].append({"ip-address": "10.0.1.99"})


@pytest.mark.parametrize("drift", [drift_rule, drift_tags, drift_vnic, drift_other_subnet, drift_new_member])
def test_a_change_in_oci_after_the_plan_is_refused(box: Sandbox, drift: Any):
    data = inventory()
    drift(data)
    box.write_inventory(data)
    done = box.preflight()
    assert done.returncode == 1 and "FAIL" in done.stdout, done.stdout + done.stderr


def leftover_state(box: Sandbox) -> None:
    box.state.write_text("{}")


def leftover_errored(box: Sandbox) -> None:
    (box.tf / "errored.tfstate").write_text("{}")


def leftover_imports(box: Sandbox) -> None:
    box.applied_imports.write_text("")


def other_backend(box: Sandbox) -> None:
    box.set_backend(box.root / "elsewhere.tfstate")


def edited_configuration(box: Sandbox) -> None:
    (box.tf / "main.tf").write_text("# edited\n")


def edited_variables(box: Sandbox) -> None:
    path = box.tf / "terraform.tfvars"
    path.write_text(path.read_text().replace('"AD-2"', '"AD-1"'))


def missing_query(box: Sandbox) -> None:
    (box.store / "inventory" / "vcn-nsgs.json").unlink()


@pytest.mark.parametrize(
    "damage",
    [leftover_state, leftover_errored, leftover_imports, other_backend, edited_configuration, edited_variables, missing_query],
)
def test_local_conditions_that_block_the_import(box: Sandbox, damage: Any):
    sha = box.sha256
    damage(box)
    done = box.preflight(sha=sha)
    assert done.returncode == 1 and "FAIL" in done.stdout, done.stdout + done.stderr


def test_check_plan_passes_the_checker_exit_code_through(box: Sandbox):
    assert box.checks("check-plan", str(box.plan), "--allow-import").returncode == 0
    assert box.checks("check-plan", str(box.plan)).returncode == 1


# --- state ---------------------------------------------------------------------


def save_state(box: Sandbox, change: Any = None) -> None:
    resources = [{"address": a, "mode": "managed", "values": v} for a, v in planned_values().items()]
    if change:
        change(resources)
    box.state.write_text(json.dumps({"serial": 1, "resources": resources, "show": {"values": {"root_module": {"resources": resources}}}}))


def drop_one(resources: list[Any]) -> None:
    resources.pop()


def add_one(resources: list[Any]) -> None:
    resources.append({"address": "oci_core_vcn.extra", "mode": "managed", "values": {"id": "x"}})


def other_id(resources: list[Any]) -> None:
    resources[0]["values"] = {**resources[0]["values"], "id": "ocid1.vcn.oc1.iad.other"}


def other_address(resources: list[Any]) -> None:
    resources[-1]["values"] = {**resources[-1]["values"], "public_ip": "203.0.113.99"}


def test_state_verification(box: Sandbox):
    save_state(box)
    done = box.checks("state", "--plan", str(box.plan))
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize("change", [drop_one, add_one, other_id, other_address])
def test_state_verification_rejects_a_wrong_state(box: Sandbox, change: Any):
    save_state(box, change)
    assert box.checks("state", "--plan", str(box.plan)).returncode == 1


def test_state_backup_never_overwrites(box: Sandbox):
    save_state(box)
    target = box.backups / "one.tfstate"
    assert box.checks("backup-state", str(target)).returncode == 0
    first = target.read_bytes()
    assert box.checks("backup-state", str(target)).returncode == 2
    assert target.read_bytes() == first


# --- apply-adoption.ps1 with stand-in tools -----------------------------------

HARNESS = r'''
param($Script, $Sha, $Confirm, $Secret, [switch]$CheckOnly)
function global:Read-Host {
    param($Prompt, [switch]$AsSecureString)
    if ($AsSecureString) { return (ConvertTo-SecureString $env:HARNESS_SECRET -AsPlainText -Force) }
    $env:HARNESS_CONFIRM
}
$env:HARNESS_SECRET = $Secret
$env:HARNESS_CONFIRM = $Confirm
try { & $Script -ReviewedSha256 $Sha -CheckOnly:$CheckOnly }
finally { "left-in-environment=$([bool]($env:OCI_private_key_password -or $env:OCI_CLI_PASSPHRASE))" }
'''


def apply_script(box: Sandbox, *, mode: str = "ok", confirm: str = "IMPORT 6", secret: str = PASSPHRASE,
                 check_only: bool = False, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    harness = box.root / "harness.ps1"
    harness.write_text(HARNESS, encoding="utf-8")
    command = [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(harness),
               "-Script", str(SCRIPTS / "apply-adoption.ps1"), "-Sha", box.sha256, "-Confirm", confirm, "-Secret", secret]
    if check_only:
        command.append("-CheckOnly")
    env = box.environment(mode) | (extra_env or {})
    return subprocess.run(command, env=env, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)


def nothing_applied(box: Sandbox) -> None:
    assert "terraform apply" not in box.calls()
    assert not box.state.exists()
    assert (box.tf / "imports.tf").exists()


@pytest.mark.skipif(not POWERSHELL, reason="needs Windows PowerShell")
class TestApplyScript:
    def test_check_only_stops_after_the_gates(self, box: Sandbox):
        done = apply_script(box, check_only=True)
        assert done.returncode == 0 and "all gates passed" in done.stdout, done.stdout + done.stderr
        nothing_applied(box)
        assert "oci " not in box.calls()

    def test_without_the_exact_confirmation_nothing_happens(self, box: Sandbox):
        done = apply_script(box, confirm="import 6")
        assert done.returncode != 0
        nothing_applied(box)

    def test_a_wrong_passphrase_is_found_before_the_apply(self, box: Sandbox):
        done = apply_script(box, secret="mistyped")
        assert done.returncode != 0 and "authentication failed" in done.stderr + done.stdout
        nothing_applied(box)
        assert "left-in-environment=False" in done.stdout

    def test_an_override_variable_stops_the_script(self, box: Sandbox):
        done = apply_script(box, extra_env={"TF_VAR_region": "elsewhere"})
        assert done.returncode != 0
        nothing_applied(box)

    def test_success(self, box: Sandbox):
        done = apply_script(box)
        assert done.returncode == 0 and "IMPORT VERIFIED" in done.stdout, done.stdout + done.stderr
        assert not (box.tf / "imports.tf").exists() and box.applied_imports.exists()
        assert not box.plan.exists() and list(box.backups.glob("adopt-applied-*.tfplan"))
        assert list(box.backups.glob("production-*.tfstate"))
        assert not (box.state.parent / "verify.tfplan").exists()
        assert "left-in-environment=False" in done.stdout
        calls = box.calls().splitlines()
        applies = [c for c in calls if c.startswith("terraform apply")]
        assert len(applies) == 1 and applies[0].endswith("with-passphrase")
        assert "-input=false -no-color" in applies[0] and "adopt.tfplan" in applies[0]
        # Reading a plan or state needs no passphrase, and gets none.
        assert all(c.endswith("no-passphrase") for c in calls if c.startswith(("terraform show", "terraform state")))
        everything = "".join(p.read_text(errors="ignore") for p in box.root.rglob("*") if p.is_file() and p.suffix in {".log", ".tfstate"})
        assert PASSPHRASE not in everything

    @pytest.mark.parametrize("mode", ["apply-fails", "wrong-summary"])
    def test_a_failed_apply_keeps_the_inputs_and_backs_up_state(self, box: Sandbox, mode: str):
        done = apply_script(box, mode=mode)
        assert done.returncode != 0 and "IMPORT VERIFIED" not in done.stdout
        assert box.state.exists() and list(box.backups.glob("production-*.tfstate"))
        assert (box.tf / "imports.tf").exists() and box.plan.exists()
        assert box.calls().count("terraform apply") == 1 and "terraform plan" not in box.calls()
        assert "left-in-environment=False" in done.stdout

    def test_state_that_could_not_be_saved_is_preserved(self, box: Sandbox):
        done = apply_script(box, mode="errored")
        assert done.returncode != 0 and "errored.tfstate" in done.stdout + done.stderr
        assert (box.tf / "errored.tfstate").exists() and list(box.backups.glob("errored-*.tfstate"))

    def test_a_verification_plan_with_changes_is_kept_and_reported(self, box: Sandbox):
        done = apply_script(box, mode="verify-changes")
        assert done.returncode != 0 and "IMPORT VERIFIED" not in done.stdout
        assert (box.state.parent / "verify.tfplan").exists()
        assert box.calls().count("terraform apply") == 1


# --- backup-host.sh with stand-in ssh -----------------------------------------


def bash_program() -> str | None:
    if not WINDOWS:
        return shutil.which("bash")
    git = shutil.which("git")
    if not git:
        return None
    # Git's bash, not the WSL launcher that may also be called bash. git.exe
    # may sit in cmd/, bin/ or mingw64/bin/ below the installation folder.
    for folder in Path(git).parents:
        candidate = folder / "usr" / "bin" / "bash.exe"
        if candidate.is_file():
            return str(candidate)
    return None


MARKER = b"SECRET-MARKER-7f3a"
HOST_FILES = (
    "home/ubuntu/app/.env", "home/ubuntu/app/secrets/team5-token.json", "etc/nginx/.htpasswd", "etc/nginx/nginx.conf",
    "etc/nginx/sites-available/site.conf", "etc/letsencrypt/live/cert.name/privkey.pem",
    "etc/letsencrypt/archive/cert.name/privkey1.pem", "etc/letsencrypt/renewal/cert.name.conf", "etc/cron.d/renew",
)


class Backup:
    def __init__(self, box: Sandbox) -> None:
        self.box = box
        self.bash = bash_program()
        if not self.bash:
            pytest.skip("needs bash")
        self.host = box.root / "vm"
        for name in HOST_FILES:
            path = self.host / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(MARKER + b"\n")
        self.bin = box.root / "shell-bin"
        self.bin.mkdir()
        self.scratch = box.root / "tmp"
        self.scratch.mkdir()
        self.out = box.store / "host-backups"
        # ssh runs the remote command here, against the synthetic VM; sudo is dropped.
        self.tool("ssh", 'cmd="${@: -1}"\n[ "$cmd" = "sudo -n true" ] && exit 0\ncmd="${cmd#sudo -n }"\n'
                         'cmd="${cmd/cd \\//cd \\"$FAKE_VM\\"}"\neval "$cmd"\n')
        self.tool("ssh-agent", '[ "$1" = -k ] || echo "SSH_AUTH_SOCK=x; export SSH_AUTH_SOCK;"\n')
        self.tool("ssh-add", "exit 0\n")
        # The real gpg, with a fixed test passphrase in place of the prompt.
        self.tool("gpg", 'real=$(PATH="${PATH#*:}" command -v gpg)\n'
                         'exec "$real" --batch --pinentry-mode loopback --passphrase synthetic "$@"\n')

    def tool(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_bytes(f"#!/usr/bin/env bash\n{body}".encode())
        path.chmod(0o755)

    def run(self, script: str = "backup-host.sh", *args: str) -> subprocess.CompletedProcess[str]:
        env = self.box.environment()
        env.update(FAKE_VM=self.host.as_posix(), TMPDIR=self.scratch.as_posix())
        prologue = (
            'd=$(cygpath -u "$1" 2>/dev/null || echo "$1"); export PATH="$d:$PATH:/usr/bin:/mingw64/bin"; '
            '[ "$(command -v ssh)" = "$d/ssh" ] || exit 99; command -v gpg >/dev/null && '
            'PATH="${PATH#*:}" command -v gpg >/dev/null || exit 98; shift; exec bash "$@"'
        )
        done = subprocess.run(
            [str(self.bash), "-c", prologue, "-", self.bin.as_posix(), (SCRIPTS / script).as_posix(), *args],
            env=env, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL,
        )
        if done.returncode == 98:
            pytest.skip("needs gpg")
        assert done.returncode != 99, "the stand-in ssh was not picked up"
        return done

    def files(self) -> list[Path]:
        return sorted(self.out.iterdir()) if self.out.exists() else []

    def assert_no_plaintext(self) -> None:
        for folder in (self.box.store, self.scratch):
            for path in folder.rglob("*"):
                if path.is_file():
                    data = path.read_bytes()
                    assert MARKER not in data, path
                    assert not data.startswith(b"\x1f\x8b") and data[257:262] != b"ustar", path


def test_backup_is_encrypted_verified_and_leaves_no_plaintext(box: Sandbox):
    backup = Backup(box)
    done = backup.run()
    assert done.returncode == 0 and "BACKUP VERIFIED" in done.stdout, done.stdout + done.stderr
    (only,) = backup.files()
    assert only.name.endswith(".tar.gz.gpg")
    backup.assert_no_plaintext()


@pytest.mark.parametrize("missing", ["home/ubuntu/app/secrets/team5-token.json", "home/ubuntu/app/.env", "etc/nginx/.htpasswd"])
def test_an_incomplete_backup_is_removed(box: Sandbox, missing: str):
    backup = Backup(box)
    (backup.host / missing).unlink()
    done = backup.run()
    assert done.returncode != 0 and "BACKUP VERIFIED" not in done.stdout, done.stdout + done.stderr
    assert backup.files() == []
    backup.assert_no_plaintext()


def test_backup_refuses_a_folder_inside_a_repository(box: Sandbox):
    backup = Backup(box)
    if not shutil.which("git"):
        pytest.skip("needs git")
    subprocess.run(["git", "init", "-q", str(box.store)], check=True)
    done = backup.run()
    assert done.returncode != 0 and "Git repository" in done.stderr


# --- the other operator scripts ------------------------------------------------

PROMPTS = r"""
function global:Read-Host {
    param($Prompt, [switch]$AsSecureString)
    ConvertTo-SecureString 'synthetic-passphrase' -AsPlainText -Force
}
"""


def powershell(box: Sandbox, body: str, mode: str = "ok", extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    harness = box.root / "harness.ps1"
    harness.write_text(body, encoding="utf-8")
    return subprocess.run(
        [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
        env=box.environment(mode) | (extra_env or {}), capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL,
    )


@pytest.mark.skipif(not POWERSHELL, reason="needs Windows PowerShell")
class TestOtherPowerShellScripts:
    def test_check_oci_only_reads_and_replaces_only_its_own_files(self, box: Sandbox):
        unrelated = box.store / "inventory" / "keep-me.json"
        unrelated.write_text("{}")
        done = powershell(box, PROMPTS + f"& '{SCRIPTS / 'check-oci.ps1'}'\n")
        assert done.returncode == 0 and "All checks passed" in done.stdout, done.stdout + done.stderr
        assert unrelated.exists()
        queries = [line for line in box.calls().splitlines() if line.startswith("oci ")]
        assert queries and all(re.search(r" (get|list|list-vnics|structured-search)\b", q) for q in queries), queries
        assert "terraform apply" not in box.calls()

    def test_check_oci_refuses_an_override_variable(self, box: Sandbox):
        done = powershell(box, PROMPTS + f"& '{SCRIPTS / 'check-oci.ps1'}'\n", extra_env={"OCI_CLI_ENDPOINT": "x"})
        assert done.returncode != 0 and "oci " not in box.calls()

    @pytest.mark.parametrize("mode", ["plan-fails", "rejected"])
    def test_a_preview_that_is_not_accepted_leaves_no_plan_to_approve(self, box: Sandbox, mode: str):
        box.plan.unlink()
        if mode == "rejected":
            document = json.loads((box.fake / "plan.json").read_text())
            document["resource_changes"][0]["change"]["actions"] = ["update"]
            (box.fake / "plan.json").write_text(json.dumps(document))
        done = powershell(box, PROMPTS + f"& '{SCRIPTS / 'preview-adoption.ps1'}'\n", mode=mode)
        assert done.returncode != 0 and "plan SHA-256" not in done.stdout, done.stdout + done.stderr
        assert not box.plan.exists()
        assert bool(list(box.plan.parent.glob("rejected-*.tfplan"))) == (mode == "rejected")

    @pytest.mark.parametrize("name", ["TF_HOME_OVERRIDE", "TF_REATTACH_PROVIDERS", "OCI_CLI_KEY_FILE"])
    def test_variables_that_redirect_credentials_are_refused(self, box: Sandbox, name: str):
        done = apply_script(box, extra_env={name: "x"})
        assert done.returncode != 0 and name in done.stdout + done.stderr
        nothing_applied(box)

    def test_preview_will_not_replace_an_existing_plan(self, box: Sandbox):
        before = box.sha256
        done = powershell(box, PROMPTS + f"& '{SCRIPTS / 'preview-adoption.ps1'}'\n")
        assert done.returncode != 0 and box.sha256 == before and "terraform plan" not in box.calls()

    def health(self, box: Sandbox, label: str, provider: str = "401") -> subprocess.CompletedProcess[str]:
        # curl and the certificate lookup are replaced: no network at all.
        stub = f"""
function global:curl.exe {{
    $url = $args[-1]
    if ($url -like '*:8000*') {{ '000' }} elseif ($url -like 'http://*') {{ '301' }}
    elseif ($url -like '*/health/provider' -or $url -like '*/files') {{ '{provider}' }} else {{ '200' }}
}}
function global:cmd {{ 'notAfter=Jan  1 00:00:00 2030 GMT' }}
& '{SCRIPTS / 'health-check.ps1'}' -Label {label}
exit $LASTEXITCODE
"""
        return powershell(box, stub)

    def test_health_check_compares_post_with_pre(self, box: Sandbox):
        assert self.health(box, "post").returncode == 1, "no baseline must not pass"
        done = self.health(box, "pre")
        assert done.returncode == 0, done.stdout + done.stderr
        assert self.health(box, "post").returncode == 0
        done = self.health(box, "post", provider="200")
        assert done.returncode == 1 and "FAIL" in done.stdout


HEALTHY = """booted_at=2026-01-01 00:00:00
commit=abc
container=status=running started=2026-01-01 restarts=0 image=x
port_8000_listeners=127.0.0.1:8000 
local_health=200
nginx_config=valid
disk_root=1G 2G
"""


def host_check(box: Sandbox, label: str, answer: str) -> subprocess.CompletedProcess[str]:
    shell = Backup(box) if not hasattr(box, "shell") else box.shell
    box.shell = shell  # type: ignore[attr-defined]
    reply = box.root / "reply.txt"
    reply.write_bytes(answer.encode())
    shell.tool("ssh", f'cat >/dev/null\ncat "{reply.as_posix()}"\n')
    return shell.run("host-check.sh", label)


def test_host_check_requires_health_and_an_unchanged_host(box: Sandbox):
    assert host_check(box, "post", HEALTHY).returncode != 0, "no baseline must not pass"
    done = host_check(box, "pre", HEALTHY)
    assert done.returncode == 0, done.stdout + done.stderr
    assert host_check(box, "post", HEALTHY.replace("1G 2G", "9G 9G")).returncode == 0
    assert host_check(box, "post", HEALTHY.replace("restarts=0", "restarts=1")).returncode != 0
    assert host_check(box, "pre", HEALTHY.replace("local_health=200", "local_health=502")).returncode != 0
