"""Fail closed unless installed partner packages match the reviewed releases."""

from __future__ import annotations

import argparse
import json
import subprocess
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path


# Annotated tags have two identities: the signed/reviewed tag object and the
# source commit pip records after peeling it. Retain both so neither can move
# unnoticed. Lightweight tags have the same object and source commit identity.
PARTNERS = {
    "cloud-storage-api": {
        "repository": "https://github.com/Dayana20/ospsd26-cloud-storage.git",
        "tag": "0.2.0",
        "requirement": "git+https://github.com/Dayana20/ospsd26-cloud-storage.git@0.2.0#subdirectory=src/cloud_storage_api",
        "reference_object": "8309ac4e8e10b57269a303dcb3dbd7fac2e896ea",
        "source_commit": "8309ac4e8e10b57269a303dcb3dbd7fac2e896ea",
    },
    "calendar-contract": {
        "repository": "https://github.com/Airbus-A330/OSPSD-Calendar.git",
        "tag": "v0.1.0",
        "requirement": "git+https://github.com/Airbus-A330/OSPSD-Calendar.git@v0.1.0",
        "reference_object": "d98635f43ab726a3708bc487ef9e23f3e801c272",
        "source_commit": "db73e6261a93b0c3cc6aa0a48c4687f742aacc9b",
    },
    "team5-calendar": {
        "repository": "https://github.com/juno-junhyuk-lee/OSPSD-Team-5.git",
        "tag": "team5-calendar-v0.1.0",
        "requirement": "git+https://github.com/juno-junhyuk-lee/OSPSD-Team-5.git@team5-calendar-v0.1.0#subdirectory=packages/team5-calendar",
        "reference_object": "73d91334d94adb97124ca6b6ec671a09e8a4667f",
        "source_commit": "a4da568621744584f54c076fb4db8311e3bb00d8",
    },
    "issue-tracker-contract": {
        "repository": "https://github.com/Tyler-Arciniaga/OSPSD-Team-4.git",
        "tag": "issue-tracker-contract-v1.1.0",
        "requirement": "git+https://github.com/Tyler-Arciniaga/OSPSD-Team-4.git@issue-tracker-contract-v1.1.0#subdirectory=contract",
        "reference_object": "83bb9f79b90e5684a33f53b915d00c2ca5f08ab0",
        "source_commit": "18fb7ae6f9c9cf5dbfed7208114d036a582ba54c",
    },
    "team-4-issue-tracker-trello": {
        "repository": "https://github.com/Tyler-Arciniaga/OSPSD-Team-4.git",
        "tag": "team-4-issue-tracker-trello-v1.0.0",
        "requirement": "git+https://github.com/Tyler-Arciniaga/OSPSD-Team-4.git@team-4-issue-tracker-trello-v1.0.0#subdirectory=team-4-trello-impl",
        "reference_object": "ce00648eeb6fccbbcd5bf85b90672db1c8b3c5af",
        "source_commit": "c88ce2fd287f2524ba09ad5d94faf3983fdac08d",
    },
}


def _reviewed_requirements(requirements_path: Path) -> list[str]:
    requirements = requirements_path.read_text(encoding="utf-8")
    errors: list[str] = []
    for name, expected in PARTNERS.items():
        declaration = f"{name} @ {expected['requirement']}"
        if declaration not in requirements.splitlines():
            errors.append(f"{name}: reviewed requirement declaration is missing")
    return errors


def verify_remote_references(requirements_path: Path) -> dict[str, str]:
    """Verify reviewed remote tag objects without importing installed packages."""
    errors = _reviewed_requirements(requirements_path)
    result: dict[str, str] = {}
    for name, expected in PARTNERS.items():
        remote = subprocess.run(
            [
                "git",
                "ls-remote",
                "--exit-code",
                expected["repository"],
                f"refs/tags/{expected['tag']}",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        reference_object = remote.stdout.split(maxsplit=1)[0] if remote.stdout else None
        if remote.returncode != 0 or reference_object != expected["reference_object"]:
            errors.append(
                f"{name}: remote reference object {reference_object!r} != "
                f"{expected['reference_object']}"
            )
            continue
        result[name] = reference_object

    if errors:
        raise RuntimeError("partner remote-reference verification failed: " + "; ".join(errors))
    return result


def verify(requirements_path: Path) -> dict[str, dict[str, str]]:
    """Verify installed package source commits after dependency installation."""
    errors = _reviewed_requirements(requirements_path)
    result: dict[str, dict[str, str]] = {}
    for name, expected in PARTNERS.items():
        try:
            direct_url_text = distribution(name).read_text("direct_url.json")
        except PackageNotFoundError:
            errors.append(f"{name}: package is not installed")
            continue
        if not direct_url_text:
            errors.append(f"{name}: direct_url.json is missing")
            continue
        direct_url = json.loads(direct_url_text)
        installed = direct_url.get("vcs_info", {}).get("commit_id")
        if installed != expected["source_commit"]:
            errors.append(
                f"{name}: installed source {installed!r} != {expected['source_commit']}"
            )
            continue
        result[name] = {
            "reference_object": expected["reference_object"],
            "source_commit": installed,
        }

    if errors:
        raise RuntimeError("partner provenance verification failed: " + "; ".join(errors))
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requirements", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--remote-only", action="store_true")
    args = parser.parse_args()
    if args.output and args.remote_only:
        parser.error("--output is only supported for installed provenance")
    result = (
        verify_remote_references(args.requirements)
        if args.remote_only
        else verify(args.requirements)
    )
    rendered = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")


if __name__ == "__main__":
    main()
