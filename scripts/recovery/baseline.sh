#!/bin/bash
# Stage 1: the recovery baseline. Loads the synthetic canary records once, then records the release, the
# containers, the database (deterministic hashes, not pg_dump) and the host, into a folder that is then made
# read-only. It refuses to run twice, so no later experiment can overwrite it.
. "$(dirname "$0")/common.sh"
B=$REC/baseline
if [ -e "$B/baseline.json" ]; then echo "the baseline exists; refusing to replace it" >&2; exit 3; fi
mkdir -p "$B"
if [ "$(echo "select count(*) from users where id like 'recovery-canary-%';" | q)" = 0 ]; then
  q < "$REC/canaries.sql" > "$RES/canaries-load.txt" 2>&1 && echo "canary records loaded" || { echo "canary load failed"; cat "$RES/canaries-load.txt"; exit 4; }
else
  echo "canary records already present"
fi
sleep 2
python3 "$REC/snapshot.py" snapshot baseline > "$B/baseline.json"
{
  echo "== docker image store: $(sudo docker info -f '{{.Driver}}')"
  echo "== gateway locally: nginx $(systemctl is-active nginx); health $(code http://127.0.0.1:8000/health); $(ready)"
  echo "== cpu steal over 10 s"; head -1 /proc/stat; sleep 10; head -1 /proc/stat
} > "$B/context.txt"
( cd "$B" && sha256sum baseline.json context.txt > SHA256SUMS )
chmod 0444 "$B"/*; chmod 0555 "$B"
python3 - "$B/baseline.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
print("baseline t0:", d["t0"], "| revision", d["database"]["revision"], "| tables", len(d["database"]["tables"]))
for name, c in d["containers"].items():
    print(" ", name, c["state"], c["health"], "restarts", c["restarts"], c["image_id"][:19])
print("  known-good:", d["release"]["known_good"]["deployment_id"], str(d["release"]["known_good"]["git_commit_sha"])[:12], "| history", d["release"]["history"])
print("  canary rows:", {t: v["canary"]["rows"] for t, v in d["database"]["per_table"].items() if v["canary"]["rows"]})
print("  host:", d["host"])
PY
ls -l "$B"
