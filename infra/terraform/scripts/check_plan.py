#!/usr/bin/env python3
"""Reject any production Terraform plan that would change infrastructure.

Usage:
    terraform show -json production.tfplan | python check_plan.py -
    python check_plan.py [--allow-import] plan.json

Exit status: 0 no infrastructure change, 1 rejected, 2 unusable evidence.

Only addresses and action names are ever printed. Plan JSON holds identifiers,
addresses and metadata, so no value from it is echoed, including in errors.

This supplements human review. It cannot see whether the plan was made with
-refresh=false, what changes between planning and applying, or whether the
declared configuration is the one that should exist.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

MAX_PLAN_BYTES = 20 * 1024 * 1024
PROVIDER = "registry.terraform.io/oracle/oci"

REQUIRED_ADDRESSES = frozenset(
    {
        "oci_core_vcn.this",
        "oci_core_internet_gateway.this",
        "oci_core_default_route_table.this",
        "oci_core_subnet.public",
        "oci_core_instance.api",
    }
)
# Exactly one of these, depending on whether the list is the VCN default.
SECURITY_LIST_ADDRESSES = frozenset(
    {"oci_core_default_security_list.this[0]", "oci_core_security_list.this[0]"}
)
KNOWN_ADDRESSES = REQUIRED_ADDRESSES | SECURITY_LIST_ADDRESSES
SAFE_TEXT = re.compile(r"[A-Za-z0-9_.\[\]\-]{1,120}")
KNOWN_ACTIONS = frozenset({"no-op", "create", "read", "update", "delete", "forget"})


class EvidenceError(ValueError):
    """The input cannot be trusted as a complete plan. Messages hold no values."""


def safe(text: object) -> str:
    return text if isinstance(text, str) and SAFE_TEXT.fullmatch(text) else "<unprintable>"


def contains_true(value: Any) -> bool:
    if isinstance(value, dict):
        return any(contains_true(item) for item in value.values())
    if isinstance(value, list):
        return any(contains_true(item) for item in value)
    return value is True


def require_list(plan: dict[str, Any], key: str) -> list[Any]:
    value = plan.get(key, [])
    if not isinstance(value, list):
        raise EvidenceError(f"{key} is not a list")
    return value


def check_envelope(plan: Any) -> dict[str, Any]:
    if not isinstance(plan, dict):
        raise EvidenceError("the document is not a JSON object")
    version = plan.get("format_version")
    if not isinstance(version, str) or version.split(".")[0] != "1":
        raise EvidenceError("unsupported or missing format_version")
    if not isinstance(plan.get("terraform_version"), str):
        raise EvidenceError("missing terraform_version")
    if "planned_values" not in plan or "configuration" not in plan:
        raise EvidenceError("this is not plan output (state output is not accepted)")
    if plan.get("errored") is not False:
        raise EvidenceError("the plan errored or does not say that it did not")
    if plan.get("complete") is not True:
        raise EvidenceError("the plan is partial or does not say that it is complete")
    changes = plan.get("resource_changes")
    if not isinstance(changes, list) or not changes:
        raise EvidenceError("no resource_changes to judge")
    return plan


def check_change(entry: Any, *, allow_import: bool) -> tuple[str, list[str]]:
    """Return the resource address and every reason to reject this entry."""
    if not isinstance(entry, dict):
        raise EvidenceError("a resource change is not an object")
    address = entry.get("address")
    change = entry.get("change")
    if not isinstance(address, str) or not isinstance(change, dict):
        raise EvidenceError("a resource change has no address or change")
    actions = change.get("actions")
    if not isinstance(actions, list) or not actions or not all(isinstance(a, str) for a in actions):
        raise EvidenceError(f"{safe(address)} has no usable actions")

    reasons: list[str] = []
    if any(action not in KNOWN_ACTIONS for action in actions):
        reasons.append("unknown action")
    elif actions != ["no-op"]:
        label = "replace" if {"create", "delete"} <= set(actions) else "+".join(actions)
        reasons.append(f"{label} is not allowed")
    else:
        if "before" not in change or "after" not in change:
            raise EvidenceError(f"{safe(address)} lacks before/after evidence")
        if change["before"] is None or change["before"] != change["after"]:
            reasons.append("marked no-op but values differ")
        if contains_true(change.get("after_unknown", {})):
            reasons.append("has values unknown until apply")
    if address not in KNOWN_ADDRESSES:
        reasons.append("not a declared production resource")
    if entry.get("mode") != "managed" or entry.get("provider_name") != PROVIDER:
        reasons.append("unexpected mode or provider")
    if entry.get("deposed") is not None:
        reasons.append("has a deposed object")
    if entry.get("previous_address") not in (None, address):
        reasons.append("moves state to a new address")
    if change.get("replace_paths"):
        reasons.append("lists replacement paths")
    if change.get("importing") is not None and not allow_import:
        reasons.append("is still being imported (preview only with --allow-import)")
    return address, reasons


def evaluate(plan: Any, *, allow_import: bool = False) -> list[str]:
    """Return the reasons for rejection; an empty list means no change at all."""
    plan = check_envelope(plan)
    problems: list[str] = []
    seen: list[str] = []
    for entry in plan["resource_changes"]:
        address, reasons = check_change(entry, allow_import=allow_import)
        seen.append(address)
        problems.extend(f"{safe(address)}: {reason}" for reason in reasons)

    if len(seen) != len(set(seen)):
        problems.append("the same address appears more than once")
    for address in sorted(REQUIRED_ADDRESSES - set(seen)):
        problems.append(f"{address}: missing from the plan")
    if len(SECURITY_LIST_ADDRESSES & set(seen)) != 1:
        problems.append("exactly one security list resource must be in the plan")

    # Anything that changed outside Terraform needs a person to look first.
    for entry in require_list(plan, "resource_drift"):
        drifted = entry.get("address") if isinstance(entry, dict) else None
        problems.append(f"{safe(drifted)}: drift detected outside Terraform")
    for key in ("deferred_changes", "action_invocations"):
        if require_list(plan, key):
            problems.append(f"the plan has {key}")
    for check in require_list(plan, "checks"):
        if not isinstance(check, dict) or check.get("status") != "pass":
            problems.append("a configuration check did not pass")
    return problems


def load(source: str) -> Any:
    try:
        if source == "-":
            raw = sys.stdin.buffer.read(MAX_PLAN_BYTES + 1)
        else:
            with Path(source).open("rb") as handle:
                raw = handle.read(MAX_PLAN_BYTES + 1)
    except OSError:
        raise EvidenceError("the plan cannot be read") from None
    if len(raw) > MAX_PLAN_BYTES:
        raise EvidenceError("the plan is too large")
    try:
        # PowerShell redirection can add a byte-order mark.
        return json.loads(raw.decode("utf-8-sig"))
    except (UnicodeError, ValueError, RecursionError):
        raise EvidenceError("the plan is not valid UTF-8 JSON") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("plan", help="plan JSON file, or - for standard input")
    parser.add_argument(
        "--allow-import",
        action="store_true",
        help="accept pending imports that change nothing (import preview only)",
    )
    args = parser.parse_args(argv)
    try:
        problems = evaluate(load(args.plan), allow_import=args.allow_import)
    except EvidenceError as exc:
        print(f"UNUSABLE PLAN: {exc}", file=sys.stderr)
        return 2
    except Exception:  # never let a traceback quote plan values
        print("UNUSABLE PLAN: unexpected structure", file=sys.stderr)
        return 2
    if problems:
        print("REJECTED:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print("ACCEPTED: no infrastructure change. A person must still review the plan.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
