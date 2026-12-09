"""The package version and the version the client prints are the same, so a release reports what it is."""

import re
from pathlib import Path

from documentagent import __version__


def test_the_package_and_the_client_report_the_same_version() -> None:
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version = "([^"]+)"', pyproject, re.M)

    assert match is not None and match.group(1) == __version__
