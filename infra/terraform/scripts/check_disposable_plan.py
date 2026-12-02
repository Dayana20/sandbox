#!/usr/bin/env python3
"""Reject a disposable-environment plan that could touch anything else.

Usage:
    terraform show -json create.tfplan  | python check_disposable_plan.py -
    terraform show -json destroy.tfplan | python check_disposable_plan.py --destroy -
    ... | python check_disposable_plan.py --expect expect.json -

With --expect, every resource must also have the expected identity (compartment,
name, tags) and, on creation, the expected size, image, SSH key and firewall
rules, and the plan must not mention any production identifier.

Exit status: 0 accepted, 1 rejected, 2 unusable evidence.

The state file is chosen by hand at `terraform init`. If it were production's,
the plan would propose destroying the production resources, because this
configuration does not declare them and `prevent_destroy` only protects
declared blocks. This check accepts only the disposable environment's own six
resource addresses, so such a plan is rejected.

Only addresses, action names and the names of failed checks are printed. It
supplements review: it cannot judge cost, and `terraform apply` does not run it.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_plan import PROVIDER, EvidenceError, check_envelope, load, require_list, safe  # noqa: E402

ADDRESSES = frozenset(
    {
        "module.network.oci_core_vcn.this",
        "module.network.oci_core_internet_gateway.this",
        "module.network.oci_core_route_table.this",
        "module.network.oci_core_security_list.this",
        "module.network.oci_core_subnet.this",
        "module.compute.oci_core_instance.this",
    }
)


PRODUCTION_CIDR = ipaddress.ip_network("10.0.0.0/16")
EXPECTED_KEYS = (
    "name", "compartment", "availability_domain", "image", "shape", "boot_volume_gbs",
    "ssh_source_cidr", "gateway_source_cidr", "ssh_public_key", "protected",
)


def strings(value: Any) -> Any:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def mentions_production(value: Any, protected: list[str]) -> bool:
    """Exact matches, and OCIDs anywhere inside a longer string."""
    exact = set(protected)
    ocids = [item for item in protected if item.startswith("ocid1.")]
    return any(text in exact or any(item in text for item in ocids) for text in strings(value))


def first(value: Any) -> dict[str, Any]:
    if isinstance(value, list):
        return value[0] if value and isinstance(value[0], dict) else {}
    return value if isinstance(value, dict) else {}


def identity(values: dict[str, Any], expect: dict[str, Any]) -> list[str]:
    """Is this resource ours? Used on planned values and on state."""
    prefix = f"dsa-{expect['name']}"
    tags = values.get("freeform_tags") or {}
    wrong = []
    if values.get("compartment_id") != expect["compartment"]:
        wrong.append("compartment")
    name = values.get("display_name")
    if not (isinstance(name, str) and (name == prefix or name.startswith(prefix + "-"))):
        wrong.append("name")
    if tags.get("environment") != expect["name"] or tags.get("managed_by") != "terraform":
        wrong.append("tags")
    if mentions_production(values, expect["protected"]):
        wrong.append("refers to production")
    return wrong


def ingress(rules: Any) -> list[tuple[Any, ...]]:
    found = []
    for rule in rules or []:
        tcp, icmp = first(rule.get("tcp_options")), first(rule.get("icmp_options"))
        ports = (tcp.get("min"), tcp.get("max")) if tcp else (icmp.get("type"), icmp.get("code")) if icmp else None
        found.append((rule.get("protocol"), rule.get("source"), ports, bool(rule.get("stateless"))))
    return sorted(found, key=str)


def configuration(address: str, after: dict[str, Any], expect: dict[str, Any]) -> list[str]:
    """What a created resource is allowed to look like."""
    wrong = []
    if address.endswith("oci_core_security_list.this"):
        ssh, web = expect["ssh_source_cidr"], expect["gateway_source_cidr"]
        wanted = [
            ("6", ssh, (22, 22), False), ("6", web, (80, 80), False), ("6", web, (443, 443), False),
            ("1", "0.0.0.0/0", (3, 4), False),
        ]
        if ingress(after.get("ingress_security_rules")) != sorted(wanted, key=str):
            wrong.append("ingress rules differ from the expected four")
        if not ssh.endswith("/32"):
            wrong.append("SSH source is not a single address")
    elif address.endswith("oci_core_vcn.this"):
        blocks = after.get("cidr_blocks") or []
        if not blocks or any(ipaddress.ip_network(block).overlaps(PRODUCTION_CIDR) for block in blocks):
            wrong.append("network range is missing or overlaps production")
    elif address.endswith("oci_core_instance.this"):
        source, nic = first(after.get("source_details")), first(after.get("create_vnic_details"))
        if after.get("shape") != expect["shape"]:
            wrong.append("shape")
        if after.get("availability_domain") != expect["availability_domain"]:
            wrong.append("availability domain")
        if source.get("source_id") != expect["image"]:
            wrong.append("image")
        if str(source.get("boot_volume_size_in_gbs")) != str(expect["boot_volume_gbs"]):
            wrong.append("boot volume size")
        if after.get("preserve_boot_volume") is not False:
            wrong.append("boot volume would survive teardown")
        if (after.get("metadata") or {}).get("ssh_authorized_keys") != expect["ssh_public_key"]:
            wrong.append("SSH keys are not exactly the disposable key")
        if nic.get("assign_public_ip") != "true" or nic.get("nsg_ids"):
            wrong.append("network interface")
    return wrong


def evaluate(plan: Any, *, destroy: bool = False, expect: dict[str, Any] | None = None) -> list[str]:
    """Return the reasons for rejection; an empty list means accepted."""
    plan = check_envelope(plan)
    # "no-op" lets a create be repeated after a partly failed apply.
    allowed = (["delete"],) if destroy else (["create"], ["no-op"])
    problems: list[str] = []
    seen: list[str] = []
    for entry in plan["resource_changes"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("address"), str):
            raise EvidenceError("a resource change has no address")
        address = entry["address"]
        change = entry.get("change")
        if not isinstance(change, dict) or not isinstance(change.get("actions"), list):
            raise EvidenceError(f"{safe(address)} has no usable actions")
        seen.append(address)
        if address not in ADDRESSES:
            problems.append(f"{safe(address)}: not a disposable environment resource")
        if change["actions"] not in allowed:
            problems.append(f"{safe(address)}: {'+'.join(safe(a) for a in change['actions'])} is not allowed")
        if entry.get("mode") != "managed" or entry.get("provider_name") != PROVIDER:
            problems.append(f"{safe(address)}: unexpected mode or provider")
        if change.get("importing") is not None:
            problems.append(f"{safe(address)}: imports an existing resource")
        if entry.get("previous_address") not in (None, address) or entry.get("deposed") is not None:
            problems.append(f"{safe(address)}: moved or deposed object")
        if expect is not None and address in ADDRESSES:
            values = change.get("before" if destroy else "after")
            if not isinstance(values, dict):
                raise EvidenceError(f"{safe(address)} has no values to verify")
            wrong = identity(values, expect)
            if not destroy:
                wrong += configuration(address, values, expect)
            problems.extend(f"{safe(address)}: {reason}" for reason in wrong)

    if len(seen) != len(set(seen)):
        problems.append("the same address appears more than once")
    # A destroy may cover a partly built environment; a create must be whole.
    if not destroy:
        for address in sorted(ADDRESSES - set(seen)):
            problems.append(f"{address}: missing from the plan")
    # Something else in the state would also show as drift.
    for entry in require_list(plan, "resource_drift"):
        drifted = entry.get("address") if isinstance(entry, dict) else None
        if drifted not in ADDRESSES:
            problems.append(f"{safe(drifted)}: unexpected resource in the state")
    for key in ("deferred_changes", "action_invocations"):
        if require_list(plan, key):
            problems.append(f"the plan has {key}")
    if expect is not None:
        parts = [plan.get(key) for key in ("resource_changes", "resource_drift", "planned_values", "prior_state")]
        if mentions_production(parts, expect["protected"]):
            problems.append("the plan refers to a production identifier")
    return problems


def load_expectation(path: str) -> dict[str, Any]:
    try:
        expect = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise EvidenceError("the expectation file cannot be read") from None
    if not isinstance(expect, dict) or any(not expect.get(key) for key in EXPECTED_KEYS):
        raise EvidenceError("the expectation file is incomplete")
    return expect


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("plan", help="plan JSON file, or - for standard input")
    parser.add_argument("--destroy", action="store_true", help="judge a teardown plan: deletes only")
    parser.add_argument("--expect", help="identity and configuration the resources must have (JSON)")
    args = parser.parse_args(argv)
    try:
        expect = load_expectation(args.expect) if args.expect else None
        problems = evaluate(load(args.plan), destroy=args.destroy, expect=expect)
    except EvidenceError as exc:
        print(f"UNUSABLE PLAN: {exc}", file=sys.stderr)
        return 2
    except Exception:  # never let a traceback quote plan values
        print("UNUSABLE PLAN: unexpected structure", file=sys.stderr)
        return 2
    if problems:
        print("REJECTED. Do not apply this plan:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    kind = "teardown" if args.destroy else "creation"
    print(f"ACCEPTED: {kind} of disposable resources only. A person must still review the plan.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
