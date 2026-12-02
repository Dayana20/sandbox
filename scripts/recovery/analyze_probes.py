"""Outage windows for one experiment, from the laptop's external probe and the VM's loopback probe.

    python scripts/recovery/analyze_probes.py <external file> <vm probe file> <from epoch> <to epoch>

Prints JSON: the gateway as a caller sees it (GET /health through TLS) and, on the VM, the liveness and readiness of
the API and the agent. The window is in seconds since the epoch (the marks file of the experiment).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import downtime  # type: ignore[import-not-found]  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__)
        return 2
    external = Path(argv[0]).read_text(encoding="utf-8").splitlines()
    vm = Path(argv[1]).read_text(encoding="utf-8").splitlines()
    window = (float(argv[2]), float(argv[3]))
    result = {"window_seconds": round(window[1] - window[0], 1),
              "external_gateway_health": downtime.summarize(downtime.parse(external), window)}
    for column in downtime.VM_COLUMNS:
        result[f"vm_{column}"] = downtime.summarize(downtime.parse_vm(vm, column), window)
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
