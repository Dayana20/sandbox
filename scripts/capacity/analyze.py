"""Per-window analysis of one capacity run: resources from the sampler, and upload memory, as JSON.

    python scripts/capacity/analyze.py <run directory with samples.txt and marks.txt>

Writes <run directory>/analysis.json. Reads files only.
"""

import collections
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import summarize as S  # type: ignore[import-not-found]  # noqa: E402

# Upload windows: the size, in MiB, of what was sent in them. Concurrent windows add up.
UPLOADS = {
    "up-50": 50, "up-100": 100, "up-150": 150, "up-150p1": 150, "up-c2": 300, "up-c3": 450,
    "up-mixed": 150, "up-mixed-10m": 10, "up-mixed-50m": 50,
    "ng-150p1": 150, "ng-150": 150, "ng-c2": 300,
}


def windows(marks_path: Path) -> dict[str, tuple[float, float]]:
    """name -> (start, end), from "<epoch> <name>-start" and "<epoch> <name>-end" lines.

    The first end after the start is used: a repeated step can leave an older end mark before it.
    """
    starts: dict[str, float] = {}
    ends: dict[str, list[float]] = collections.defaultdict(list)
    for line in marks_path.read_text(encoding="utf-8").splitlines():
        epoch, name = line.split()
        if name.endswith("-start"):
            starts[name[:-6]] = float(epoch)
        elif name.endswith("-end"):
            ends[name[:-4]].append(float(epoch))
    found = {}
    for name, start in starts.items():
        later = [end for end in ends.get(name, []) if end > start]
        if later:
            found[name] = (start, later[0])
    return found


def upload_memory(api_rows: list[tuple[float, ...]], wins: dict[str, tuple[float, float]]) -> dict[str, dict]:
    """The API container's memory during each upload window, against its level just before.

    Rows are (time, current, anon, swap, cpu_usec, pids, oom_kills, limit) in bytes. The peak is taken up to
    8 s after the window closes, because memory is released a little after the request returns.
    """
    result = {}
    for name, mib in UPLOADS.items():
        if name not in wins:
            continue
        start, end = wins[name]
        before = [row[2] for row in api_rows if start - 25 <= row[0] < start]
        during = [row for row in api_rows if start <= row[0] <= end + 8]
        if not before or not during:
            continue
        base, peak = statistics.median(before), max(row[2] for row in during)
        result[name] = {
            "upload_mib": mib,
            "api_anon_before_mib": round(base / S.MIB, 1),
            "api_anon_peak_mib": round(peak / S.MIB, 1),
            "rise_mib": round((peak - base) / S.MIB, 1),
            "amplification_x": round((peak - base) / S.MIB / mib, 2),
            "api_footprint_peak_mib": round(max(row[1] + row[3] for row in during) / S.MIB, 1),
            "api_limit_mib": round(during[-1][7] / S.MIB),
            "peak_pct_of_limit_anon": round(100 * peak / during[-1][7], 1),
        }
    return result


def main() -> None:
    run = Path(sys.argv[1])
    data = S.load(str(run / "samples.txt"))
    wins = windows(run / "marks.txt")
    out: dict[str, object] = {name: S.summarise(data, start, end) for name, (start, end) in wins.items()}
    out["_upload_memory"] = upload_memory(data[1]["document-storage-api"], wins)
    (run / "analysis.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"windows: {len(wins)}")


if __name__ == "__main__":
    main()
