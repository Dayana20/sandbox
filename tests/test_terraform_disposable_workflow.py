"""The guarded disposable workflow, offline.

Unit tests run anywhere. The end-to-end tests run `disposable.ps1` with the real
Terraform and OCI provider, a stand-in OCI CLI and synthetic everything else;
they need Windows and TERRAFORM_OFFLINE_PLAN=1. Nothing contacts OCI.
"""

from __future__ import annotations

import base64
import copy
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "infra" / "terraform" / "scripts"
FOLDER = SCRIPTS / "disposable"
sys.path[:0] = [str(FOLDER), str(SCRIPTS), str(SCRIPTS / "adoption")]

import check_disposable_plan as guard  # type: ignore[import-not-found]  # noqa: E402
import disposable_checks as checks  # type: ignore[import-not-found]  # noqa: E402
import pinned_tls as pinned  # type: ignore[import-not-found]  # noqa: E402

TENANCY = "ocid1.tenancy.oc1..synthetic"
IMAGE = "ocid1.image.oc1.iad.synthetic"
AD = "synt:US-ASHBURN-AD-2"
PRODUCTION_IP = "9.9.9.9"
SOURCE_IP = "1.2.3.4"
PRODUCTION_IDS = {
    "oci_core_vcn.this": "ocid1.vcn.oc1.iad.production",
    "oci_core_internet_gateway.this": "ocid1.internetgateway.oc1.iad.production",
    "oci_core_default_route_table.this": "ocid1.routetable.oc1.iad.production",
    "oci_core_default_security_list.this[0]": "ocid1.securitylist.oc1.iad.production",
    "oci_core_subnet.public": "ocid1.subnet.oc1.iad.production",
    "oci_core_instance.api": "ocid1.instance.oc1.iad.production",
}


def make_store(root: Path) -> tuple[Path, Path]:
    """A synthetic local store: settings file and production's saved evidence."""
    store, production_tf, home = root / "store", root / "production-tf", root / "home"
    production = store / "terraform" / "production"
    for folder in (store / "inventory", production, production_tf, home / ".oci"):
        folder.mkdir(parents=True)
    (production_tf / "terraform.tfvars").write_text(
        f'region = "us-ashburn-1"\ncompartment_ocid = "{TENANCY}"\navailability_domain = "{AD}"\n'
        f'expected_public_ip = "{PRODUCTION_IP}"\nsource_image_ocid = "{IMAGE}"\n', encoding="utf-8")
    (production / "imports.tf.applied").write_text(
        "".join(f'import {{\n  to = {a}\n  id = "{i}"\n}}\n' for a, i in PRODUCTION_IDS.items()), encoding="utf-8")
    inventory = {
        "instance-vnics": [{"id": "ocid1.vnic.oc1.iad.production", "private-ip": "10.0.1.10", "public-ip": PRODUCTION_IP}],
        "boot-attachment": [{"id": "ocid1.instance.attachment.production", "boot-volume-id": "ocid1.bootvolume.production"}],
        "boot-backups": [{"id": "ocid1.bootvolumebackup.production"}],
        "subnet-private-ips": [{"id": "ocid1.privateip.production", "ip-address": "10.0.1.10"}],
        "instance": {"metadata": {"ssh_authorized_keys": "ssh-ed25519 AAAAproductionkey team"}},
        "security-list": {"ingress-security-rules": [], "egress-security-rules": []},
    }
    for name, data in inventory.items():
        (store / "inventory" / f"{name}.json").write_text(json.dumps({"data": data}), encoding="utf-8")
    key = home / ".oci" / "key.pem"
    (home / ".oci" / "config").write_text(
        "[DEFAULT]\nuser=ocid1.user.oc1..synthetic\nfingerprint=" + ":".join(["aa"] * 16)
        + f"\ntenancy={TENANCY}\nregion=us-ashburn-1\nkey_file={key.as_posix()}\n", encoding="ascii")
    config = store / "adoption.json"
    config.write_text(json.dumps({
        "store_dir": str(store), "ssh_key": str(home / "unused"), "ssh_user": "ubuntu",
        "remote_app_dir": "/home/ubuntu/sandbox", "container_name": "api", "certificate_name": "cert",
        "terraform_dir": str(production_tf), "oci_config_file": str(home / ".oci" / "config")}), encoding="utf-8")
    return config, home


@pytest.fixture
def settings(tmp_path: Path) -> dict[str, Any]:
    config, _ = make_store(tmp_path)
    return checks.adoption_checks.load_settings(str(config))


def expectation(**changes: Any) -> dict[str, Any]:
    return {
        "name": "m2-lab", "compartment": TENANCY, "availability_domain": AD, "image": IMAGE, "shape": checks.SHAPE,
        "boot_volume_gbs": 50, "ssh_source_cidr": f"{SOURCE_IP}/32", "gateway_source_cidr": f"{SOURCE_IP}/32",
        "ssh_public_key": "ssh-ed25519 AAAAdisposable dsa-m2-lab",
        "protected": [*PRODUCTION_IDS.values(), PRODUCTION_IP, "10.0.1.10"], **changes,
    }


def resource_values() -> dict[str, dict[str, Any]]:
    expect = expectation()

    def base(suffix: str) -> dict[str, Any]:
        return {"compartment_id": TENANCY, "display_name": "dsa-m2-lab" + suffix,
                "freeform_tags": {"environment": "m2-lab", "managed_by": "terraform"}}

    def rule(source: str, port: int) -> dict[str, Any]:
        return {"protocol": "6", "source": source, "stateless": False, "tcp_options": [{"min": port, "max": port}],
                "icmp_options": []}

    ssh = expect["ssh_source_cidr"]
    return {
        "module.network.oci_core_vcn.this": base("-vcn") | {"cidr_blocks": ["10.50.0.0/16"]},
        "module.network.oci_core_internet_gateway.this": base("-igw"),
        "module.network.oci_core_route_table.this": base("-routes"),
        "module.network.oci_core_security_list.this": base("-security") | {"ingress_security_rules": [
            rule(ssh, 22), rule(ssh, 80), rule(ssh, 443),
            {"protocol": "1", "source": "0.0.0.0/0", "stateless": False, "tcp_options": [],
             "icmp_options": [{"type": 3, "code": 4}]}]},
        "module.network.oci_core_subnet.this": base("-subnet"),
        "module.compute.oci_core_instance.this": base("") | {
            "shape": checks.SHAPE, "availability_domain": AD, "preserve_boot_volume": False,
            "source_details": [{"source_id": IMAGE, "boot_volume_size_in_gbs": "50"}],
            "create_vnic_details": [{"assign_public_ip": "true"}],
            "metadata": {"ssh_authorized_keys": expect["ssh_public_key"]}},
    }


def plan_of(values: dict[str, dict[str, Any]], action: str = "create") -> dict[str, Any]:
    side = "before" if action == "delete" else "after"
    return {
        "format_version": "1.2", "terraform_version": "1.17.2", "planned_values": {}, "configuration": {},
        "errored": False, "complete": True,
        "resource_changes": [{"address": a, "mode": "managed", "provider_name": "registry.terraform.io/oracle/oci",
                              "change": {"actions": [action], side: v}} for a, v in values.items()],
    }


# --- identity -----------------------------------------------------------------


def test_the_expected_creation_and_teardown_are_accepted():
    assert guard.evaluate(plan_of(resource_values()), expect=expectation()) == []
    assert guard.evaluate(plan_of(resource_values(), "delete"), destroy=True, expect=expectation()) == []


def change_compartment(values: dict[str, Any]) -> None:
    values["module.network.oci_core_vcn.this"]["compartment_id"] = "ocid1.compartment.other"


def change_tag(values: dict[str, Any]) -> None:
    values["module.network.oci_core_subnet.this"]["freeform_tags"]["environment"] = "other"


def change_name(values: dict[str, Any]) -> None:
    values["module.compute.oci_core_instance.this"]["display_name"] = "document-storage-api"


def refer_to_production_subnet(values: dict[str, Any]) -> None:
    values["module.compute.oci_core_instance.this"]["create_vnic_details"][0]["subnet_id"] = PRODUCTION_IDS["oci_core_subnet.public"]


def refer_to_production_vcn(values: dict[str, Any]) -> None:
    values["module.network.oci_core_route_table.this"]["vcn_id"] = PRODUCTION_IDS["oci_core_vcn.this"]


def open_ssh(values: dict[str, Any]) -> None:
    values["module.network.oci_core_security_list.this"]["ingress_security_rules"][0]["source"] = "0.0.0.0/0"


def open_api_port(values: dict[str, Any]) -> None:
    rules = values["module.network.oci_core_security_list.this"]["ingress_security_rules"]
    rules.append(rules[0] | {"tcp_options": [{"min": 8000, "max": 8000}]})


def production_range(values: dict[str, Any]) -> None:
    values["module.network.oci_core_vcn.this"]["cidr_blocks"] = ["10.0.0.0/16"]


def paid_shape(values: dict[str, Any]) -> None:
    values["module.compute.oci_core_instance.this"]["shape"] = "VM.Standard.E4.Flex"


def other_key(values: dict[str, Any]) -> None:
    values["module.compute.oci_core_instance.this"]["metadata"]["ssh_authorized_keys"] += "\nssh-ed25519 AAAAmore"


def bigger_disk(values: dict[str, Any]) -> None:
    values["module.compute.oci_core_instance.this"]["source_details"][0]["boot_volume_size_in_gbs"] = "200"


def keep_disk(values: dict[str, Any]) -> None:
    values["module.compute.oci_core_instance.this"]["preserve_boot_volume"] = True


@pytest.mark.parametrize("break_it", [
    change_compartment, change_tag, change_name, refer_to_production_subnet, refer_to_production_vcn, open_ssh,
    open_api_port, production_range, paid_shape, other_key, bigger_disk, keep_disk,
])
def test_a_creation_that_is_not_what_was_prepared_is_rejected(break_it: Any):
    values = resource_values()
    break_it(values)
    assert guard.evaluate(plan_of(values), expect=expectation())


@pytest.mark.parametrize("break_it", [change_compartment, change_tag, change_name, refer_to_production_vcn])
def test_a_teardown_of_something_else_is_rejected(break_it: Any):
    values = resource_values()
    break_it(values)
    assert guard.evaluate(plan_of(values, "delete"), destroy=True, expect=expectation())


def test_a_teardown_that_names_a_production_resource_is_rejected():
    values = resource_values()
    values["module.compute.oci_core_instance.this"]["id"] = PRODUCTION_IDS["oci_core_instance.api"]
    problems = guard.evaluate(plan_of(values, "delete"), destroy=True, expect=expectation())
    assert "module.compute.oci_core_instance.this: refers to production" in problems


def test_the_command_line_needs_a_complete_expectation(tmp_path: Path):
    plan, expect = tmp_path / "plan.json", tmp_path / "expect.json"
    plan.write_text(json.dumps(plan_of(resource_values())), encoding="utf-8")
    expect.write_text(json.dumps(expectation()), encoding="utf-8")
    assert guard.main(["--expect", str(expect), str(plan)]) == 0
    expect.write_text(json.dumps(expectation(protected=[])), encoding="utf-8")
    assert guard.main(["--expect", str(expect), str(plan)]) == 2


# --- isolation ----------------------------------------------------------------


def test_each_environment_has_its_own_state_and_data_folder(settings: dict[str, Any]):
    one, two = checks.environment_paths(settings, "m2-lab"), checks.environment_paths(settings, "m2-other")
    production = Path(settings["production_store"])
    for paths in (one, two):
        for key in ("state", "data", "variables", "create_plan", "destroy_plan", "key"):
            assert production not in Path(paths[key]).parents and Path(paths["root"]) in Path(paths[key]).parents
    assert one["state"] != two["state"] and one["data"] != two["data"]
    assert one["state"] != settings["state"]


@pytest.mark.parametrize("name", ["production", "m2-prod", "../terraform/production", "a", "UPPER", "x/y", "m2_lab", ""])
def test_unsafe_environment_names_are_refused(settings: dict[str, Any], name: str):
    with pytest.raises(checks.ConfigError):
        checks.environment_paths(settings, name)


def test_a_store_that_overlaps_production_is_refused(settings: dict[str, Any]):
    overlapping = settings | {"production_store": str(Path(settings["store_dir"]) / "disposable")}
    with pytest.raises(checks.ConfigError):
        checks.environment_paths(overlapping, "m2-lab")


@pytest.mark.parametrize("name, content", [
    ("imports.tf", 'import {\n  to = oci_core_vcn.this\n  id = "x"\n}\n'),
    ("extra.tf", 'resource "oci_core_vcn" "extra" {}\n'),
    ("terraform.tfvars", 'region = "other"\n'),
    ("x.auto.tfvars", 'region = "other"\n'),
    ("errored.tfstate", "{}"),
])
def test_additions_to_the_working_directory_are_refused(tmp_path: Path, name: str, content: str):
    directory = tmp_path / "disposable"
    shutil.copytree(checks.CONFIG_DIR, directory, ignore=shutil.ignore_patterns(".terraform", "*.tfvars"))
    checks.check_config_dir(directory)
    (directory / name).write_text(content, encoding="utf-8")
    with pytest.raises(checks.ConfigError):
        checks.check_config_dir(directory)


def test_production_identifiers_come_from_saved_evidence_and_are_all_required(settings: dict[str, Any]):
    protected, keys = checks.protected_identifiers(settings)
    assert set(PRODUCTION_IDS.values()) <= set(protected) and PRODUCTION_IP in protected and "ocid1.bootvolume.production" in protected
    assert keys == ["AAAAproductionkey"]
    assert TENANCY not in protected and IMAGE not in protected
    (Path(settings["inventory"]) / "boot-attachment.json").unlink()
    with pytest.raises(checks.ConfigError):
        checks.protected_identifiers(settings)


@pytest.mark.skipif(not shutil.which("ssh-keygen"), reason="needs ssh-keygen")
def test_preparation_writes_a_new_key_and_restricted_sources(settings: dict[str, Any]):
    checks.prepare(settings, "m2-lab", SOURCE_IP, "owner", 7, "")
    paths = checks.environment_paths(settings, "m2-lab")
    variables = json.loads(Path(paths["variables"]).read_text())
    assert variables["ssh_source_cidr"] == variables["gateway_source_cidr"] == f"{SOURCE_IP}/32"
    assert variables["shape"] == checks.SHAPE and variables["image_ocid"] == IMAGE
    assert variables["ssh_authorized_keys"][0].startswith("ssh-ed25519 ")
    expect = guard.load_expectation(paths["expect"])
    assert PRODUCTION_IDS["oci_core_instance.api"] in expect["protected"]


@pytest.mark.parametrize("source", ["0.0.0.0", "10.0.0.5", "192.168.1.2", "127.0.0.1", "not-an-address", "1.2.3.0/24", PRODUCTION_IP])
def test_an_unusable_ssh_source_is_refused(settings: dict[str, Any], source: str):
    with pytest.raises(checks.ConfigError):
        checks.prepare(settings, "m2-lab", source, "owner", 7, "")


# --- state identity and gates ---------------------------------------------------


def write_state(path: Path, values: dict[str, dict[str, Any]], lineage: str = "one") -> None:
    resources = []
    for address, attributes in values.items():
        module, kind, name = address.rsplit(".", 2)
        resources.append({"module": module, "type": kind, "name": name, "mode": "managed",
                          "provider": 'provider["registry.terraform.io/oracle/oci"]',
                          "instances": [{"schema_version": 0, "attributes": attributes, "sensitive_attributes": []}]})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 4, "terraform_version": "1.17.2", "serial": 1, "lineage": lineage,
                                "outputs": {}, "resources": resources}), encoding="utf-8")


def state_failures(tmp_path: Path, values: dict[str, dict[str, Any]], **manifest: Any) -> list[str]:
    paths = {"state": str(tmp_path / "m2-lab.tfstate"), "manifest": str(tmp_path / "manifest.json")}
    write_state(Path(paths["state"]), values)
    if manifest:
        Path(paths["manifest"]).write_text(json.dumps(manifest), encoding="utf-8")
    report = checks.Report()
    checks.check_state(report, paths, expectation(), complete=True)
    return report.failures


def test_a_state_that_is_not_this_environment_is_refused(tmp_path: Path):
    assert state_failures(tmp_path, resource_values()) == []
    production = {a.replace("[0]", ""): {"id": i} for a, i in PRODUCTION_IDS.items()}
    paths = {"state": str(tmp_path / "p.tfstate"), "manifest": str(tmp_path / "none.json")}
    Path(paths["state"]).write_text(json.dumps({"lineage": "p", "resources": [
        {"type": a.split(".")[0], "name": a.split(".")[1], "mode": "managed", "instances": [{"attributes": v}]}
        for a, v in production.items()]}), encoding="utf-8")
    report = checks.Report()
    checks.check_state(report, paths, expectation())
    assert report.failures
    other = copy.deepcopy(resource_values())
    change_tag(other)
    assert state_failures(tmp_path, other)
    assert state_failures(tmp_path, resource_values(), lineage="another")


def test_a_gate_refuses_a_different_hash_before_looking_further(settings: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    paths = checks.environment_paths(settings, "m2-lab")
    Path(paths["root"]).mkdir(parents=True)
    Path(paths["create_plan"]).write_bytes(b"plan")
    digest = checks.sha256(Path(paths["create_plan"]))
    Path(paths["manifest"]).write_text(json.dumps({"create": {"sha256": digest, "state": paths["state"]}}), encoding="utf-8")
    monkeypatch.setattr(checks, "judge_plan", lambda *_: pytest.fail("the plan must not be opened"))
    assert checks.gate(settings, "m2-lab", "create", "0" * 64) == 1
    Path(paths["create_plan"]).write_bytes(b"another plan")
    assert checks.gate(settings, "m2-lab", "create", digest) == 1
    assert checks.gate(settings, "m2-lab", "destroy", digest) == 1


def test_a_gate_refuses_an_old_plan(settings: dict[str, Any], monkeypatch: pytest.MonkeyPatch):
    paths = checks.environment_paths(settings, "m2-lab")
    Path(paths["root"]).mkdir(parents=True)
    Path(paths["create_plan"]).write_bytes(b"plan")
    digest = checks.sha256(Path(paths["create_plan"]))
    Path(paths["manifest"]).write_text(json.dumps({"create": {"sha256": digest, "state": paths["state"]}}), encoding="utf-8")
    monkeypatch.setattr(checks, "judge_plan", lambda *_: {"timestamp": "2020-01-01T00:00:00Z"})
    assert checks.gate(settings, "m2-lab", "create", digest) == 1


def test_the_backend_must_be_this_environments_state(tmp_path: Path):
    paths = {"data": str(tmp_path / "data"), "state": str(tmp_path / "m2-lab.tfstate")}
    Path(paths["data"]).mkdir()
    for target, expected in ((paths["state"], 0), (str(tmp_path / "production.tfstate"), 1)):
        (Path(paths["data"]) / "terraform.tfstate").write_text(
            json.dumps({"backend": {"type": "local", "config": {"path": target}}}), encoding="utf-8")
        report = checks.Report()
        checks.check_backend(report, paths)
        assert len(report.failures) == expected


# --- capacity, host and evidence ----------------------------------------------


def item(name: str, **extra: Any) -> dict[str, Any]:
    return {"display-name": name, "lifecycle-state": "AVAILABLE", **extra}


def usage(**extra: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    return {"instances": [item("document-storage-api", shape=checks.SHAPE)],
            "boot_volumes": [item("document-storage-api (Boot Volume)", **{"size-in-gbs": 50})],
            "volumes": [], "vcns": [item("document-storage-vcn")], "backups": [item("pre-adoption")], **extra}


LIMITS = {"compute/vm-standard-e2-1-micro-count": {"available": 1}, "vcn/vcn-count": {"available": 1}}


def capacity_failures(current: dict[str, Any], limits: dict[str, Any] = LIMITS, exists: bool = False) -> list[str]:
    report = checks.Report()
    checks.judge_capacity(report, "m2-lab", current, limits, exists=exists)
    return report.failures


def test_capacity_beside_production_is_accepted():
    assert capacity_failures(usage()) == []


@pytest.mark.parametrize("current, limits", [
    (usage(instances=[item("a", shape=checks.SHAPE), item("b", shape=checks.SHAPE)]), LIMITS),
    (usage(volumes=[item("data", **{"size-in-gbs": 120})]), LIMITS),
    (usage(vcns=[item("a"), item("b")]), LIMITS),
    (usage(instances=[item("dsa-m2-lab", shape=checks.SHAPE)]), LIMITS),
    (usage(), {**LIMITS, "compute/vm-standard-e2-1-micro-count": {"available": 0}}),
    (usage(), {**LIMITS, "vcn/vcn-count": {"available": None}}),
    (usage(), {}),
])
def test_missing_or_unknown_capacity_is_refused(current: dict[str, Any], limits: dict[str, Any]):
    assert capacity_failures(current, limits)


def test_only_reading_oci_calls_are_possible():
    oci = checks.Oci.__new__(checks.Oci)
    oci.command, oci.options = ["must-not-run"], []
    for words in (("compute", "instance", "terminate"), ("network", "vcn", "delete"), ("compute", "instance", "launch"),
                  ("network", "security-list", "update")):
        with pytest.raises(checks.ConfigError, match="read-only"):
            oci(*words, "--force")


GOOD_HOST = """cloud_init=done
cloud_init_detail=done
os=ubuntu 24.04
arch=x86_64
docker=29.9.3
compose=5.7.1
docker_run=ok
containers_running=0
docker_service=active
nginx_service=active
cron_service=active
nginx_config=valid
certbot=5.10.0
gateway_script=present
memory_total_mib=956
memory_available_mib=600
swap_mib=2047
root_disk_gib=48
root_free_gib=43
firewall_80=accept
firewall_443=accept
firewall_8000_rules=0
listening=22 111
dir_sandbox=ubuntu:750
dir_secrets=root:711
dir_release_state=ubuntu:700
dir_m2=ubuntu:700
env_file=absent
password_authentication=no
permit_root_login=without-password
end=reached
"""


def host_failures(text: str) -> list[str]:
    report = checks.Report()
    checks.judge_host(report, checks.parse_host_report(text))
    return report.failures


def test_a_ready_host_is_accepted_and_every_expected_value_is_reported():
    assert host_failures(GOOD_HOST) == []
    script = (FOLDER / "host-verify.sh").read_text(encoding="utf-8")
    emitted = set(re.findall(r'(?:say|directory) "?([A-Za-z0-9_]+)', script))
    emitted |= {f"{service}_service" for service in ("docker", "nginx", "cron")} | {"firewall_80", "firewall_443"}
    assert set(checks.parse_host_report(GOOD_HOST)) <= emitted


@pytest.mark.parametrize("old, new", [
    ("cloud_init=done", "cloud_init=error"), ("compose=5.7.1", "compose=2.40.3"), ("docker_run=ok", "docker_run=failed"),
    ("swap_mib=2047", "swap_mib=0"), ("root_free_gib=43", "root_free_gib=3"), ("listening=22 111", "listening=22 8000"),
    ("password_authentication=no", "password_authentication=yes"), ("env_file=absent", "env_file=present"),
    ("firewall_443=accept", "firewall_443=missing"), ("containers_running=0", "containers_running=1"),
])
def test_a_host_that_is_not_ready_is_rejected(old: str, new: str):
    assert host_failures(GOOD_HOST.replace(old, new))
    assert host_failures("")


# --- the deployed state ---------------------------------------------------------

# The release the deployed host must run: the recorded rehearsal, read from the same evidence file the command defaults to.
RELEASE_EVIDENCE = SCRIPTS.parents[2] / "docs" / "evidence" / "phase1-disposable-deployment.json"
RELEASE = checks.load_release_expectation(RELEASE_EVIDENCE)
APP_ENV = ("AUTH_MODE=session CALENDAR_IMPL=fake ENV=production LOCAL_AUTH_DATABASE=0 LOCAL_DROPBOX_OAUTH=0 "
           f"LOCAL_SLACK_SIGN_IN=0 LOCAL_USER_CALENDAR_OAUTH=0 LOCAL_USER_DROPBOX_OAUTH=0 LOCAL_USER_TRELLO_OAUTH=0 "
           f"RELEASE={RELEASE['commit']} TRACKER_IMPL=fake ")


def deployed_values(**changes: str) -> dict[str, str]:
    """What host-verify.sh prints on the deployed host: the bootstrap keys with the deployed values, and the rest."""
    host = checks.parse_host_report(GOOD_HOST)
    host |= {"docker_run": "skipped", "containers_running": "3", "env_file": "present", "listening": "22 80 111 443",
             "state": "deployed", "docker_driver": "overlay2", "backend_network_internal": "true",
             "containers_running_names": "document-storage-agent document-storage-api document-storage-db ",
             "ctr_api_revision": RELEASE["commit"], "ctr_api_env": APP_ENV,
             "ctr_agent_env": f"AUTH_MODE=session ENV=production EXECUTION_API_URL=http://execution-api:8000 AGENT_MODEL_PROVIDER=fake "
                              f"RELEASE={RELEASE['commit']} ",
             "release_record": "readable", "release_deployment": "rehearsal-1", "release_status": "succeeded",
             "release_kind": "registry_release", "release_rehearsal": "True", "release_commit": RELEASE["commit"],
             "release_image_id": RELEASE["image_id"], "release_manifest_digest": RELEASE["manifest_digest"],
             "release_compat": "sha256:" + "6f" * 32, "release_api_image": RELEASE["image_id"],
             "release_agent_image": RELEASE["image_id"], "release_current_is_known_good": "yes",
             "release_last_outcome": "succeeded", "release_last_recovery": "none", "release_checkout_commit": RELEASE["commit"],
             "file_env": "ubuntu:600", "file_agent_env": "ubuntu:600", "file_db_env": "ubuntu:600",
             "file_gateway_password": "ubuntu:600", "file_htpasswd": "root:www-data:640", "htpasswd_users": "1",
             "file_tls_key": "root:600", "gateway_login_files": "1", "gateway_body_limit": "151m ", "gateway_agent_route": "1",
             "gateway_proxy_targets": "127.0.0.1:8000 127.0.0.1:8001 ", "gateway_cert_valid_24h": "yes",
             "gateway_cert_b64": "QUJD", "ready_api": '{"status":"ok","schema":"current"}',
             "ready_agent": '{"status":"ok","model_provider":"fake"}', "loopback_listening": "53 8000 8001 ",
             "firewall_private_rules": "0"}
    for key, spec in checks.DEPLOYED_CONTAINERS.items():
        host |= {f"ctr_{key}_state": "running", f"ctr_{key}_health": "healthy", f"ctr_{key}_restarts": "0",
                 f"ctr_{key}_oom": "false", f"ctr_{key}_image": RELEASE["image_id"] if key != "db" else "sha256:" + "fa" * 32,
                 f"ctr_{key}_user": spec["user"], f"ctr_{key}_memory": str(spec["memory"]), f"ctr_{key}_pids": str(spec["pids"]),
                 f"ctr_{key}_restart_policy": "unless-stopped", f"ctr_{key}_published": " ".join(spec["published"]),
                 f"ctr_{key}_networks": "docstore-backend document-storage-production_default",
                 f"ctr_{key}_mounts": " ".join(spec["mounts"] if spec["mounts"] is not None else ["/var/lib/postgresql/data"])}
    return host | changes


def as_report(values: dict[str, str]) -> str:
    return "".join(f"{key}={value}\n" for key, value in values.items()) + "end=reached\n"


GOOD_DEPLOYED = as_report(deployed_values())


def deployed_failures(values: dict[str, str]) -> list[str]:
    report = checks.Report()
    checks.judge_deployed(report, values, RELEASE)
    return report.failures


def test_a_host_with_the_release_deployed_is_accepted():
    assert deployed_failures(deployed_values()) == []


def test_every_value_the_deployed_judge_reads_is_printed_by_the_script():
    script = (FOLDER / "host-verify.sh").read_text(encoding="utf-8")
    emitted = set(re.findall(r'(?:say|directory) \(?"?([A-Za-z0-9_${}]+)', script)) | set(re.findall(r'put\("([a-z_]+)"', script))
    emitted |= {f"{service}_service" for service in ("docker", "nginx", "cron")} | {"firewall_80", "firewall_443"}
    emitted |= {name.replace("${key}", key) for name in emitted if "${key}" in name for key in ("api", "agent", "db")}
    assert set(deployed_values()) - {"gateway_cert_b64"} <= emitted | {"gateway_cert_b64"}
    assert "gateway_cert_b64" in script
    # The checks only read: nothing in the deployed section starts, stops, writes or removes anything.
    deployed = script[script.index('if [ "$state" = deployed ]; then\n  # Reads only.'):]
    assert not re.search(r"\b(docker (run|rm|stop|start|restart|exec|compose|pull|kill)|systemctl|rm |mv |tee |chmod|chown|kill )", deployed)
    assert deployed.count("sudo docker inspect") + deployed.count("inspect ") > 0


DEPLOYED_DEFECTS = [
    # the containers
    ("containers_running_names", "document-storage-agent document-storage-api ", "exactly the three"),
    ("containers_running_names", "document-storage-agent document-storage-api document-storage-db rehearsal-registry ", "exactly the three"),
    ("docker_driver", "overlayfs", "classic image store"),
    ("ctr_api_state", "restarting", "running and healthy"), ("ctr_agent_health", "unhealthy", "running and healthy"),
    ("ctr_db_health", "starting", "running and healthy"), ("ctr_api_restarts", "1", "restarted"),
    ("ctr_agent_oom", "true", "killed for memory"), ("ctr_api_user", "0:0", "runs as user"),
    ("ctr_api_memory", str(1024 * 1024 * 1024), "memory limit"), ("ctr_agent_pids", "0", "memory limit"),
    ("ctr_db_restart_policy", "no", "restarts unless stopped"),
    ("ctr_api_published", "0.0.0.0:8000->8000/tcp", "publishes only"), ("ctr_db_published", "0.0.0.0:5432->5432/tcp", "publishes only"),
    ("ctr_agent_published", "", "publishes only"),
    ("ctr_api_mounts", "/app/secrets /app/tests", "no Docker socket"), ("ctr_agent_mounts", "/var/run/docker.sock", "no Docker socket"),
    ("ctr_api_networks", "bridge", "internal backend network"), ("backend_network_internal", "false", "backend network is internal"),
    # the release
    ("release_record", "unreadable", "release record is readable"),
    ("release_status", "failed", "successful rehearsal"), ("release_last_outcome", "rolled_back", "last deployment attempt"),
    ("release_rehearsal", "False", "successful rehearsal"), ("release_current_is_known_good", "no", "current record names"),
    ("release_commit", "0" * 40, "known-good commit"), ("release_checkout_commit", "0" * 40, "checkout"),
    ("release_image_id", "sha256:" + "00" * 32, "known-good image"), ("release_manifest_digest", "sha256:" + "00" * 32, "registry digest"),
    ("ctr_agent_image", "sha256:" + "00" * 32, "run that image"), ("release_api_image", "sha256:" + "00" * 32, "run that image"),
    ("ctr_api_revision", "0" * 40, "revision label"),
    # runtime configuration: the development switches that must never be on
    ("ctr_api_env", APP_ENV.replace("ENV=production", "ENV=test"), "ENV=production"),
    ("ctr_api_env", APP_ENV.replace("AUTH_MODE=session", "AUTH_MODE=dev"), "ENV=production"),
    ("ctr_api_env", APP_ENV.replace("LOCAL_SLACK_SIGN_IN=0", "LOCAL_SLACK_SIGN_IN=1"), "local-only sign-in"),
    ("ctr_api_env", APP_ENV.replace("CALENDAR_IMPL=fake", "CALENDAR_IMPL=real"), "controlled implementations"),
    ("ctr_api_env", APP_ENV.replace(RELEASE["commit"], "0" * 40), "ENV=production"),
    ("ctr_agent_env", "AUTH_MODE=dev ENV=production EXECUTION_API_URL=http://execution-api:8000 AGENT_MODEL_PROVIDER=fake ", "the agent runs"),
    ("ctr_agent_env", f"AUTH_MODE=session ENV=production EXECUTION_API_URL=http://execution-api:8000 AGENT_MODEL_PROVIDER=anthropic RELEASE={RELEASE['commit']} ",
     "controlled implementations"),
    # secrets and the gateway login: modes only
    ("file_env", "ubuntu:644", "runtime environment file"), ("file_agent_env", "root:600", "agent environment file"),
    ("file_db_env", "missing", "database environment file"), ("file_gateway_password", "ubuntu:640", "gateway password file"),
    ("file_htpasswd", "root:root:644", "gateway login file"), ("htpasswd_users", "0", "gateway login file"),
    ("file_tls_key", "root:644", "TLS private key"),
    ("gateway_login_files", "0", "loads a login file"), ("gateway_body_limit", "500m ", "upload limit"),
    ("gateway_agent_route", "0", "agent route"), ("gateway_proxy_targets", "10.50.1.5:8000 127.0.0.1:8001 ", "agent route"),
    ("gateway_cert_valid_24h", "no", "certificate is valid"),
    # listeners and the firewall: the services must stay private, nothing unexpected may listen
    ("listening", "22 80 111", "listen on every address"), ("listening", "22 80 443 8000", "listen on every address"),
    ("listening", "22 80 443 5432", "listen on every address"), ("listening", "80 443", "listen on every address"),
    ("loopback_listening", "53 8000 ", "listen on loopback only"), ("loopback_listening", "53 5000 8000 8001 ", "listen on loopback only"),
    ("firewall_private_rules", "1", "no rule for 8000"), ("firewall_8000_rules", "1", "firewall_8000_rules"),
    # readiness and the shared platform checks
    ("ready_api", '{"status":"ok","schema":"behind"}', "API is ready"), ("ready_api", "", "API is ready"),
    ("ready_agent", '{"status":"ok","model_provider":"anthropic"}', "agent is ready"),
    ("password_authentication", "yes", "password_authentication"), ("swap_mib", "0", "swap_mib"),
]


@pytest.mark.parametrize("key, value, expected", DEPLOYED_DEFECTS, ids=[f"{k}-{n}" for n, (k, _, _) in enumerate(DEPLOYED_DEFECTS)])
def test_a_deployed_host_that_drifts_from_the_intended_deployment_is_rejected(key: str, value: str, expected: str):
    failures = deployed_failures(deployed_values(**{key: value}))
    assert any(expected in failure for failure in failures), (expected, failures)


ROLLED_BACK = {"release_last_outcome": "deployment_failed", "release_last_recovery": "rollback_succeeded:passed"}


def test_a_host_that_rolled_back_a_failed_release_and_verified_it_is_accepted():
    assert deployed_failures(deployed_values(**ROLLED_BACK)) == []


@pytest.mark.parametrize("changes", [
    {"release_last_outcome": "deployment_failed", "release_last_recovery": "rollback_failed:failed"},
    {"release_last_outcome": "deployment_failed", "release_last_recovery": "rollback_succeeded:pending"},
    {"release_last_outcome": "deployment_failed", "release_last_recovery": "rollback_host_verified_pending_external_checks:pending"},
    {"release_last_outcome": "deployment_failed", "release_last_recovery": "none"},
    {"release_last_outcome": "manual_recovery_required", "release_last_recovery": "rollback_succeeded:passed"},
    {"release_last_outcome": "failed", "release_last_recovery": "none"},
    {"release_last_outcome": "succeeded", "release_last_recovery": "none", "release_current_is_known_good": "no"},
])
def test_a_host_whose_last_attempt_is_not_in_a_known_state_is_rejected(changes: dict[str, str]):
    assert deployed_failures(deployed_values(**changes))


def release_snippet() -> str:
    script = (FOLDER / "host-verify.sh").read_text(encoding="utf-8")
    start = script.index("python3 -c '") + len("python3 -c '")
    return script[start:script.index("' \"$HOME/sandbox/.release-state\"", start)]


def run_release_snippet(tmp_path: Path, known: dict[str, Any], current: dict[str, Any], last: dict[str, Any]) -> dict[str, str]:
    for name, data in (("known-good", known), ("current", current), ("last-outcome", last)):
        (tmp_path / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    done = subprocess.run([sys.executable, "-c", release_snippet(), str(tmp_path)], capture_output=True, text=True, check=True)
    return dict(line.split("=", 1) for line in done.stdout.splitlines())


def test_the_host_script_reads_a_promotion_a_rollback_and_a_mismatch_correctly(tmp_path: Path):
    known = {"deployment_id": "d1", "status": "succeeded", "git_commit_sha": "c" * 40, "image_id": "sha256:" + "1" * 64,
             "image_digest": "sha256:" + "2" * 64, "image_reference": "r@sha256:" + "2" * 64, "compatibility": {"compatibility_id": "x"},
             "running": {"container_id": "old", "image_id": "sha256:" + "1" * 64}}
    # promotion: the two records are the same
    seen = run_release_snippet(tmp_path, known, dict(known), {"result": "succeeded"})
    assert seen["release_current_is_known_good"] == "yes" and seen["release_last_recovery"] == "none"
    # after a rollback: same release, restored status, new container id, last outcome records the rollback
    restored = known | {"status": "restored_known_good", "restored_by_deployment_id": "d2", "running": {"container_id": "new"}}
    last = {"result": "deployment_failed", "rollback_result": "rollback_succeeded", "external_recovery_verification": "passed"}
    seen = run_release_snippet(tmp_path, known, restored, last)
    assert seen["release_current_is_known_good"] == "yes" and seen["release_last_recovery"] == "rollback_succeeded:passed"
    # a current record that names another image, or an unexpected status, is not the known-good release
    assert run_release_snippet(tmp_path, known, known | {"image_id": "sha256:" + "9" * 64}, last)["release_current_is_known_good"] == "no"
    assert run_release_snippet(tmp_path, known, known | {"status": "failed"}, last)["release_current_is_known_good"] == "no"


def test_dropping_a_value_the_host_must_report_is_a_failure_not_a_pass():
    for key in set(deployed_values()) - {"end", "gateway_cert_b64", "release_compat", "docker_run", "containers_running",
                                        "env_file", "cloud_init_detail", "memory_available_mib", "permit_root_login"}:
        values = deployed_values()
        del values[key]
        assert deployed_failures(values), key
    # In particular an empty list is only an empty list when the host printed it.
    values = deployed_values()
    del values["ctr_agent_mounts"]
    assert any("reported every value" in failure for failure in deployed_failures(values))
    assert deployed_failures({})


def test_an_empty_host_does_not_pass_as_deployed_and_a_deployed_host_does_not_pass_as_empty():
    assert len(deployed_failures(checks.parse_host_report(GOOD_HOST))) > 20
    deployed = checks.parse_host_report(GOOD_DEPLOYED)
    # the original five failures of the empty-host check, on the deployed host, are why the state is named
    wrong = checks.Report()
    checks.judge_host(wrong, deployed)
    assert any("containers_running = 0 (got 3)" in f for f in wrong.failures)
    assert any("env_file = absent (got present)" in f for f in wrong.failures)
    assert any("SSH listens; nothing listens on 80, 443 or 8000" in f for f in wrong.failures)
    assert any("docker_run = ok (got skipped)" in f for f in wrong.failures)


def test_the_bootstrap_checks_are_unchanged():
    assert host_failures(GOOD_HOST) == []
    exact = {"cloud_init=done", "docker_run=ok", "containers_running=0", "env_file=absent"}
    assert exact <= set(GOOD_HOST.splitlines())
    for old, new in (("containers_running=0", "containers_running=1"), ("env_file=absent", "env_file=present"),
                     ("listening=22 111", "listening=22 80 111"), ("docker_run=ok", "docker_run=skipped")):
        assert host_failures(GOOD_HOST.replace(old, new)), old


def test_the_deployed_expectations_are_the_compose_files():
    import yaml  # type: ignore[import-untyped]

    root = SCRIPTS.parents[2]
    production = yaml.safe_load((root / "compose.production.yaml").read_text(encoding="utf-8"))["services"]
    database = yaml.safe_load((root / "compose.yaml").read_text(encoding="utf-8"))["services"]["db"]
    units = {"m": 1024 * 1024}
    memory = lambda text: int(text[:-1]) * units[text[-1]]  # noqa: E731
    for key, service in (("api", production["api"]), ("agent", production["agent"]), ("db", database)):
        spec = checks.DEPLOYED_CONTAINERS[key]
        assert memory(str(service["mem_limit"])) == spec["memory"], key
        assert int(service["pids_limit"]) == spec["pids"], key
        assert service.get("user", "") == spec["user"], key
        assert service["restart"] == "unless-stopped", key
        published = [f"{m.group(1)}:{m.group(2)}->{m.group(3)}/tcp" for entry in service.get("ports", [])
                     if (m := re.fullmatch(r"(127\.0\.0\.1):\$\{[A-Z_]+:-(\d+)\}:(\d+)", str(entry)))]
        assert published == spec["published"], key
        assert not [e for e in service.get("ports", []) if not str(e).startswith("127.0.0.1:")], key
    assert production["api"]["container_name"].endswith("document-storage-api}") or "document-storage-api" in production["api"]["container_name"]
    assert [spec["name"] for spec in checks.DEPLOYED_CONTAINERS.values()] == [
        "document-storage-api", "document-storage-agent", "document-storage-db"]
    assert production["api"]["volumes"][0]["target"] == "/app/secrets" and "volumes" not in production["agent"]
    # The ports that must never be reachable are the services', the database's and the registry's.
    assert {8000, 8001, 5432, 5000} <= set(checks.PRIVATE_PORTS) and 22 not in checks.PRIVATE_PORTS


def test_the_expected_release_is_read_from_the_recorded_evidence(tmp_path: Path):
    expect = checks.load_release_expectation(RELEASE_EVIDENCE)
    assert expect == RELEASE and expect["commit"] == "cb35988e4aac6bb6d59120b11bbe496a2496e424"
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", expect["image_id"]) and re.fullmatch(r"sha256:[0-9a-f]{64}", expect["manifest_digest"])
    for bad in ({}, {"release": {"git_commit_sha": "main"}}, {"release": {"git_commit_sha": "0" * 40, "image_id_config_digest": "x"}}):
        path = tmp_path / "bad.json"
        path.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(checks.ConfigError):
            checks.load_release_expectation(path)


def test_the_deployed_state_needs_its_release_and_an_unknown_state_is_refused(settings: dict[str, Any]):
    with pytest.raises(checks.ConfigError, match="release evidence"):
        checks.verify_host(settings, "m2-lab", 0, "deployed", None)
    with pytest.raises(checks.ConfigError, match="unknown state"):
        checks.verify_host(settings, "m2-lab", 0, "running", None)


# The outside of the deployed host: what a caller on the internet sees.
def judge_outside(monkeypatch: pytest.MonkeyPatch, *, open_ports: set[int] | frozenset[int] = frozenset({22, 80, 443}), statuses: dict[str, int] | None = None,
                  oversize: str = "HTTP/1.1 413 Request Entity Too Large", redirect: tuple[int, str] = (301, "https://x/health"),
                  context: Any = object(), body: str = '{"status":"ok"}') -> list[str]:
    statuses = {"/health": 200, "/health/provider": 401, "/agent/health": 401} | (statuses or {})
    monkeypatch.setattr(checks, "reachable", lambda address, port, timeout=6: port in open_ports)
    monkeypatch.setattr(pinned, "pinned_tls", lambda pem: context)
    monkeypatch.setattr(pinned, "get", lambda address, ctx, path, port=443: (statuses[path], f"TLSv1.3, {body}"))
    monkeypatch.setattr(pinned, "announced_oversize", lambda address, ctx, port=443: oversize)
    monkeypatch.setattr(pinned, "redirects_to_https", lambda address, port=80: (redirect[0] == 301 and redirect[1].startswith("https://"), str(redirect[0])))
    report = checks.Report()
    checks.judge_gateway_from_outside(report, "203.0.113.5", "QUJD")
    return report.failures


def test_a_correctly_deployed_host_looks_right_from_outside(monkeypatch: pytest.MonkeyPatch):
    assert judge_outside(monkeypatch) == []


@pytest.mark.parametrize("changes, expected", [
    ({"open_ports": {22, 443}}, "port 80 answers"), ({"open_ports": {22, 80}}, "port 443 answers"), ({"open_ports": {80, 443}}, "port 22 answers"),
    ({"open_ports": {22, 80, 443, 8000}}, "nothing answers on 8000"), ({"open_ports": {22, 80, 443, 8001}}, "nothing answers on 8001"),
    ({"open_ports": {22, 80, 443, 5432}}, "nothing answers on 5432"), ({"open_ports": {22, 80, 443, 5000}}, "nothing answers on 5000"),
    ({"open_ports": {22, 80, 443, 111}}, "nothing answers on 111"),
    ({"context": None}, "published a certificate"),
    ({"statuses": {"/health": 502}}, "GET /health"), ({"body": '{"status":"degraded"}'}, "GET /health"),
    ({"statuses": {"/health/provider": 200}}, "/health/provider without a login"),
    ({"statuses": {"/agent/health": 200}}, "/agent/health without a login"),
    ({"statuses": {"/agent/health": 403}}, "/agent/health without a login"),
    ({"redirect": (200, "")}, "http redirects"), ({"redirect": (301, "http://x/")}, "http redirects"),
    ({"oversize": "HTTP/1.1 201 Created"}, "413"), ({"oversize": "SSLError"}, "413"),
])
def test_a_host_that_looks_wrong_from_outside_is_rejected(monkeypatch: pytest.MonkeyPatch, changes: dict[str, Any], expected: str):
    failures = judge_outside(monkeypatch, **changes)
    assert any(expected in failure for failure in failures), (expected, failures)


# Real TLS, on loopback: the gateway is checked against its own certificate, fully.
def make_certificate(tmp_path: Path, name: str, san: str) -> tuple[Path, Path]:
    git = shutil.which("git") or ""
    openssl = next((str(p / "mingw64" / "bin" / "openssl.exe") for p in Path(git).parents
                    if (p / "mingw64" / "bin" / "openssl.exe").is_file()), shutil.which("openssl"))
    if not openssl:
        pytest.skip("needs openssl")
    key, certificate = tmp_path / f"{name}.key", tmp_path / f"{name}.pem"
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", f"/CN={name}",
                    "-addext", f"subjectAltName={san}", "-keyout", str(key), "-out", str(certificate)],
                   check=True, capture_output=True, env=os.environ | {"MSYS_NO_PATHCONV": "1"})
    return key, certificate


def serve(key: Path, certificate: Path) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: object) -> None:
            return None

        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

        def do_POST(self) -> None:
            self.send_response(413)
            self.send_header("Content-Length", "0")
            self.end_headers()

    class Server(ThreadingHTTPServer):
        def handle_error(self, *_: object) -> None:  # the client hangs up mid-handshake
            return None

    server = Server(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def pem_b64(certificate: Path) -> str:
    return base64.b64encode(certificate.read_bytes()).decode("ascii")


def test_the_pinned_verifier_cannot_switch_off_or_widen_certificate_checks():
    source = (FOLDER / "pinned_tls.py").read_text(encoding="utf-8")
    for forbidden in ("CERT_NONE", "_create_unverified_context", "check_hostname = False", "verify_mode =", "load_default_certs",
                      "set_default_verify_paths", "load_verify_locations", "PROTOCOL_TLS_CLIENT", "verify_flags"):
        assert forbidden not in source, forbidden
    # Only the certificate the host published is trusted, never the operating system's store.
    assert "create_default_context(cadata=pem)" in source and "minimum_version = ssl.TLSVersion.TLSv1_2" in source
    # And the script that judges the host still does not import a TLS or HTTP client of its own.
    assert not re.search(r"(?m)^\s*(import|from) (urllib|ssl|http)", (FOLDER / "disposable_checks.py").read_text(encoding="utf-8"))


def test_the_gateway_is_verified_against_the_certificate_the_host_published(tmp_path: Path):
    key, certificate = make_certificate(tmp_path, "gateway", "IP:127.0.0.1")
    server = serve(key, certificate)
    try:
        port = server.server_address[1]
        context = pinned.pinned_tls(pem_b64(certificate))
        assert context is not None and context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
        status, detail = pinned.get("127.0.0.1", context, "/health", port)
        assert status == 200 and '"status":"ok"' in detail and detail.startswith("TLSv1.")
        assert " 413 " in pinned.announced_oversize("127.0.0.1", context, port)
    finally:
        server.shutdown()
        server.server_close()


def test_a_gateway_with_another_certificate_or_another_address_is_refused(tmp_path: Path):
    key, certificate = make_certificate(tmp_path, "gateway", "IP:127.0.0.1")
    other_key, other = make_certificate(tmp_path, "other", "IP:127.0.0.1")
    foreign_key, foreign = make_certificate(tmp_path, "foreign", "IP:127.0.0.2")
    trusted = pinned.pinned_tls(pem_b64(certificate))
    assert trusted is not None
    for served_key, served in ((other_key, other), (foreign_key, foreign)):
        server = serve(served_key, served)
        try:
            status, detail = pinned.get("127.0.0.1", trusted, "/health", server.server_address[1])
            assert status is None and "certificate not verified" in detail, detail
            assert pinned.announced_oversize("127.0.0.1", trusted, server.server_address[1]) in ("SSLCertVerificationError", "SSLError")
        finally:
            server.shutdown()
            server.server_close()
    # Pinned to a certificate for another address: the served one is for 127.0.0.1 and must not be accepted.
    server = serve(key, certificate)
    try:
        wrong_address = pinned.pinned_tls(pem_b64(foreign))
        assert wrong_address is not None
        assert pinned.get("127.0.0.1", wrong_address, "/health", server.server_address[1])[0] is None
    finally:
        server.shutdown()
        server.server_close()
    # Python would take an empty certificate to mean "use the operating system's store"; here it must mean nothing.
    fake_pem = base64.b64encode(b"-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n").decode()
    for garbage in ("", "not base64!", "QUJD", fake_pem):
        assert pinned.pinned_tls(garbage) is None, garbage
    assert pinned.pinned_tls(pem_b64(certificate)) is not None


def evidence_inputs(settings: dict[str, Any], observed: dict[str, str]) -> dict[str, str]:
    paths = checks.environment_paths(settings, "m2-lab")
    Path(paths["root"]).mkdir(parents=True, exist_ok=True)
    Path(paths["variables"]).write_text(json.dumps({
        "region": "us-ashburn-1", "shape": checks.SHAPE, "boot_volume_gbs": 50, "swap_size_gbs": 2,
        "vcn_cidr": "10.50.0.0/16", "subnet_cidr": "10.50.1.0/24", "expires_on": "2026-12-08", "purpose": "test",
        "ssh_source_cidr": f"{SOURCE_IP}/32", "compartment_ocid": TENANCY}), encoding="utf-8")
    Path(paths["manifest"]).write_text(json.dumps({"lineage": "x", "create": {"sha256": "ab", "made": "now", "state": "s"}}))
    Path(paths["checks"]).write_text(json.dumps({"host": {"observed": observed}}))
    return paths


def test_the_summary_holds_no_address_identifier_or_key(settings: dict[str, Any]):
    paths = evidence_inputs(settings, {"docker": "29.9.3"})
    checks.evidence(settings, "m2-lab")
    text = Path(paths["evidence"]).read_text()
    for secret in (SOURCE_IP, TENANCY, "ssh-ed25519", "lineage", "tfstate"):
        assert secret not in text
    for leaked in (SOURCE_IP, "ocid1.instance.x", "ssh-ed25519 AAAA"):
        evidence_inputs(settings, {"oops": leaked})
        with pytest.raises(checks.ConfigError):
            checks.evidence(settings, "m2-lab")


# --- encoding of the CLI's answers ----------------------------------------------

# A stand-in CLI: prints like the real one, with non-ASCII text kept.
CHILD = """import json, sys
print(json.dumps({"data": [{"processor-description": "AMD EPYC\\u2122", "id": "ocid1.instance.secret"}]}, ensure_ascii=False))
"""
# One that writes cp1252 whatever it is told.
STUBBORN = """import sys
sys.stdout.buffer.write(b'{"data": [{"processor-description": "AMD EPYC\\x99", "id": "ocid1.instance.secret"}]}')
"""


def real_oci(settings: dict[str, Any], tmp_path: Path, source: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    """checks.Oci as constructed in a run, pointed at a stand-in script."""
    script = tmp_path / "oci.py"
    script.write_text(source, encoding="utf-8")
    monkeypatch.setattr(checks.shutil, "which", lambda name: sys.executable)
    oci = checks.Oci(settings | {"oci_profile": "DEFAULT"})
    oci.command = [sys.executable, str(script)]
    return oci


def test_non_ascii_answers_are_read_even_when_the_console_says_cp1252(
        settings: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")  # what a Windows pipe gives by default
    monkeypatch.setenv("PYTHONUTF8", "0")
    oci = real_oci(settings, tmp_path, CHILD, monkeypatch)
    answer = oci("compute", "instance", "list", "--compartment-id", "ocid1.tenancy.secret", "--all")
    assert answer[0]["processor-description"] == "AMD EPYC\u2122"


@pytest.mark.parametrize("source, expected", [
    (STUBBORN, "is not valid UTF-8 (byte 0x99 at position"),
    ("print('Warning: not JSON ocid1.instance.secret')", "is not the expected JSON"),
])
def test_an_unreadable_answer_names_the_command_and_quotes_nothing(
        settings: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str, expected: str):
    monkeypatch.setenv("OCI_CLI_PASSPHRASE", "never-shown")
    oci = real_oci(settings, tmp_path, source, monkeypatch)
    with pytest.raises(checks.OutputError) as raised:
        oci("compute", "instance", "list", "--compartment-id", "ocid1.tenancy.secret", "--all")
    message = str(raised.value)
    assert "oci compute instance list" in message and expected in message
    for hidden in ("secret", "never-shown", "EPYC", "ocid1"):
        assert hidden not in message


def test_an_unreadable_answer_is_not_taken_for_a_missing_limit_or_cost(tmp_path: Path):
    def oci(*args: str) -> Any:
        if args[:3] == ("limits", "definition", "list"):
            return [{"name": "vm-standard-e2-1-micro-count", "scope-type": "AD"}]
        raise checks.OutputError("encoding fault")

    with pytest.raises(checks.OutputError):
        checks.limits_of(oci, {"compartment_ocid": TENANCY, "availability_domain": AD}, str(tmp_path / "names.json"))  # type: ignore[arg-type]


def test_a_check_that_cannot_run_leaves_no_earlier_pass(
        settings: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    paths = checks.environment_paths(settings, "m2-lab")
    Path(paths["root"]).mkdir(parents=True)
    Path(paths["capacity"]).write_text('{"passed": true}', encoding="utf-8")

    def unreadable(*_: Any) -> int:
        raise checks.OutputError("encoding fault: the output of oci compute instance list is not valid UTF-8")

    monkeypatch.setattr(checks, "check_capacity", unreadable)
    config = str(Path(settings["store_dir"]) / "adoption.json")
    # 2: could not run. 1 is kept for "checked, and there is no room".
    assert checks.main(["--config", config, "--name", "m2-lab", "capacity"]) == 2
    recorded = json.loads(Path(paths["capacity"]).read_text())
    assert recorded["passed"] is False and "encoding fault" in recorded["could_not_run"]
    assert "oci compute instance list" in capsys.readouterr().err


def test_an_unexpected_encoding_error_says_where(
        settings: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    def broken(*_: Any) -> int:
        monkeypatch.setattr(checks, "last_call", "oci network vcn list")
        b"\x99".decode("utf-8")
        return 0

    monkeypatch.setattr(checks, "check_capacity", broken)
    config = str(Path(settings["store_dir"]) / "adoption.json")
    assert checks.main(["--config", config, "--name", "m2-lab", "capacity"]) == 2
    assert "encoding fault during capacity, last OCI call: oci network vcn list" in capsys.readouterr().err


@pytest.mark.skipif(not shutil.which("ssh-keygen"), reason="needs ssh-keygen")
def test_an_existing_key_is_reused_and_a_broken_pair_is_never_overwritten(tmp_path: Path):
    key = tmp_path / "ssh" / "id_ed25519"
    public = checks.disposable_key(key, "m2-lab")
    private = key.read_bytes()
    assert checks.disposable_key(key, "m2-lab") == public and key.read_bytes() == private

    other = checks.disposable_key(tmp_path / "other" / "id_ed25519", "m2-lab")
    Path(f"{key}.pub").write_text(other + "\n", encoding="utf-8")
    with pytest.raises(checks.ConfigError, match="do not match"):
        checks.disposable_key(key, "m2-lab")
    Path(f"{key}.pub").unlink()
    with pytest.raises(checks.ConfigError, match="incomplete"):
        checks.disposable_key(key, "m2-lab")
    assert key.read_bytes() == private


# --- the production health request ----------------------------------------------


def fake_curl(monkeypatch: pytest.MonkeyPatch, exit_code: int, output: bytes) -> list[list[str]]:
    seen: list[list[str]] = []

    def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        seen.append(command)
        return subprocess.CompletedProcess(command, exit_code, output, b"")

    monkeypatch.setattr(checks, "curl_program", lambda: "curl")
    monkeypatch.setattr(checks.subprocess, "run", run)
    return seen


@pytest.mark.parametrize("exit_code, output, healthy, detail", [
    (0, b'{"status":"ok"}\n200', True, "HTTP 200, status ok"),
    (0, b'{"status":"degraded"}\n200', False, "HTTP 200 without status ok"),
    (0, b"<html>\n200", False, "HTTP 200 without status ok"),
    (0, b"Bad Gateway\n502", False, "HTTP 502"),
    (60, b"", False, "curl exit 60: certificate not trusted"),
    (35, b"", False, "curl exit 35: TLS handshake failed"),
    (28, b"", False, "curl exit 28: timed out"),
])
def test_production_health_is_judged_from_status_and_body(
        monkeypatch: pytest.MonkeyPatch, exit_code: int, output: bytes, healthy: bool, detail: str):
    fake_curl(monkeypatch, exit_code, output)
    assert checks.health_over_tls("https://203.0.113.1/health") == (healthy, detail)


def test_the_health_request_cannot_switch_off_certificate_checks(monkeypatch: pytest.MonkeyPatch):
    seen = fake_curl(monkeypatch, 0, b'{"status":"ok"}\n200')
    checks.health_over_tls("https://203.0.113.1/health")
    command = seen[0]
    assert command[1] == "-q" and command[-1].startswith("https://") and "=https" in command
    for option in ("-k", "--insecure", "--ssl-no-revoke", "--cacert", "--capath", "-L", "--location", "--proxy-insecure"):
        assert option not in command
    source = (FOLDER / "disposable_checks.py").read_text(encoding="utf-8")
    # The verifier that rejected a valid chain on Windows must not come back.
    assert not re.search(r"(?m)^\s*(import|from) (urllib|ssl|http)\b", source)
    assert "CERT_NONE" not in source and "_create_unverified_context" not in source


@pytest.mark.skipif(os.name != "nt", reason="Windows has a curl of its own")
def test_windows_uses_its_own_curl_not_the_first_on_path():
    assert Path(checks.curl_program()).parent == Path(os.environ["SystemRoot"], "System32")


def test_an_untrusted_certificate_is_refused_before_anything_is_sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    git = shutil.which("git") or ""
    openssl = next((str(p / "mingw64" / "bin" / "openssl.exe") for p in Path(git).parents
                    if (p / "mingw64" / "bin" / "openssl.exe").is_file()), shutil.which("openssl"))
    if not openssl:
        pytest.skip("needs openssl")
    key, certificate = tmp_path / "key.pem", tmp_path / "certificate.pem"
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
                    "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", str(key), "-out", str(certificate)],
                   check=True, capture_output=True, env=os.environ | {"MSYS_NO_PATHCONV": "1"})
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: object) -> None:
            return None

        def do_GET(self) -> None:
            requests.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

    class Server(ThreadingHTTPServer):
        def handle_error(self, *_: object) -> None:  # the client hangs up mid-handshake
            return None

    server = Server(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    try:
        healthy, detail = checks.health_over_tls(f"https://127.0.0.1:{server.server_address[1]}/health")
    finally:
        server.shutdown()
        server.server_close()
    assert healthy is False and detail.startswith(("curl exit 60", "curl exit 35")), detail
    assert requests == []


# --- the PowerShell workflow --------------------------------------------------


def test_the_scripts_hold_no_identifier_or_local_path():
    for path in FOLDER.iterdir():
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"ocid1\.[a-z]+\.oc1\.[a-z-]*\.[a-z0-9]{20,}|[Cc]:[\\/]+Users|-----BEGIN", text), path.name
            assert str(PRODUCTION_IP) not in text and "129.80." not in text, path.name


def test_the_only_apply_is_of_a_saved_gated_plan():
    script = (FOLDER / "disposable.ps1").read_text(encoding="utf-8")
    applies = re.findall(r"terraform \$chdir apply[^\n]*", script)
    assert applies == ["terraform $chdir apply -input=false -no-color $file"]
    assert script.index("Invoke-Disposable gate --kind $kind") < script.index(applies[0])
    for forbidden in ("-auto-approve", "terraform $chdir destroy", "-target", "-migrate-state", "state rm", "force-unlock"):
        assert forbidden not in script
    assert (FOLDER / "host-verify.sh").read_bytes().count(b"\r") == 0


E2E = os.environ.get("TERRAFORM_OFFLINE_PLAN") == "1" and os.name == "nt"

TERRAFORM_LAUNCHER = r'''
import json, os, subprocess, sys
from pathlib import Path
lab = json.loads(Path(os.environ["LAB"]).read_text())
args = sys.argv[1:]
command = next((a for a in args if not a.startswith("-")), "")
with open(lab["calls"], "a") as log:
    log.write("terraform " + command + "\n")
if command == "plan" and "-destroy" in args:
    args.append("-refresh=false")  # a refresh would call OCI
if command == "init" and lab["mirror"]:
    args.append("-plugin-dir=" + lab["mirror"])
if command == "apply":
    # Never the real apply: it would call OCI.
    outcome = Path(lab["apply_outcome"]).read_text()
    if outcome == "succeed":
        record = json.loads((Path(os.environ["TF_DATA_DIR"]) / "terraform.tfstate").read_text())
        target = Path(record["backend"]["config"]["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(Path(lab["applied_state"]).read_text())
        print("Apply complete! Resources: 6 added, 0 changed, 0 destroyed.")
        sys.exit(0)
    sys.exit("Error: 500-InternalError, Out of host capacity.")
sys.exit(subprocess.call([lab["terraform"], *args], env=dict(os.environ) | lab["env"]))
'''

OCI_LAUNCHER = r'''
import json, os, sys
from pathlib import Path
lab = json.loads(Path(os.environ["LAB"]).read_text())
words = []
for arg in sys.argv[1:]:
    if arg.startswith("--"):
        break
    words.append(arg)
key = " ".join(words)
with open(lab["calls"], "a") as log:
    log.write("oci " + key + "\n")
if not os.environ.get("OCI_CLI_PASSPHRASE"):
    sys.exit("no passphrase")
answers = json.loads(Path(lab["answers"]).read_text())
if "--security-list-id" in sys.argv:
    specific = key + " " + sys.argv[sys.argv.index("--security-list-id") + 1]
    key = specific if specific in answers else key
if key not in answers:
    sys.exit("unknown query: " + key)
if answers[key] != []:
    # Written the way the real CLI writes it: non-ASCII kept, in the stream's
    # encoding, which on a Windows pipe is cp1252 unless it is told otherwise.
    if "PYTHONIOENCODING" not in os.environ:
        sys.stdout.reconfigure(encoding="cp1252")
    if Path(lab["answers"] + ".cp1252").exists():  # a CLI that ignores the setting
        sys.stdout.reconfigure(encoding="cp1252")
    print(json.dumps({"data": answers[key]}, ensure_ascii=False))
'''


SSH_LAUNCHER = r'''
import json, os, sys
from pathlib import Path
lab = json.loads(Path(os.environ["LAB"]).read_text())
with open(lab["calls"], "a") as log:
    log.write("ssh " + sys.argv[-1] + "\n")
if sys.argv[-1] in ("sh -s", "sh -s -- deployed"):
    sys.stdin.buffer.read()
    sys.stdout.write(lab["host_deployed"] if sys.argv[-1].endswith("deployed") else lab["host"])
'''


# What broke the first live run: the real instance listing carries this.
PROCESSOR = {"shape-config": {"processor-description": "2.0 GHz AMD EPYC\u2122 7551 (Naples)"}}


def oci_answers(instances: int) -> dict[str, Any]:
    return {
        "iam region list": [{"name": "us-ashburn-1"}],
        "iam region-subscription list": [{"is-home-region": True, "region-name": "us-ashburn-1"}],
        "compute image get": {"lifecycle-state": "AVAILABLE", "operating-system": "Canonical Ubuntu",
                              "operating-system-version": "24.04", "display-name": "Canonical-Ubuntu-24.04"},
        "compute image-shape-compatibility-entry list": [{"shape": checks.SHAPE}],
        "iam compartment list": [], "iam availability-domain list": [{"name": AD}],
        "compute instance list": [item(f"vm-{n}", shape=checks.SHAPE, **PROCESSOR) for n in range(instances)],
        "bv boot-volume list": [item("disk", **{"size-in-gbs": 50})], "bv volume list": [],
        "network vcn list": [item("document-storage-vcn")], "bv boot-volume-backup list": [], "bv backup list": [],
        "limits definition list": [{"name": "vm-standard-e2-1-micro-count", "scope-type": "AD"},
                                   {"name": "vcn-count", "scope-type": "REGION"}],
        "limits resource-availability get": {"available": 1},
        "usage-api usage-summary request-summarized-usages": {"items": [{"computed-amount": 0}]},
    }


class Lab:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.config, home = make_store(root)
        self.store = root / "store"
        terraform = shutil.which("terraform")
        git = shutil.which("git") or ""
        openssl = next((str(p / "mingw64" / "bin" / "openssl.exe") for p in Path(git).parents
                        if (p / "mingw64" / "bin" / "openssl.exe").is_file()), shutil.which("openssl"))
        if not (terraform and openssl):
            pytest.skip("needs terraform and openssl")
        subprocess.run([openssl, "genrsa", "-out", str(home / ".oci" / "key.pem"), "2048"], check=True, capture_output=True)
        (root / "bin").mkdir()
        for name, source in (("terraform", TERRAFORM_LAUNCHER), ("oci", OCI_LAUNCHER), ("ssh", SSH_LAUNCHER)):
            (root / f"{name}.py").write_text(source, encoding="utf-8")
            (root / "bin" / f"{name}.cmd").write_text(f'@"{sys.executable}" "{root / f"{name}.py"}" %*\n', encoding="utf-8")
        closed = "http://127.0.0.1:9"
        self.closed = closed
        self.apply_outcome, self.applied_state = root / "apply-outcome", root / "applied.tfstate"
        self.apply_outcome.write_text("fail")
        mirror = os.environ.get("DISPOSABLE_PROVIDER_MIRROR", "")
        self.answers, self.calls_file = root / "answers.json", root / "calls.log"
        self.set_instances(1)
        self.lab = root / "lab.json"
        self.lab.write_text(json.dumps({
            "terraform": terraform, "mirror": mirror, "calls": str(self.calls_file), "answers": str(self.answers),
            "apply_outcome": str(self.apply_outcome), "applied_state": str(self.applied_state), "host": GOOD_HOST,
            "host_deployed": GOOD_DEPLOYED,
            "env": {"TF_HOME_OVERRIDE": str(home), "HTTP_PROXY": closed, "HTTPS_PROXY": closed,
                    "CLIENT_HOST_OVERRIDES": f"oci_core.ComputeClient={closed};oci_core.VirtualNetworkClient={closed}"}}))
        self.env_dir = self.store / "disposable" / "m2-lab"

    def set_instances(self, count: int) -> None:
        self.answers.write_text(json.dumps(oci_answers(count)), encoding="utf-8")

    def run(self, arguments: str, confirm: str = "") -> subprocess.CompletedProcess[str]:
        harness = self.root / "harness.ps1"
        harness.write_text(
            "function global:Read-Host { param($Prompt, [switch]$AsSecureString)\n"
            "  if ($AsSecureString) { return (ConvertTo-SecureString 'synthetic' -AsPlainText -Force) }\n"
            f"  '{confirm}' }}\n"
            f"& '{FOLDER / 'disposable.ps1'}' -Config '{self.config}' {arguments}\nexit $LASTEXITCODE\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not re.match(r"^(TF_|OCI_|CLIENT_HOST|DOCSTORE_)", k, re.I)}
        path = next(k for k in env if k.upper() == "PATH")
        env[path] = os.pathsep.join([str(self.root / "bin"), str(Path(sys.executable).parent), env[path]])
        env["LAB"] = str(self.lab)
        env.update(HTTP_PROXY=self.closed, HTTPS_PROXY=self.closed)  # nothing may leave this machine
        for name in ("terraform", "oci", "ssh"):
            found = shutil.which(name, path=env[path])
            assert found and Path(found).parent == self.root / "bin", name
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
                              env=env, capture_output=True, text=True, errors="replace", timeout=900, stdin=subprocess.DEVNULL)
        done.stdout += done.stderr
        return done

    def calls(self) -> str:
        return self.calls_file.read_text() if self.calls_file.exists() else ""


@pytest.mark.skipif(not E2E, reason="set TERRAFORM_OFFLINE_PLAN=1 on Windows")
def test_the_plan_command_end_to_end_and_the_apply_gates(tmp_path: Path):
    lab = Lab(tmp_path)
    before = sorted(p.name for p in checks.CONFIG_DIR.iterdir())
    plan = f"-Action plan -SourceIp {SOURCE_IP} -Owner 'Test Owner'"

    lab.set_instances(2)
    refused = lab.run(plan)
    assert refused.returncode != 0 and "No free capacity" in refused.stdout, refused.stdout
    assert "terraform plan" not in lab.calls() and not (lab.env_dir / "create.tfplan").exists()

    lab.set_instances(1)
    cp1252 = Path(f"{lab.answers}.cp1252")
    cp1252.write_text("")
    unreadable = lab.run(plan)
    assert unreadable.returncode != 0, unreadable.stdout
    assert "oci compute instance list" in unreadable.stdout and "0x99" in unreadable.stdout, unreadable.stdout
    assert "COULD NOT RUN" in unreadable.stdout and "No free capacity" not in unreadable.stdout
    assert "terraform plan" not in lab.calls() and not (lab.env_dir / "create.tfplan").exists()
    assert json.loads((lab.env_dir / "capacity.json").read_text())["passed"] is False
    cp1252.unlink()
    key = (lab.env_dir / "ssh" / "id_ed25519").read_bytes()

    made = lab.run(plan)
    assert made.returncode == 0, made.stdout
    assert "Nothing was created" in made.stdout and "recorded tenancy cost, last 30 days: 0.0" in made.stdout
    digest = re.search(r"CREATE PLAN SHA-256: ([0-9a-f]{64})", made.stdout)
    assert digest and (lab.env_dir / "create.tfplan").is_file()
    assert not (lab.env_dir / "state" / "m2-lab.tfstate").exists()
    assert json.loads((lab.env_dir / "variables.tfvars.json").read_text())["owner"] == "Test Owner"
    assert (lab.env_dir / "limit-names.json").is_file()
    assert (lab.env_dir / "ssh" / "id_ed25519").read_bytes() == key  # reused, not replaced
    assert "terraform apply" not in lab.calls()
    assert sorted(p.name for p in checks.CONFIG_DIR.iterdir()) == before

    wrong = lab.run(f"-Action apply -ApprovedSha256 {'0' * 64}", confirm="CREATE m2-lab")
    assert wrong.returncode != 0 and "A gate failed" in wrong.stdout, wrong.stdout
    unconfirmed = lab.run(f"-Action apply -ApprovedSha256 {digest[1]}", confirm="yes")
    assert unconfirmed.returncode != 0 and "Not confirmed" in unconfirmed.stdout, unconfirmed.stdout

    record = lab.env_dir / "tfdata" / "terraform.tfstate"
    original = record.read_text()
    backend = json.loads(original)
    backend["backend"]["config"]["path"] = str(lab.store / "terraform" / "production" / "production.tfstate")
    record.write_text(json.dumps(backend))
    redirected = lab.run(f"-Action apply -ApprovedSha256 {digest[1]}", confirm="CREATE m2-lab")
    assert redirected.returncode != 0 and "own state file" in redirected.stdout, redirected.stdout
    record.write_text(original)

    lab.set_instances(2)
    full = lab.run(f"-Action apply -ApprovedSha256 {digest[1]}", confirm="CREATE m2-lab")
    assert full.returncode != 0 and "Capacity changed" in full.stdout, full.stdout
    assert "terraform apply" not in lab.calls()


def disposable_security_list() -> dict[str, Any]:
    def tcp(port: int) -> dict[str, Any]:
        return {"protocol": "6", "source": f"{SOURCE_IP}/32",
                "tcp-options": {"destination-port-range": {"min": port, "max": port}}}

    icmp = {"protocol": "1", "source": "0.0.0.0/0", "icmp-options": {"type": 3, "code": 4}}
    return {"ingress-security-rules": [tcp(22), tcp(80), tcp(443), icmp], "egress-security-rules": []}


@pytest.mark.skipif(not E2E, reason="set TERRAFORM_OFFLINE_PLAN=1 on Windows")
def test_the_apply_command_uses_the_approved_plan_once_and_then_verifies(tmp_path: Path):
    lab = Lab(tmp_path)

    def plan() -> str:
        made = lab.run(f"-Action plan -SourceIp {SOURCE_IP} -Owner tester")
        assert made.returncode == 0, made.stdout
        return re.search(r"CREATE PLAN SHA-256: ([0-9a-f]{64})", made.stdout)[1]  # type: ignore[index]

    def apply(digest: str) -> subprocess.CompletedProcess[str]:
        return lab.run(f"-Action apply -ApprovedSha256 {digest}", confirm="CREATE m2-lab")

    digest = plan()
    failed = apply(digest)
    assert failed.returncode != 0 and "terraform apply failed" in failed.stdout, failed.stdout
    assert not (lab.env_dir / "create.tfplan").exists() and list((lab.env_dir / "logs").glob("used-create-*.tfplan"))
    again = apply(digest)
    assert again.returncode != 0 and "A gate failed" in again.stdout, again.stdout
    assert lab.calls().count("terraform apply") == 1

    values = resource_values()
    for index, address in enumerate(values):
        values[address]["id"] = f"ocid1.synthetic.disposable{index}"
    values["module.compute.oci_core_instance.this"] |= {"public_ip": "127.0.0.2", "private_ip": "10.50.1.5"}
    write_state(lab.applied_state, values)
    answers = oci_answers(1) | {
        "compute instance get": {"id": "synthetic", "lifecycle-state": "RUNNING", "shape": checks.SHAPE},
        "compute boot-volume-attachment list": [{"boot-volume-id": "synthetic"}],
        "bv boot-volume get": {"size-in-gbs": 50},
        "network security-list get": disposable_security_list(),
        f"network security-list get {PRODUCTION_IDS['oci_core_default_security_list.this[0]']}":
            {"ingress-security-rules": [], "egress-security-rules": []},
    }
    digest = plan()
    lab.answers.write_text(json.dumps(answers), encoding="utf-8")
    lab.apply_outcome.write_text("succeed")
    done = apply(digest)

    recorded = json.loads((lab.env_dir / "checks.json").read_text())
    assert recorded["state"]["passed"] and recorded["cloud"]["passed"], done.stdout
    # Only what needs a real machine and the internet can fail here.
    assert recorded["host"]["failures"] == [
        "from outside: SSH answers",
        "production /health answers over verified TLS (curl exit 7: could not connect)"], done.stdout
    assert done.returncode != 0 and "Verification FAILED: verify-host" in done.stdout
    assert lab.calls().count("terraform apply") == 2 and "ssh sh -s" in lab.calls()
    assert json.loads((lab.env_dir / "manifest.json").read_text())["lineage"] == "one"
    assert list((lab.env_dir / "logs").glob("state-after-create-*.tfstate"))
    summary = (lab.env_dir / "evidence.json").read_text()
    assert "ocid1." not in summary and SOURCE_IP not in summary

    # The deployed state is named, never guessed, and its record sits beside the bootstrap one.
    wrong_command = lab.run("-Action plan -State deployed")
    assert wrong_command.returncode != 0 and "applies to -Action verify only" in wrong_command.stdout, wrong_command.stdout
    bootstrap_record = recorded["host"]
    deployed = lab.run("-Action verify -State deployed")  # the release evidence is found by default
    again = json.loads((lab.env_dir / "checks.json").read_text())
    assert "ssh sh -s -- deployed" in lab.calls() and again["host"] == bootstrap_record, deployed.stdout
    assert again["deployed"]["state"] == "deployed" and again["state"]["passed"] and again["cloud"]["passed"], deployed.stdout
    # Every host-side check of the deployed state passes; only what needs the real machine and the internet fails here.
    failures = again["deployed"]["failures"]
    assert {"from outside: port 22 answers", "from outside: port 80 answers", "from outside: port 443 answers",
            "the host published a certificate that can be used to verify its gateway",
            "production /health answers over verified TLS (curl exit 7: could not connect)"} <= set(failures), deployed.stdout
    # The stand-in host is a loopback address, so a service of the machine running the test can answer on a private port.
    assert all(f.startswith("from outside: nothing answers on ") for f in failures if f not in {
        "from outside: port 22 answers", "from outside: port 80 answers", "from outside: port 443 answers",
        "the host published a certificate that can be used to verify its gateway",
        "production /health answers over verified TLS (curl exit 7: could not connect)"}), failures
    assert deployed.returncode != 0 and "Verification FAILED: verify-host" in deployed.stdout
    summary = (lab.env_dir / "evidence.json").read_text()
    assert '"deployed"' in summary and "ocid1." not in summary and SOURCE_IP not in summary and "gateway_cert_b64" not in summary

    # Teardown: a real provider destroy plan, then the stand-in apply.
    lab.run("-Action destroy-plan")
    torn = lab.run("-Action destroy-plan")
    assert torn.returncode == 0, torn.stdout
    teardown = re.search(r"DESTROY PLAN SHA-256: ([0-9a-f]{64})", torn.stdout)
    assert teardown and "Nothing was destroyed" in torn.stdout, torn.stdout

    crossed = lab.run(f"-Action destroy -ApprovedSha256 {digest}", confirm="DESTROY m2-lab")
    assert crossed.returncode != 0 and "A gate failed" in crossed.stdout, crossed.stdout
    unconfirmed = lab.run(f"-Action destroy -ApprovedSha256 {teardown[1]}", confirm="DESTROY other")
    assert unconfirmed.returncode != 0 and "Not confirmed" in unconfirmed.stdout, unconfirmed.stdout

    # A state that gained a production resource since the plan: refused.
    state = lab.env_dir / "state" / "m2-lab.tfstate"
    original = state.read_text()
    poisoned = copy.deepcopy(values)
    poisoned["module.compute.oci_core_instance.this"]["id"] = PRODUCTION_IDS["oci_core_instance.api"]
    write_state(state, poisoned)
    refused = lab.run(f"-Action destroy -ApprovedSha256 {teardown[1]}", confirm="DESTROY m2-lab")
    assert refused.returncode != 0 and "refers to production" in refused.stdout, refused.stdout
    state.write_text(original)
    assert lab.calls().count("terraform apply") == 2

    write_state(lab.applied_state, {})
    destroyed = lab.run(f"-Action destroy -ApprovedSha256 {teardown[1]}", confirm="DESTROY m2-lab")
    assert destroyed.returncode == 0 and "TEARDOWN VERIFIED" in destroyed.stdout, destroyed.stdout
    assert lab.calls().count("terraform apply") == 3
