"""The durable timeline of a deployment, from the release state's own records (run on the disposable VM).

    python3 timeline.py <deployment id>

Every state transition of a deployment is written as its own record before the reservation advances; the file
name starts with the time in nanoseconds. Durations are taken from these, not from a clock of the experiment.
Prints JSON: the transitions in order with seconds since the first, and the final outcome records.
"""

import json
import sys
from pathlib import Path

STATE = Path.home() / "sandbox" / ".release-state"


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    folder = STATE / "history" / sys.argv[1]
    if not folder.is_dir():
        print(json.dumps({"deployment": sys.argv[1], "error": "no history for this deployment"}))
        return 1
    transitions = []
    for path in sorted((folder / "transitions").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        transitions.append({"at_ns": int(path.name.split("-")[0]), "component": record.get("component"), "from": record.get("from"),
                            "to": record.get("to"), "recorded_at": record.get("recorded_at")})
    first = transitions[0]["at_ns"] if transitions else 0
    for item in transitions:
        item["seconds_since_first"] = round((item["at_ns"] - first) / 1e9, 3)
    outcome = {}
    for name in ("rollback.json", "candidate-outcome.json", "attempt.json"):
        path = folder / name
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            outcome[name] = {k: data.get(k) for k in ("status", "phase", "result", "failure_kind", "host_recovery", "external_recovery_verification",
                                                      "rollback_result", "reason", "started_at", "updated_at") if k in data}
    print(json.dumps({"deployment": sys.argv[1], "transitions": transitions, "records": outcome, "files": sorted(p.name for p in folder.iterdir())}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
