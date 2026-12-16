"""Behaviour of the production plan checker, using synthetic Terraform JSON."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.terraform_helpers import SCRIPT, check_plan

SECRET = "ssh-ed25519 AAAA-synthetic-value-that-must-never-be-printed"
ADDRESSES = [
    "oci_core_vcn.this",
    "oci_core_internet_gateway.this",
    "oci_core_default_route_table.this",
    "oci_core_default_security_list.this[0]",
    "oci_core_subnet.public",
    "oci_core_instance.api",
]


def change(address: str, actions: list[str] | None = None) -> dict[str, Any]:
    values = {"display_name": "x", "metadata": {"ssh_authorized_keys": SECRET}}
    return {
        "address": address,
        "mode": "managed",
        "provider_name": "registry.terraform.io/oracle/oci",
        "change": {
            "actions": actions or ["no-op"],
            "before": values,
            "after": copy.deepcopy(values),
            "after_unknown": {"metadata": {}},
        },
    }


def plan() -> dict[str, Any]:
    return {
        "format_version": "1.2",
        "terraform_version": "1.17.2",
        "planned_values": {},
        "configuration": {},
        "errored": False,
        "complete": True,
        "resource_changes": [change(address) for address in ADDRESSES],
        "checks": [{"status": "pass"}],
        "output_changes": {"public_ip": {"actions": ["create"], "after": "203.0.113.10"}},
    }


def instance(document: dict[str, Any]) -> dict[str, Any]:
    return document["resource_changes"][-1]


def test_a_plan_with_no_infrastructure_change_is_accepted():
    assert check_plan.evaluate(plan()) == []


def test_the_non_default_security_list_variant_is_accepted():
    document = plan()
    document["resource_changes"][3] = change("oci_core_security_list.this[0]")
    assert check_plan.evaluate(document) == []


@pytest.mark.parametrize(
    ("actions", "reason"),
    [
        (["create"], "create is not allowed"),
        (["delete"], "delete is not allowed"),
        (["update"], "update is not allowed"),
        (["delete", "create"], "replace is not allowed"),
        (["create", "delete"], "replace is not allowed"),
        (["forget"], "forget is not allowed"),
        (["read"], "read is not allowed"),
        (["no-op", "update"], "no-op+update is not allowed"),
        (["rotate"], "unknown action"),
    ],
)
def test_every_other_action_is_rejected(actions: list[str], reason: str):
    document = plan()
    instance(document)["change"]["actions"] = actions
    assert f"oci_core_instance.api: {reason}" in check_plan.evaluate(document)


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (lambda c: c["change"].update(after={"display_name": "y"}), "values differ"),
        (lambda c: c["change"].update(before=None, after=None), "values differ"),
        (lambda c: c["change"].update(after_unknown={"a": [{"b": True}]}), "unknown until apply"),
        (lambda c: c["change"].update(replace_paths=[["shape"]]), "replacement paths"),
        (lambda c: c["change"].update(importing={"id": SECRET}), "still being imported"),
        (lambda c: c.update(deposed="abc123"), "deposed"),
        (lambda c: c.update(previous_address="oci_core_instance.old"), "moves state"),
        (lambda c: c.update(mode="data"), "unexpected mode"),
        (lambda c: c.update(provider_name="registry.terraform.io/other/oci"), "provider"),
    ],
)
def test_a_no_op_with_anything_else_attached_is_rejected(mutate, reason: str):
    document = plan()
    mutate(instance(document))
    problems = check_plan.evaluate(document)
    assert any(reason in problem for problem in problems), problems


def test_an_import_preview_needs_the_explicit_flag_and_still_no_change():
    document = plan()
    instance(document)["change"]["importing"] = {"id": "ocid1.instance.synthetic"}
    assert check_plan.evaluate(document)
    assert check_plan.evaluate(document, allow_import=True) == []

    instance(document)["change"]["actions"] = ["update"]
    assert check_plan.evaluate(document, allow_import=True)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["resource_changes"].pop(),
        lambda d: d["resource_changes"].pop(3),
        lambda d: d["resource_changes"].append(change("oci_core_security_list.this[0]")),
        lambda d: d["resource_changes"].append(change("oci_core_instance.api")),
        lambda d: d["resource_changes"].append(change("oci_core_instance.second")),
        lambda d: d.update(resource_drift=[change("oci_core_vcn.this", ["update"])]),
        lambda d: d.update(deferred_changes=[{"reason": "x"}]),
        lambda d: d.update(action_invocations=[{}]),
        lambda d: d.update(checks=[{"status": "fail"}]),
        lambda d: d.update(checks=[{"status": "unknown"}]),
    ],
    ids=[
        "missing-instance",
        "missing-security-list",
        "both-security-lists",
        "duplicate",
        "extra-resource",
        "drift",
        "deferred",
        "actions",
        "failed-check",
        "unknown-check",
    ],
)
def test_incomplete_or_suspicious_evidence_is_rejected(mutate):
    document = plan()
    mutate(document)
    assert check_plan.evaluate(document)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.pop("format_version"),
        lambda d: d.update(format_version="2.0"),
        lambda d: d.pop("terraform_version"),
        lambda d: d.pop("planned_values"),
        lambda d: d.pop("configuration"),
        lambda d: d.pop("errored"),
        lambda d: d.update(errored=True),
        lambda d: d.pop("complete"),
        lambda d: d.update(complete=False),
        lambda d: d.pop("resource_changes"),
        lambda d: d.update(resource_changes=[]),
        lambda d: d.update(resource_changes=["oops"]),
        lambda d: d["resource_changes"][0].pop("change"),
        lambda d: d["resource_changes"][0]["change"].pop("actions"),
        lambda d: d["resource_changes"][0]["change"].update(actions=[]),
        lambda d: d["resource_changes"][0]["change"].pop("before"),
        lambda d: d.update(resource_drift={}),
    ],
)
def test_malformed_plans_are_unusable_rather_than_accepted(mutate):
    document = plan()
    mutate(document)
    with pytest.raises(check_plan.EvidenceError):
        check_plan.evaluate(document)


def run(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args, str(path)], capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    ("content", "status"),
    [
        (json.dumps(plan()), 0),
        ("﻿" + json.dumps(plan()), 0),
        ("not json " + SECRET, 2),
        (json.dumps([SECRET]), 2),
        (json.dumps({"format_version": "1.0", "values": {"x": SECRET}}), 2),
        ("[" * 100_000, 2),
    ],
    ids=["accepted", "byte-order-mark", "not-json", "list", "state-output", "too-deep"],
)
def test_exit_status_and_no_value_is_echoed(tmp_path: Path, content: str, status: int):
    path = tmp_path / "plan.json"
    path.write_text(content, encoding="utf-8")
    result = run(path)
    assert result.returncode == status, result.stderr
    assert SECRET not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr


def test_a_rejection_names_addresses_and_actions_only(tmp_path: Path):
    document = plan()
    instance(document)["change"].update(actions=["update"], after={"metadata": SECRET})
    document["resource_changes"].append(change(f"x.{SECRET} \n::error::", ["create"]))
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    result = run(path)
    assert result.returncode == 1
    assert "oci_core_instance.api: update is not allowed" in result.stderr
    assert "<unprintable>" in result.stderr
    assert SECRET not in result.stdout + result.stderr
    assert "::error::" not in result.stdout + result.stderr


def test_a_missing_file_is_unusable(tmp_path: Path):
    assert run(tmp_path / "absent.json").returncode == 2
