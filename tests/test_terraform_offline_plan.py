"""Rehearse the production adoption with the real OCI provider, offline.

A small fake of the OCI REST API runs on localhost and the provider is pointed
at it with CLIENT_HOST_OVERRIDES. The real `terraform import` and `terraform
plan` then run: the provider's own read and diff logic decides what the
production configuration would propose. No OCI account is involved.

The API responses are written from the verified inventory and the provider
source, so this cannot show that the real resources return exactly these
fields. The real import preview still has to be reviewed.

Runs only with TERRAFORM_OFFLINE_PLAN=1 and `terraform` and `openssl` on PATH.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

import pytest

from tests.terraform_helpers import check_plan

ROOT = Path(__file__).parent.parent
PRODUCTION = ROOT / "infra" / "terraform" / "envs" / "production"

pytestmark = pytest.mark.skipif(
    os.environ.get("TERRAFORM_OFFLINE_PLAN") != "1",
    reason="set TERRAFORM_OFFLINE_PLAN=1 to rehearse adoption with the real provider",
)

COMPARTMENT = "ocid1.tenancy.oc1..synthetic"
IMAGE = "ocid1.image.oc1.iad.synthetic"
PUBLIC_IP = "203.0.113.10"
PRIVATE_IP = "10.0.1.10"
VCN = "ocid1.vcn.oc1.iad.synthetic"
IGW = "ocid1.internetgateway.oc1.iad.synthetic"
ROUTES = "ocid1.routetable.oc1.iad.synthetic"
SECURITY = "ocid1.securitylist.oc1.iad.synthetic"
SUBNET = "ocid1.subnet.oc1.iad.synthetic"
INSTANCE = "ocid1.instance.oc1.iad.synthetic"
VNIC = "ocid1.vnic.oc1.iad.synthetic"
BOOT = "ocid1.bootvolume.oc1.iad.synthetic"
AD = "synt:US-ASHBURN-AD-2"
CREATED = "2026-11-01T00:00:00.000Z"


def record(identifier: str, name: str, state: str = "AVAILABLE", **extra: Any) -> dict[str, Any]:
    return {
        "id": identifier,
        "compartmentId": COMPARTMENT,
        "displayName": name,
        "lifecycleState": state,
        # Existing tags are unknown, so every object carries some: the
        # configuration declares none and must not propose removing them.
        "freeformTags": {"set-by-hand": "yes"},
        "definedTags": {"Oracle-Tags": {"CreatedBy": "synthetic"}},
        "timeCreated": CREATED,
        **extra,
    }


def tcp(port: int) -> dict[str, Any]:
    return {
        "protocol": "6",
        "source": "0.0.0.0/0",
        "sourceType": "CIDR_BLOCK",
        "isStateless": False,
        "tcpOptions": {"destinationPortRange": {"min": port, "max": port}},
    }


def icmp(source: str, kind: int, code: int | None) -> dict[str, Any]:
    options = {"type": kind} if code is None else {"type": kind, "code": code}
    return {
        "protocol": "1",
        "source": source,
        "sourceType": "CIDR_BLOCK",
        "isStateless": False,
        "icmpOptions": options,
    }


def api_objects(*, default_security_list: bool) -> dict[str, Any]:
    default_list = SECURITY if default_security_list else "ocid1.securitylist.oc1.iad.other"
    vnic_attachment = record(
        "ocid1.vnicattachment.oc1.iad.synthetic", "attachment", "ATTACHED",
        instanceId=INSTANCE, vnicId=VNIC, subnetId=SUBNET, availabilityDomain=AD,
    )
    boot_attachment = record(
        "ocid1.bootvolumeattachment.oc1.iad.synthetic", "boot attachment", "ATTACHED",
        instanceId=INSTANCE, bootVolumeId=BOOT, availabilityDomain=AD,
    )
    return {
        f"instances/{INSTANCE}": record(
            INSTANCE, "document-storage-api", "RUNNING",
            availabilityDomain=AD,
            faultDomain="FAULT-DOMAIN-1",
            shape="VM.Standard.E2.1.Micro",
            shapeConfig={"ocpus": 1.0, "memoryInGBs": 1.0, "vcpus": 2},
            region="iad",
            imageId=IMAGE,
            sourceDetails={"sourceType": "image", "imageId": IMAGE},
            metadata={"ssh_authorized_keys": "ssh-ed25519 AAAAsynthetic"},
            extendedMetadata={},
            # OCI returns these on instances; without them the provider
            # reports the two fields as unknown and proposes an update.
            systemTags={"orcl-cloud": {"free-tier-retained": "true"}},
            securityAttributes={},
            launchMode="PARAVIRTUALIZED",
            launchOptions={
                "bootVolumeType": "PARAVIRTUALIZED",
                "firmware": "UEFI_64",
                "networkType": "PARAVIRTUALIZED",
                "remoteDataVolumeType": "PARAVIRTUALIZED",
                "isPvEncryptionInTransitEnabled": True,
                "isConsistentVolumeNamingEnabled": True,
            },
            instanceOptions={"areLegacyImdsEndpointsDisabled": True},
            availabilityConfig={"recoveryAction": "RESTORE_INSTANCE"},
        ),
        "vnicAttachments": [vnic_attachment],
        f"vnics/{VNIC}": record(
            VNIC, "document-storage-api",
            availabilityDomain=AD,
            hostnameLabel="document-storage-api",
            isPrimary=True,
            privateIp=PRIVATE_IP,
            publicIp=PUBLIC_IP,
            subnetId=SUBNET,
            skipSourceDestCheck=False,
            nsgIds=[],
            macAddress="00:00:17:00:00:01",
        ),
        "bootVolumeAttachments": [boot_attachment],
        f"bootVolumes/{BOOT}": record(
            BOOT, "boot", availabilityDomain=AD, sizeInGBs=50, vpusPerGB=10, imageId=IMAGE
        ),
        f"vcns/{VCN}": record(
            VCN, "document-storage-vcn",
            cidrBlock="10.0.0.0/16",
            cidrBlocks=["10.0.0.0/16"],
            dnsLabel="docstorage",
            defaultRouteTableId=ROUTES,
            defaultSecurityListId=default_list,
            defaultDhcpOptionsId="ocid1.dhcpoptions.oc1.iad.synthetic",
        ),
        f"internetGateways/{IGW}": record(IGW, "document-storage-igw", vcnId=VCN, isEnabled=True),
        f"routeTables/{ROUTES}": record(
            ROUTES, "synthetic routes", vcnId=VCN,
            routeRules=[
                {
                    "destination": "0.0.0.0/0",
                    "destinationType": "CIDR_BLOCK",
                    "networkEntityId": IGW,
                    "routeType": "STATIC",
                }
            ],
        ),
        f"securityLists/{SECURITY}": record(
            SECURITY, "synthetic list", vcnId=VCN,
            ingressSecurityRules=[
                tcp(22), tcp(80), tcp(443),
                icmp("0.0.0.0/0", 3, 4), icmp("10.0.0.0/16", 3, None),
            ],
            egressSecurityRules=[
                {
                    "protocol": "all",
                    "destination": "0.0.0.0/0",
                    "destinationType": "CIDR_BLOCK",
                    "isStateless": False,
                }
            ],
        ),
        f"subnets/{SUBNET}": record(
            SUBNET, "document-storage-public",
            vcnId=VCN,
            cidrBlock="10.0.1.0/24",
            ipv4CidrBlocks=["10.0.1.0/24"],
            dnsLabel="documentstorage",
            prohibitPublicIpOnVnic=False,
            prohibitInternetIngress=False,
            routeTableId=ROUTES,
            securityListIds=[SECURITY],
            dhcpOptionsId="ocid1.dhcpoptions.oc1.iad.synthetic",
        ),
    }


class FakeOci:
    """Read-only. Any other method is recorded and refused."""

    def __init__(self, objects: dict[str, Any]) -> None:
        self.objects = objects
        self.requests: list[tuple[str, str]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                return None

            def answer(self) -> None:
                path = urlsplit(self.path).path.strip("/").removeprefix("20160918/")
                fake.requests.append((self.command, path))
                body = fake.objects.get(path)
                status = 200
                if self.command != "GET":
                    status, body = 405, {"code": "MethodNotAllowed", "message": "read only"}
                elif body is None:
                    status, body = 404, {"code": "NotAuthorizedOrNotFound", "message": path}
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("opc-request-id", "synthetic")
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_PUT = do_POST = do_DELETE = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class Workspace:
    def __init__(self, root: Path) -> None:
        self.default_security_list = True
        self.directory = root / "production"
        self.directory.mkdir()
        for source in [*PRODUCTION.glob("*.tf"), PRODUCTION / ".terraform.lock.hcl"]:
            if source.name != "imports.tf":
                shutil.copy(source, self.directory / source.name)
        self.state = root / "synthetic.tfstate"
        # The provider refuses to start without credential-shaped settings, and
        # it reads ~/.oci/config from the real home directory. So only the
        # temporary copy gets a provider block with synthetic values. The key is
        # generated here, registered nowhere and deleted with tmp_path.
        key = root / "unregistered.pem"
        subprocess.run(
            ["openssl", "genrsa", "-out", str(key), "2048"], check=True, capture_output=True
        )
        key.chmod(0o600)
        settings = {
            "auth": "APIKey",
            "tenancy_ocid": COMPARTMENT,
            "user_ocid": "ocid1.user.oc1..synthetic",
            "fingerprint": ":".join(["00"] * 16),
            "private_key_path": key.as_posix(),
        }
        body = "".join(f"  {name} = {json.dumps(value)}\n" for name, value in settings.items())
        (self.directory / "providers.tf").write_text(
            'provider "oci" {\n  region = var.region\n' + body + "}\n", encoding="utf-8"
        )
        self.environment = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith(("OCI_", "TF_VAR_")) and "proxy" not in name.lower()
        }
        self.environment |= {"CHECKPOINT_DISABLE": "1", "TF_DATA_DIR": str(root / "tf-data")}
        self.variables: dict[str, Any] = {
            "region": "us-ashburn-1",
            "compartment_ocid": COMPARTMENT,
            "network_ownership_confirmed": True,
            "security_list_is_vcn_default": True,
            "availability_domain": AD,
            "fault_domain": "FAULT-DOMAIN-1",
            "source_image_ocid": IMAGE,
            "expected_public_ip": PUBLIC_IP,
            "expected_private_ip": PRIVATE_IP,
        }
        self.api: FakeOci | None = None

    def start(self) -> None:
        self.api = FakeOci(api_objects(default_security_list=self.default_security_list))
        self.environment["CLIENT_HOST_OVERRIDES"] = ";".join(
            f"oci_core.{client}={self.api.url}"
            for client in ("ComputeClient", "VirtualNetworkClient", "BlockstorageClient")
        )
        self.write_variables()
        self.terraform(
            "init", "-input=false", "-no-color",
            f"-backend-config=path={self.state.as_posix()}",
        )

    def write_variables(self) -> None:
        self.variables["security_list_is_vcn_default"] = self.default_security_list
        (self.directory / "test.auto.tfvars.json").write_text(
            json.dumps(self.variables), encoding="utf-8"
        )

    def terraform(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        done = subprocess.run(
            [os.environ.get("TERRAFORM_BIN", "terraform"), f"-chdir={self.directory}", *args],
            env=self.environment,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        if check:
            assert done.returncode == 0, done.stdout + done.stderr
        return done

    def imports(self) -> list[tuple[str, str]]:
        kind = "oci_core_default_security_list" if self.default_security_list else (
            "oci_core_security_list"
        )
        # The order documented for the real adoption.
        return [
            ("oci_core_vcn.this", VCN),
            ("oci_core_internet_gateway.this", IGW),
            ("oci_core_default_route_table.this", ROUTES),
            (f"{kind}.this[0]", SECURITY),
            ("oci_core_subnet.public", SUBNET),
            ("oci_core_instance.api", INSTANCE),
        ]

    def adopt(self, *, skip: str | None = None) -> None:
        self.start()
        for address, identifier in self.imports():
            if address != skip:
                self.terraform("import", "-input=false", "-no-color", address, identifier)

    def plan(
        self, *options: str
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, Any] | None]:
        output = self.directory.parent / "plan.bin"
        done = self.terraform(
            "plan", "-input=false", "-no-color", f"-out={output}", *options, check=False
        )
        if done.returncode != 0:
            return done, None
        return done, json.loads(self.terraform("show", "-json", str(output)).stdout)

    def edit_main(self, old: str, new: str) -> None:
        path = self.directory / "main.tf"
        text = path.read_text(encoding="utf-8")
        assert old in text
        path.write_text(text.replace(old, new), encoding="utf-8")


@pytest.fixture
def workspace(tmp_path: Path) -> Iterator[Workspace]:
    space = Workspace(tmp_path)
    yield space
    if space.api is not None:
        # Import and plan must never have tried to write anything.
        assert {method for method, _path in space.api.requests} <= {"GET"}
        space.api.close()


def actions(plan: dict[str, Any]) -> dict[str, list[str]]:
    return {r["address"]: r["change"]["actions"] for r in plan["resource_changes"]}


@pytest.mark.parametrize("default_security_list", [True, False])
def test_imported_infrastructure_plans_as_no_change(
    workspace: Workspace, default_security_list: bool
):
    workspace.default_security_list = default_security_list
    workspace.adopt()
    done, plan = workspace.plan()
    assert plan is not None, done.stdout + done.stderr
    assert set(map(tuple, actions(plan).values())) == {("no-op",)}, done.stdout
    assert check_plan.evaluate(plan) == []


def test_writing_the_verified_dns_setting_would_replace_the_vm(workspace: Workspace):
    workspace.adopt()
    workspace.edit_main(
        "\n  instance_options {",
        "\n  create_vnic_details {\n    assign_private_dns_record = true\n  }\n\n"
        "  instance_options {",
    )
    done, plan = workspace.plan()
    assert plan is None
    assert "Instance cannot be destroyed" in done.stdout + done.stderr

    # Without the protection, this is what the provider would do.
    workspace.edit_main(
        "    prevent_destroy = true\n\n    # One attribute only.", "    # One attribute only."
    )
    done, plan = workspace.plan()
    assert plan is not None, done.stdout + done.stderr
    assert sorted(actions(plan)["oci_core_instance.api"]) == ["create", "delete"]
    assert "oci_core_instance.api: replace is not allowed" in check_plan.evaluate(plan)


def test_a_rule_description_mismatch_is_an_update_and_is_rejected(workspace: Workspace):
    workspace.adopt()
    workspace.variables["ingress_rule_descriptions"] = {"https": "not what is there"}
    workspace.write_variables()
    done, plan = workspace.plan()
    assert plan is not None, done.stdout + done.stderr
    assert actions(plan)["oci_core_default_security_list.this[0]"] == ["update"]
    assert check_plan.evaluate(plan)


def test_removing_a_resource_block_loses_prevent_destroy_and_is_rejected(workspace: Workspace):
    workspace.adopt()
    main = workspace.directory / "main.tf"
    text = main.read_text(encoding="utf-8")
    main.write_text(text[: text.index('resource "oci_core_instance" "api"')], encoding="utf-8")
    (workspace.directory / "outputs.tf").unlink()

    done, plan = workspace.plan()
    assert plan is not None, done.stdout + done.stderr
    assert actions(plan)["oci_core_instance.api"] == ["delete"]
    assert "oci_core_instance.api: delete is not allowed" in check_plan.evaluate(plan)


def test_a_change_made_outside_terraform_is_rejected_even_with_nothing_to_apply(
    workspace: Workspace,
):
    workspace.adopt()
    assert workspace.api is not None
    workspace.api.objects[f"vcns/{VCN}"]["freeformTags"] = {"set-by-hand": "changed"}

    done, plan = workspace.plan()
    assert plan is not None, done.stdout + done.stderr
    assert set(map(tuple, actions(plan).values())) == {("no-op",)}, done.stdout
    assert check_plan.evaluate(plan) == ["oci_core_vcn.this: drift detected outside Terraform"]


@pytest.mark.parametrize("option", ["-target=oci_core_vcn.this", "-refresh-only"])
def test_a_partial_plan_is_unusable_evidence(workspace: Workspace, option: str):
    workspace.adopt()
    done, plan = workspace.plan(option)
    assert plan is not None, done.stdout + done.stderr
    with pytest.raises(check_plan.EvidenceError):
        check_plan.evaluate(plan)


def test_a_different_image_fails_the_plan(workspace: Workspace):
    workspace.adopt()
    workspace.variables["source_image_ocid"] = "ocid1.image.oc1.iad.other"
    workspace.write_variables()
    done, plan = workspace.plan()
    assert plan is None
    assert "source image differs" in done.stdout + done.stderr


def test_a_resource_that_was_not_imported_shows_as_a_rejected_create(workspace: Workspace):
    workspace.adopt(skip="oci_core_default_route_table.this")
    done, plan = workspace.plan()
    assert plan is not None, done.stdout + done.stderr
    assert actions(plan)["oci_core_default_route_table.this"] == ["create"]
    assert "oci_core_default_route_table.this: create is not allowed" in check_plan.evaluate(plan)


def test_the_import_block_preview_changes_nothing_and_applying_it_only_writes_state(
    workspace: Workspace,
):
    """The preferred procedure: imports.tf.example, one reviewed plan."""
    workspace.start()
    blocks = (PRODUCTION / "imports.tf.example").read_text(encoding="utf-8")
    for placeholder, identifier in {
        "REPLACE_VCN_OCID": VCN,
        "REPLACE_INTERNET_GATEWAY_OCID": IGW,
        "REPLACE_DEFAULT_ROUTE_TABLE_OCID": ROUTES,
        "REPLACE_SECURITY_LIST_OCID": SECURITY,
        "REPLACE_SUBNET_OCID": SUBNET,
        "REPLACE_INSTANCE_OCID": INSTANCE,
    }.items():
        blocks = blocks.replace(placeholder, identifier)
    (workspace.directory / "imports.tf").write_text(blocks, encoding="utf-8")

    done, preview = workspace.plan()
    assert preview is not None, done.stdout + done.stderr
    assert "6 to import, 0 to add, 0 to change, 0 to destroy" in done.stdout
    assert check_plan.evaluate(preview, allow_import=True) == [], done.stdout
    assert check_plan.evaluate(preview), "strict mode must not accept pending imports"
    assert not workspace.state.exists(), "a preview must not write state"

    # Against the fake API only. The fake refuses anything but GET.
    workspace.terraform("apply", "-input=false", "-no-color", str(workspace.directory.parent / "plan.bin"))
    (workspace.directory / "imports.tf").unlink()
    done, plan = workspace.plan()
    assert plan is not None, done.stdout + done.stderr
    assert check_plan.evaluate(plan) == [], done.stdout
