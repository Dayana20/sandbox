"""Summarize the memory sampled during tests/stack/host/run.sh.

    python3 memory.py <directory holding mem-*.txt>
"""

import re
import sys
from pathlib import Path

UNITS = {"B": 1 / 2**20, "KiB": 1 / 1024, "MiB": 1.0, "GiB": 1024.0}


def main(directory: str) -> None:
    for path in sorted(Path(directory).glob("mem-*.txt")):
        host, swap, anonymous = [], [], []
        containers: dict[str, list[float]] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[0] == "host":
                host.append(int(parts[1]) / 2**20)
                swap.append(int(parts[2]) / 2**20)
                anonymous.append(int(parts[3]) / 2**20)
            elif len(parts) >= 2:
                found = re.match(r"([\d.]+)(B|KiB|MiB|GiB)", parts[1])
                if found and parts[0].startswith("document-storage-") and "-run-" not in parts[0]:
                    containers.setdefault(parts[0], []).append(float(found[1]) * UNITS[found[2]])
        if not host:
            continue
        print(f"== {path.stem}: {len(host)} samples; host MiB max {max(host):.0f} of 952, "
              f"anonymous max {max(anonymous):.0f}, swap max {max(swap):.0f}")
        for name, values in sorted(containers.items()):
            print(f"   {name:26} median {sorted(values)[len(values) // 2]:6.1f}  max {max(values):6.1f}")


if __name__ == "__main__":
    main(sys.argv[1])
