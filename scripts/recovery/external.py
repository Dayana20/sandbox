"""What a caller outside the VM sees of the disposable gateway (run on the operator's machine).

    python scripts/recovery/external.py checks                    the deployed host as seen from outside
    python scripts/recovery/external.py probe <seconds> <file>    GET /health every 0.5 s, appended to <file>
    python scripts/recovery/external.py summary <file> [from to]  outage windows in a probe file

The address of the VM comes from the local disposable state (never printed, never written to a result file), the
gateway's certificate from the host itself. Every request is verified against that certificate (pinned_tls.py: its
signature, its validity, the address it names, TLS 1.2 or newer); nothing is ever sent without verification.
Refuses production's address. Every request is a read; the oversize probe announces a body and sends none of it.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DISPOSABLE = HERE.parent.parent / "infra" / "terraform" / "scripts" / "disposable"
sys.path[:0] = [str(HERE), str(DISPOSABLE), str(DISPOSABLE.parent), str(DISPOSABLE.parent / "adoption")]

import adoption_checks  # type: ignore[import-not-found]  # noqa: E402
import disposable_checks  # type: ignore[import-not-found]  # noqa: E402
import downtime  # type: ignore[import-not-found]  # noqa: E402
import pinned_tls  # type: ignore[import-not-found]  # noqa: E402

NAME = "m2-lab"


def target() -> tuple[str, str, dict[str, str]]:
    """The disposable VM's address and gateway certificate (base64), after checking it is not production."""
    settings = adoption_checks.load_settings(None)
    paths = disposable_checks.environment_paths(settings, NAME)
    address = disposable_checks.state_attributes(paths)["module.compute.oci_core_instance.this"]["public_ip"]
    disposable_checks.require(address != settings["public_ip"], "that is production's address; refusing")
    done = subprocess.run(
        ["ssh", "-i", paths["key"], "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
         "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={paths['known_hosts']}", f"ubuntu@{address}",
         "sudo base64 -w0 /etc/letsencrypt/live/docstore-ip/fullchain.pem; echo; hostname"],
        capture_output=True, text=True, check=False, timeout=60, stdin=subprocess.DEVNULL)
    lines = done.stdout.split("\n")
    disposable_checks.require(done.returncode == 0 and lines[1].startswith("dsam2lab"), "the target is not the disposable VM")
    return address, lines[0], paths


def checks() -> int:
    address, certificate, _ = target()
    report = disposable_checks.Report()
    disposable_checks.judge_gateway_from_outside(report, address, certificate)
    return report.finish()


def probe(seconds: float, out: Path, interval: float = 0.5) -> int:
    address, certificate, _ = target()
    context = pinned_tls.pinned_tls(certificate)
    if context is None:
        raise disposable_checks.ConfigError("the host published no usable certificate")
    end = time.time() + seconds
    with out.open("a", encoding="utf-8") as handle:
        while time.time() < end:
            began = time.time()
            status, _ = pinned_tls.get(address, context, "/health")
            handle.write(f"{began:.3f} {status or 0} {int((time.time() - began) * 1000)}\n")
            handle.flush()
            time.sleep(max(0.0, interval - (time.time() - began)))
    return 0


def summary(path: Path, window: tuple[float, float] | None) -> int:
    print(json.dumps(downtime.summarize(downtime.parse(path.read_text(encoding="utf-8").splitlines()), window), indent=1))
    return 0


def main(argv: list[str]) -> int:
    try:
        if argv[:1] == ["checks"]:
            return checks()
        if argv[:1] == ["probe"] and len(argv) == 3:
            return probe(float(argv[1]), Path(argv[2]))
        if argv[:1] == ["summary"] and len(argv) in (2, 4):
            return summary(Path(argv[1]), (float(argv[2]), float(argv[3])) if len(argv) == 4 else None)
    except disposable_checks.ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
