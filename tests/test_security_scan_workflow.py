"""Checks on the Semgrep job in ci.yml and on how every workflow pins its actions.

The scan only protects the branch while it runs every pull request, pins its rules and
fails on a finding, so a change to any of those should fail here first.
"""

import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOWS = Path(__file__).parent.parent / ".github" / "workflows"
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")


def _scan_job() -> dict:
    ci = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
    return ci["jobs"]["security-scan"]


def test_every_action_is_pinned_to_a_full_commit():
    loose = []
    for workflow in sorted(WORKFLOWS.glob("*.yml")):
        for line in workflow.read_text(encoding="utf-8").splitlines():
            match = re.match(r"\s*(?:-\s+)?uses:\s*([^\s#]+)", line)
            if match and not match.group(1).startswith("./"):
                ref = match.group(1).rpartition("@")[2]
                if not FULL_SHA.match(ref):
                    loose.append(f"{workflow.name}: {match.group(1)}")
    assert loose == []


def test_the_rules_and_semgrep_are_pinned():
    steps = _scan_job()["steps"]
    rules = next(step for step in steps if step.get("with", {}).get("repository") == "semgrep/semgrep-rules")
    assert FULL_SHA.match(rules["with"]["ref"])
    install = next(step for step in steps if step.get("name") == "Install Semgrep")
    assert re.search(r'"semgrep==\d+\.\d+\.\d+"', install["run"])


def test_both_scans_fail_on_a_finding_and_cover_the_code():
    scans = [step["run"] for step in _scan_job()["steps"] if step.get("name", "").startswith("Scan")]
    assert len(scans) == 2
    assert all("--error" in run for run in scans)
    product, operator = scans
    for path in ("app", "services", "clients", ".github"):
        assert path in product.split()
    for path in ("scripts", "infra"):
        assert path in operator.split()
    # The product code is scanned with every rule; only the operator scripts skip any.
    assert "--exclude-rule" not in product
    assert operator.count("--exclude-rule") == 4
