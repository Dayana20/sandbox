"""The guard for disposable-environment plans, run against synthetic plan JSON."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pytest

TERRAFORM = Path(__file__).parent.parent / "infra" / "terraform"
SCRIPT = TERRAFORM / "scripts" / "check_disposable_plan.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("check_disposable_plan", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = _load()

# What a state pointed at production would make the disposable plan delete.
PRODUCTION = (
    "oci_core_vcn.this",
    "oci_core_internet_gateway.this",
    "oci_core_default_route_table.this",
    "oci_core_default_security_list.this[0]",
    "oci_core_subnet.public",
    "oci_core_instance.api",
)


def change(address: str, *actions: str, **extra: Any) -> dict[str, Any]:
    return {
        "address": address,
        "mode": "managed",
        "provider_name": "registry.terraform.io/oracle/oci",
        "change": {"actions": list(actions)},
        **extra,
    }


def plan(changes: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "format_version": "1.2",
        "terraform_version": "1.17.2",
        "planned_values": {},
        "configuration": {},
        "errored": False,
        "complete": True,
        "resource_changes": changes,
        **extra,
    }


def every(*actions: str) -> list[dict[str, Any]]:
    return [change(address, *actions) for address in sorted(guard.ADDRESSES)]


def test_the_expected_addresses_are_the_ones_the_modules_declare():
    declared = {
        f"module.{module}.{kind}.{name}"
        for module in ("network", "compute")
        for path in (TERRAFORM / "modules" / module).glob("*.tf")
        for kind, name in re.findall(r'(?m)^resource "(\w+)" "(\w+)"', path.read_text(encoding="utf-8"))
    }
    assert declared == guard.ADDRESSES
    environment = (TERRAFORM / "envs" / "disposable" / "main.tf").read_text(encoding="utf-8")
    assert not re.search(r'(?m)^resource "', environment)


def test_a_clean_creation_is_accepted():
    assert guard.evaluate(plan(every("create"))) == []


def test_repeating_a_partly_failed_creation_is_accepted():
    changes = every("create")
    changes[0]["change"]["actions"] = ["no-op"]
    assert guard.evaluate(plan(changes)) == []


@pytest.mark.parametrize("destroy", [False, True])
def test_a_plan_against_production_state_is_rejected(destroy: bool):
    changes = [change(address, "delete") for address in PRODUCTION]
    if not destroy:
        changes += every("create")
    problems = guard.evaluate(plan(changes), destroy=destroy)
    for address in PRODUCTION:
        assert f"{address}: not a disposable environment resource" in problems


@pytest.mark.parametrize("actions", [("update",), ("delete",), ("delete", "create"), ("forget",)])
def test_creation_allows_nothing_but_creating(actions: tuple[str, ...]):
    changes = every("create")
    changes[0]["change"]["actions"] = list(actions)
    assert guard.evaluate(plan(changes))


def test_creation_must_be_whole_and_add_nothing():
    assert guard.evaluate(plan(every("create")[1:]))
    assert guard.evaluate(plan(every("create") + [change("module.compute.oci_core_volume.extra", "create")]))
    assert guard.evaluate(plan(every("create") + every("create")[:1]))


def test_imports_moves_and_foreign_drift_are_rejected():
    imported = every("no-op")
    imported[0]["change"]["importing"] = {"id": "synthetic"}
    assert guard.evaluate(plan(imported))
    moved = every("no-op")
    moved[0]["previous_address"] = "oci_core_vcn.this"
    assert guard.evaluate(plan(moved))
    assert guard.evaluate(plan(every("create"), resource_drift=[{"address": "oci_core_instance.api"}]))


def test_teardown_still_passes_after_the_source_address_was_changed_by_hand():
    # The operator's address changed and the security list was edited in OCI, not
    # in Terraform. The next plan then reports drift on that one resource, and
    # its saved state may still hold the old address. Neither may block teardown.
    expect = {"name": "m2-lab", "compartment": "ocid1.tenancy.oc1..synthetic", "protected": ["10.0.1.237"],
              "ssh_source_cidr": "203.0.113.10/32", "gateway_source_cidr": "203.0.113.10/32"}

    def doomed(address: str) -> dict[str, Any]:
        values = {"compartment_id": expect["compartment"], "display_name": "dsa-m2-lab-" + address.split(".")[-2],
                  "freeform_tags": {"environment": "m2-lab", "managed_by": "terraform"}}
        if address.endswith("security_list.this"):
            values["ingress_security_rules"] = [{"protocol": "6", "source": "198.51.100.7/32"}]  # the live value
        entry = change(address, "delete")
        entry["change"]["before"] = values
        return entry

    drift = {"address": "module.network.oci_core_security_list.this", "change": {"actions": ["update"]}}
    changes = [doomed(address) for address in sorted(guard.ADDRESSES)]

    assert guard.evaluate(plan(changes, resource_drift=[drift]), destroy=True, expect=expect) == []
    # Drift on anything that is not ours is still refused.
    foreign = {"address": "oci_core_default_security_list.this[0]", "change": {"actions": ["update"]}}
    assert guard.evaluate(plan(changes, resource_drift=[foreign]), destroy=True, expect=expect)


def test_teardown_accepts_only_deletes_and_may_be_partial():
    assert guard.evaluate(plan(every("delete")), destroy=True) == []
    assert guard.evaluate(plan(every("delete")[:2]), destroy=True) == []
    assert guard.evaluate(plan(every("create")), destroy=True)
    assert guard.evaluate(plan(every("delete")))


def test_exit_codes_and_no_values_in_the_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    path = tmp_path / "plan.json"
    secret = "ocid1.instance.oc1.iad.must-not-be-printed"
    changes = [change(secret + " with spaces", "delete")]
    changes[0]["change"]["before"] = {"id": secret}
    path.write_text(json.dumps(plan(changes)), encoding="utf-8")
    assert guard.main([str(path)]) == 1
    path.write_text(json.dumps(plan(every("create"))), encoding="utf-8")
    assert guard.main([str(path)]) == 0
    path.write_text(json.dumps(plan(every("create"), complete=False)), encoding="utf-8")
    assert guard.main([str(path)]) == 2
    path.write_text("not json", encoding="utf-8")
    assert guard.main([str(path)]) == 2
    output = capsys.readouterr()
    assert secret not in output.out + output.err
