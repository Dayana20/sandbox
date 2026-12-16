"""Repository policy for the Terraform code and its workflow. No Terraform needed."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).parent.parent
TERRAFORM = ROOT / "infra" / "terraform"
PRODUCTION = (TERRAFORM / "envs" / "production" / "main.tf").read_text(encoding="utf-8")
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "terraform.yml"
WORKFLOW_TEXT = WORKFLOW_PATH.read_text(encoding="utf-8")
WORKFLOW = yaml.safe_load(WORKFLOW_TEXT)


def code(text: str) -> str:
    """The text without comments, so prose cannot satisfy or break a rule."""
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def committable() -> list[str]:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    done = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, text=True,
    )
    if done.returncode != 0:
        pytest.skip("not a usable git checkout")
    return done.stdout.splitlines()


# --- nothing sensitive can be committed ---------------------------------------


def test_no_state_plan_or_real_variable_file_can_be_committed():
    forbidden = re.compile(
        r"\.tfstate(\..*)?$|\.tfplan$|(^|/)tfplan[^/]*$|\.tfvars(\.json)?$|(^|/)\.terraform/"
        r"|(^|/)imports\.tf$|\.local\.[^/]+$|(^|/)\.oci/"
        r"|\.(pem|key|p12|pfx)$|(^|/)id_(rsa|ecdsa|ed25519)$"
    )
    assert [name for name in committable() if forbidden.search(name)] == []


@pytest.mark.parametrize(
    "path",
    [
        "infra/terraform/envs/production/terraform.tfvars",
        "infra/terraform/envs/production/production.tfstate",
        "infra/terraform/envs/production/terraform.tfstate.backup",
        "infra/terraform/envs/production/adopt.tfplan",
        "infra/terraform/envs/production/plan.json",
        "infra/terraform/envs/production/adopt-plan.json",
        "infra/terraform/envs/production/imports.tf",
        "infra/terraform/envs/production/inventory.local.md",
        "infra/terraform/envs/disposable/.terraform/providers/x",
        # The same files saved somewhere else in the repository.
        "production.tfstate",
        "backups/production.tfstate.backup",
        "adopt.tfplan",
        "docs/plan.json",
        "terraform.tfvars",
        "docs/inventory.local.md",
        ".oci/config",
        "oci_api_key.pem",
        "scripts/deploy.key",
        "id_ed25519",
    ],
)
def test_sensitive_files_are_ignored(path: str):
    committable()  # skips where git cannot be used
    done = subprocess.run(["git", "check-ignore", "--no-index", "-q", path], cwd=ROOT)
    assert done.returncode == 0, f"{path} is not ignored"


def test_lock_files_are_committable():
    names = committable()
    for env in ("production", "disposable"):
        assert f"infra/terraform/envs/{env}/.terraform.lock.hcl" in names


def test_no_real_oci_identifier_or_key_is_committed():
    # A real OCID ends in a long unique string; placeholders and fakes do not.
    real_ocid = re.compile(r"ocid1\.[a-z]+\.oc1\.[a-z-]*\.[a-z0-9]{40,}")
    key = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
    offenders = []
    for name in committable():
        path = ROOT / name
        if path.is_file() and path.stat().st_size < 1_000_000:
            text = path.read_text(encoding="utf-8", errors="ignore")
            if real_ocid.search(text) or key.search(text):
                offenders.append(name)
    assert offenders == []


# --- production is adoption-only and protected ---------------------------------


def resource_blocks(text: str) -> dict[str, str]:
    blocks = re.findall(r'^resource "(\w+)" "(\w+)" \{\n(.*?)^\}', text, re.M | re.S)
    return {f"{kind}.{name}": body for kind, name, body in blocks}


def test_every_production_resource_is_protected_from_destroy():
    blocks = resource_blocks(PRODUCTION)
    assert set(blocks) == {
        "oci_core_vcn.this",
        "oci_core_internet_gateway.this",
        "oci_core_default_route_table.this",
        "oci_core_default_security_list.this",
        "oci_core_security_list.this",
        "oci_core_subnet.public",
        "oci_core_instance.api",
    }
    for address, body in blocks.items():
        assert "prevent_destroy = true" in code(body), address


def test_the_only_ignored_change_is_the_boot_volume_source():
    ignored = re.findall(r"ignore_changes\s*=\s*(.+)", code(PRODUCTION))
    assert [item.strip() for item in ignored] == ["[source_details[0].source_id]"]


def test_production_never_declares_what_could_move_or_duplicate_resources():
    body = code(PRODUCTION)
    for forbidden in (
        "create_vnic_details",  # would allow replacement or a public IP change
        "metadata",  # a changed key or user_data forces replacement
        "preserve_boot_volume",
        "oci_core_public_ip",
        "oci_core_volume",
        "oci_core_boot_volume",
        'resource "oci_core_route_table"',  # the default table is adopted instead
    ):
        assert forbidden not in body, forbidden


def test_the_two_security_list_variants_declare_identical_rules():
    blocks = resource_blocks(PRODUCTION)
    rules = []
    for name in ("oci_core_default_security_list.this", "oci_core_security_list.this"):
        body = blocks[name]
        rules.append(body[body.index('dynamic "ingress_security_rules"') :])
    assert rules[0] == rules[1]


def test_no_import_runs_from_committed_configuration():
    for path in TERRAFORM.rglob("*.tf"):
        if ".terraform" in path.parts or path.name == "imports.tf":
            continue
        assert not re.search(r"^\s*import\s*\{", path.read_text(encoding="utf-8"), re.M), path


# --- disposable environments and bootstrap -------------------------------------


def test_only_gateway_and_ssh_ports_are_opened_for_disposable_environments():
    network = code((TERRAFORM / "modules" / "network" / "main.tf").read_text(encoding="utf-8"))
    assert sorted(int(p) for p in re.findall(r"port = (\d+)", network)) == [22, 80, 443]
    for private in ("8000", "5432", "6379"):
        assert private not in network


def test_disposable_code_never_refers_to_production():
    for folder in (TERRAFORM / "envs" / "disposable", TERRAFORM / "modules"):
        for path in folder.rglob("*.tf"):
            body = code(path.read_text(encoding="utf-8"))
            assert "envs/production" not in body, path
            assert "129.80.227.209" not in body, path


BOOTSTRAP = TERRAFORM / "bootstrap"


def test_bootstrap_carries_no_secret_and_deploys_nothing():
    text = "\n".join(
        code((BOOTSTRAP / name).read_text(encoding="utf-8"))
        for name in ("cloud-init.yaml.tftpl", "docstore-bootstrap.sh", "docstore-enable-gateway.sh")
    )
    for forbidden in (
        "DROPBOX_", "TRELLO_", "GHCR", "docker login", "git clone", "compose up",
        "certbot certonly", "certbot run", "PRIVATE KEY",
    ):
        assert forbidden not in text, forbidden


def test_bootstrap_scripts_use_lf_and_posix_shell():
    for name in ("docstore-bootstrap.sh", "docstore-enable-gateway.sh"):
        data = (BOOTSTRAP / name).read_bytes()
        assert data.startswith(b"#!/bin/sh\n") and b"\r" not in data
        shell = shutil.which("sh")
        if shell:
            assert subprocess.run([shell, "-n", str(BOOTSTRAP / name)]).returncode == 0


def test_the_gateway_script_still_matches_the_committed_nginx_config():
    # The script rewrites the production address; the config must contain it.
    script = (BOOTSTRAP / "docstore-enable-gateway.sh").read_text(encoding="utf-8")
    config = (ROOT / "infra" / "nginx" / "document-storage.conf").read_text(encoding="utf-8")
    assert r"129\.80\.227\.209" in script
    assert "server_name 129.80.227.209;" in config


# --- the workflow validates and never changes infrastructure -------------------


def steps() -> list[dict]:
    return [step for job in WORKFLOW["jobs"].values() for step in job["steps"]]


def test_terraform_workflow_needs_no_credential_and_cannot_change_anything():
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert "secrets." not in WORKFLOW_TEXT
    assert "environment:" not in WORKFLOW_TEXT
    commands = "\n".join(step.get("run", "") for step in steps())
    assert not re.search(r"terraform[^\n]*\s(apply|destroy|import|plan)\b", commands)
    assert "init -backend=false" in commands
    assert "fmt -check -recursive" in commands
    assert "validate" in commands
    assert "cloud-init schema" in commands


def test_terraform_workflow_pins_actions_and_binaries():
    for step in steps():
        if "uses" in step:
            assert re.search(r"@[0-9a-f]{40}$", step["uses"]), step["uses"]
    assert re.search(r"TERRAFORM_SHA256: [0-9a-f]{64}", WORKFLOW_TEXT)
    assert "sha256sum -c" in WORKFLOW_TEXT
    assert WORKFLOW["env"]["TERRAFORM_VERSION"] == "1.17.2"


def test_the_operational_deployment_workflow_knows_nothing_about_terraform():
    old = (ROOT / ".github" / "workflows" / "deploy-oci.yml").read_text(encoding="utf-8")
    assert "terraform" not in old.lower()
    assert '      - "deploy-oci-*"' in old
