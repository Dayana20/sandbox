"""Build the terminal client for a GitHub Release.

Writes a wheel (pure Python, so the same file installs on macOS, Linux and Windows), the source archive, and
SHA256SUMS for both, into one folder that is uploaded to the release as it is:

    python scripts/build_cli_release.py dist/cli
    gh release upload hw3-m2-<version> dist/cli/*

It refuses to build when the package version and the version the client prints differ, so a release never ships a
client that reports another version.
"""

import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "clients" / "cli"


def versions() -> tuple[str, str]:
    package = re.search(r'^version = "([^"]+)"', (CLI / "pyproject.toml").read_text(encoding="utf-8"), re.M)
    client = re.search(r'^__version__ = "([^"]+)"', (CLI / "documentagent" / "__init__.py").read_text(encoding="utf-8"), re.M)
    if not package or not client:
        raise SystemExit("could not read the client's version")
    return package.group(1), client.group(1)


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "dist/cli").resolve()
    package, client = versions()
    if package != client:
        raise SystemExit(f"pyproject.toml says {package} but documentagent.__version__ says {client}")
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    subprocess.run(["uv", "build", "--quiet", "--out-dir", str(out), str(CLI)], check=True)
    (out / ".gitignore").unlink(missing_ok=True)
    built = sorted(p for p in out.iterdir() if p.name.startswith(f"documentagent-{package}"))
    if len(built) != 2:
        raise SystemExit(f"expected a wheel and a source archive, found {[p.name for p in built]}")
    lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in built]
    (out / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
