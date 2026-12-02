"""The short M2 operator sheet must retain every release and safety gate."""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SHEET = ROOT / "docs" / "HW3-M2-CRITICAL-PATH.md"


def text() -> str:
    return " ".join(SHEET.read_text(encoding="utf-8").split())


def test_critical_path_keeps_every_release_gate_and_live_validation_family():
    sheet = text()

    for gate in range(1, 11):
        assert f"G{gate}" in sheet
    for required in (
        "AUTH-01,03,04,05,06,08,10,11,12",
        "PROV-00",
        "PROV-08",
        "ISO-01..05",
        "ISO-07",
        "AGT-01,08",
        "OBS-01,02",
        "OBS-03,07",
        "OBS-04",
        "OBS-05",
        "OBS-08",
    ):
        assert required in sheet


def test_critical_path_keeps_security_approval_identity_and_recovery_boundaries():
    sheet = text()

    for required in (
        "automatic no-go and security stop",
        "ghcr-publishing",
        "oci-m2-digest-deployment",
        "tip must equal `RELEASE_SHA`",
        "image id equals the manifest",
        "401, 403, 403, 401",
        "`host_verified_pending_external_checks`",
        "`rollback_succeeded`",
        "same compatibility id",
        "Never delete `reservation.json`",
        "Never downgrade it",
        "off-host database restore",
    ):
        assert required in sheet


def test_companion_docs_link_to_the_short_command_sheet():
    for name in ("HW3-M2-FINAL-EXECUTION-RUNBOOK.md", "HW3-M2-FINAL-RELEASE-CHECKLIST.md"):
        assert "HW3-M2-CRITICAL-PATH.md" in (ROOT / "docs" / name).read_text(encoding="utf-8")


def test_critical_path_local_links_and_section_anchors_exist():
    source = SHEET.read_text(encoding="utf-8")

    for reference in re.findall(r"\]\(([^)]+)\)", source):
        target, _, anchor = reference.partition("#")
        if "://" in target:
            continue
        document = (SHEET.parent / target).resolve() if target else SHEET
        assert document.is_file(), reference
        if not anchor:
            continue
        headings = []
        for line in document.read_text(encoding="utf-8").splitlines():
            if line.startswith("#"):
                heading = line.lstrip("#").strip().lower()
                heading = re.sub(r"[^\w\s-]", "", heading)
                headings.append(re.sub(r"[\s-]+", "-", heading).strip("-"))
        assert anchor in headings, reference


def test_independent_submission_docs_are_complete_and_use_release_tool_contracts():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    brief = (ROOT / "docs" / "PRODUCT-BRIEF.md").read_text(encoding="utf-8")
    onboarding = ROOT / "docs" / "STAFF-ONBOARDING.md"
    observability = (ROOT / "docs" / "OBSERVABILITY.md").read_text(encoding="utf-8")
    database = (ROOT / "docs" / "HW3-M2-DATABASE.md").read_text(encoding="utf-8")

    assert onboarding.is_file()
    assert "docs/STAFF-ONBOARDING.md" in readme
    assert "TO FILL" not in brief
    assert "DOCSTORE_RELEASE" in observability
    assert "never add `RELEASE` to `.env` or `agent.env`" in observability
    assert "COMPOSE_FILE=compose.data.yaml DOCSTORE_IMAGE=<immutable-release-reference>" in database
