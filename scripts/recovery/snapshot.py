"""A deterministic snapshot of the disposable VM's release, containers, data and host, and its comparison.

Run on the disposable VM (it reads Docker, the release records and the database; it changes nothing):

    python3 snapshot.py snapshot <label> [--t0 <timestamp>]   print the snapshot as JSON
    python3 snapshot.py compare <baseline.json> <later.json>  print what differs in the invariants

Database comparisons do not use pg_dump (whose output differs between runs). For every table the rows that
existed at the baseline instant T0 (those created at or before it) are hashed as md5 over the sorted text of
each row, so a later run reproduces the same hash if and only if those rows are unchanged. Rows added after
T0 do not disturb it. The synthetic canary records (ids that start with "recovery-canary-") are hashed apart.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

STATE = Path.home() / "sandbox" / ".release-state"
CONTAINERS = ("document-storage-api", "document-storage-agent", "document-storage-db")
TIME_COLUMNS = ("created_at", "decided_at", "updated_at")
CANARY = "recovery-canary-"


def run(command: list[str], stdin: str | None = None) -> str:
    done = subprocess.run(command, input=stdin, capture_output=True, text=True, check=False, timeout=120)
    return done.stdout.strip()


def sql(statement: str) -> str:
    # RECOVERY_DB_CONTAINER points the same comparison at a restored scratch copy of the database instead of the live one.
    container = os.environ.get("RECOVERY_DB_CONTAINER", "document-storage-db")
    return run(["sudo", "docker", "exec", "-i", container, "sh", "-c",
                'psql -U "$POSTGRES_USER" -d "${POSTGRES_DB:-docstore}" -At -F "|" -f -'], statement)


def inspect(name: str, template: str) -> str:
    return run(["sudo", "docker", "inspect", "-f", template, name])


def database(t0: str) -> dict:
    tables = [t for t in sql("select tablename from pg_tables where schemaname='public' order by 1;").splitlines() if t]
    out: dict[str, dict] = {}
    for table in tables:
        if table == "alembic_version":
            continue
        columns = sql(f"select column_name from information_schema.columns where table_schema='public' and table_name='{table}';").split()
        stamp = next((c for c in TIME_COLUMNS if c in columns), None)
        if table == "workflow_steps":
            before = f"workflow_id in (select id from workflows where created_at <= '{t0}')"
            canary = f"workflow_id like '{CANARY}%'"
        elif stamp:
            before = f"{stamp} <= '{t0}'"
            canary = f"id like '{CANARY}%'" if "id" in columns and table not in ("audit_events", "tracked_events") else "false"
        else:
            before, canary = "true", "false"
        if table == "audit_events":
            canary = "action like 'recovery.canary%'"

        def digest(condition: str, table: str = table) -> dict:
            row = sql(f"select count(*), coalesce(md5(string_agg(t::text, chr(10) order by t::text)), '-') from {table} t where {condition};")
            count, _, hashed = row.partition("|")
            return {"rows": int(count or 0), "md5": hashed}

        out[table] = {"at_or_before_t0": digest(before), "canary": digest(canary), "rows_now": int(sql(f"select count(*) from {table};") or 0)}
    return {"revision": sql("select version_num from alembic_version;"), "tables": tables, "per_table": out}


def containers() -> dict:
    out: dict[str, dict] = {}
    for name in CONTAINERS:
        template = ("{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}|{{.RestartCount}}|{{.State.OOMKilled}}|"
                    "{{.State.StartedAt}}|{{.Image}}|{{.Config.Image}}|{{.HostConfig.Memory}}|{{.HostConfig.PidsLimit}}|"
                    "{{index .Config.Labels \"com.docker.compose.config-hash\"}}|{{.Id}}")
        fields = inspect(name, template).split("|")
        if len(fields) < 11:
            out[name] = {"state": "missing"}
            continue
        out[name] = {"state": fields[0], "health": fields[1], "restarts": int(fields[2]), "oom_killed": fields[3], "started_at": fields[4],
                     "image_id": fields[5], "image_reference": fields[6], "memory_limit": int(fields[7]), "pids_limit": int(fields[8]),
                     "compose_config_hash": fields[9][:16], "container_id": fields[10][:12]}
    return out


def release_records() -> dict:
    def load(name: str) -> dict:
        try:
            return json.loads((STATE / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    known, current, last = load("known-good.json"), load("current.json"), load("last-outcome.json")
    compat = known.get("compatibility") or {}
    # After a rollback the tool rewrites current.json as "restored_known_good" with the restored containers' new ids,
    # and known-good.json keeps its promotion-time record. The two must name the same release; they need not be equal.
    identity = ("git_commit_sha", "image_id", "image_digest", "image_reference", "compatibility")
    matches = all(known.get(key) == current.get(key) for key in identity) and current.get("status") in ("succeeded", "restored_known_good")
    history = sorted(p.name for p in (STATE / "history").iterdir()) if (STATE / "history").is_dir() else []
    return {
        "known_good": {key: known.get(key) for key in ("deployment_id", "git_commit_sha", "image_id", "image_digest", "status", "rehearsal", "rebaselined_by")},
        "current_is_known_good": current == known,
        "current_matches_known_good": matches,
        "current_status": current.get("status"),
        "last_outcome": {key: last.get(key) for key in ("deployment_id", "result", "rollback_result", "host_recovery", "external_recovery_verification")},
        "compatibility_id": compat.get("compatibility_id"),
        "fingerprints": {key: compat.get(key) for key in ("runtime_configuration_fingerprint", "agent_configuration_fingerprint", "compose_file_sha256")},
        "history": history,
    }


def host() -> dict:
    meminfo = {line.split(":")[0]: int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()}
    disk = run(["df", "-Pk", "/"]).splitlines()[-1].split()
    return {"mem_available_mib": meminfo["MemAvailable"] // 1024, "swap_used_mib": (meminfo["SwapTotal"] - meminfo["SwapFree"]) // 1024,
            "disk_free_gib": round(int(disk[3]) / 1048576, 1), "load1": float(Path("/proc/loadavg").read_text().split()[0])}


def snapshot(label: str, t0: str | None) -> dict:
    t0 = t0 or sql("select to_char(now() at time zone 'utc', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"');")
    return {"label": label, "taken_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "t0": t0,
            "release": release_records(), "containers": containers(), "database": database(t0), "host": host()}


# What must be the same after a recovery that does not change the release, and what must be the same after one that does.
def compare(before: dict, after: dict, release_changed: bool = False) -> list[str]:
    problems = []
    b, a = before["database"], after["database"]
    if b["revision"] != a["revision"]:
        problems.append(f"migration revision {b['revision']} -> {a['revision']}")
    if b["tables"] != a["tables"]:
        problems.append("the table set changed")
    for table, was in b["per_table"].items():
        now = a["per_table"].get(table)
        if now is None:
            problems.append(f"{table}: missing")
        elif now["at_or_before_t0"] != was["at_or_before_t0"]:
            problems.append(f"{table}: the rows that existed at the baseline changed ({was['at_or_before_t0']['rows']} -> {now['at_or_before_t0']['rows']} rows, hash differs: {was['at_or_before_t0']['md5'] != now['at_or_before_t0']['md5']})")
        if now is not None and now["canary"] != was["canary"]:
            problems.append(f"{table}: the canary records changed")
    for name, was in before["containers"].items():
        now = after["containers"].get(name, {})
        if now.get("state") != "running" or now.get("health") not in ("healthy", "none"):
            problems.append(f"{name}: not running and healthy ({now.get('state')}, {now.get('health')})")
        if (now.get("memory_limit"), now.get("pids_limit")) != (was.get("memory_limit"), was.get("pids_limit")):
            problems.append(f"{name}: resource limits changed")
        if not release_changed and name != "document-storage-db" and now.get("image_id") != was.get("image_id"):
            problems.append(f"{name}: image {was.get('image_id', '')[:19]} -> {now.get('image_id', '')[:19]}")
    if not after["release"]["current_matches_known_good"]:
        problems.append("the current record does not name the known-good release")
    if not release_changed and before["release"]["compatibility_id"] != after["release"]["compatibility_id"]:
        problems.append("the compatibility identity changed")
    return problems


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "snapshot":
        t0 = sys.argv[sys.argv.index("--t0") + 1] if "--t0" in sys.argv else None
        print(json.dumps(snapshot(sys.argv[2], t0), indent=1))
        return 0
    if len(sys.argv) >= 4 and sys.argv[1] == "compare":
        problems = compare(json.loads(Path(sys.argv[2]).read_text()), json.loads(Path(sys.argv[3]).read_text()), "--release-changed" in sys.argv)
        print("\n".join(problems) if problems else "IDENTICAL: the invariants hold")
        return 1 if problems else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
