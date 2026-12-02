#!/bin/bash
# Stage 2: a verified safety backup of the disposable database, with Shini's tools (scripts/db), before any fault.
# Backup: scripts/db/backup.sh (encrypted, checksummed). Verification: scripts/db/restore.sh restores it into a NEW
# scratch container on its own network, never the live database; this script then hashes that copy with the same
# logic as the baseline. This is a check of the backup's content, NOT a measurement of a database restoration
# time or data-loss window, and it does not replace the team's own restore exercise.
. "$(dirname "$0")/common.sh"
ref=$(head -n1 "$HOME/rehearsal/reference.txt")
key=$REC/backup-key.txt
cd "$SANDBOX" || exit 1
db() { sudo env COMPOSE_FILE=compose.data.yaml DOCSTORE_IMAGE="$ref" APP_COMMIT="$(git rev-parse --short HEAD)" DB_BACKUP_ENVIRONMENT=disposable "$@"; }
[ -s "$key" ] || db scripts/db/init_backup_keys.sh "$key" 2>&1 | tail -2
safe_to_continue || exit 5
id=${BACKUP_ID:-}
if [ -z "$id" ]; then
  mark backup-start
  db scripts/db/backup.sh > "$RES/backup-tool.txt" 2>&1
  mark backup-end
  tail -3 "$RES/backup-tool.txt"
  # The tool prints "backup_ok id=<id> ..."; its folder is root-only, so the id is read from its own output.
  id=$(sed -n 's/^backup_ok id=\([^ ]*\).*/\1/p' "$RES/backup-tool.txt" | tail -n1)
fi
[ -n "$id" ] || { echo "no backup produced"; exit 6; }
echo "backup id: $id"; sudo ls -l "backups/$id.dump.age" "backups/$id.manifest.json" | awk '{print $1, $5, $NF}'
safe_to_continue || exit 5
mark scratch-restore-start
db scripts/db/restore.sh "$id" "$key" > "$RES/scratch-restore.txt" 2>&1; echo "scratch restore exit $?"
mark scratch-restore-end
target=$(sed -n 's/^restore_target=\([^ ]*\).*/\1/p' "$RES/scratch-restore.txt" | tail -n1)
echo "scratch target: ${target:-none}"; tail -4 "$RES/scratch-restore.txt" | sed 's/password=[^ ]*/password=<hidden>/'
if [ -n "$target" ]; then
  t0=$(python3 -c "import json;print(json.load(open('$REC/baseline/baseline.json'))['t0'])")
  RECOVERY_DB_CONTAINER=$target python3 "$REC/snapshot.py" snapshot scratch-copy --t0 "$t0" > "$RES/scratch-copy.json" 2> "$RES/scratch-copy.err"
  python3 - "$REC/baseline/baseline.json" "$RES/scratch-copy.json" <<'PY'
import json, sys
b, s = (json.load(open(p)) for p in sys.argv[1:3])
bad = [t for t, v in b["database"]["per_table"].items() if s["database"]["per_table"].get(t, {}).get("at_or_before_t0") != v["at_or_before_t0"]
       or s["database"]["per_table"].get(t, {}).get("canary") != v["canary"]]
print("scratch copy revision:", s["database"]["revision"], "| tables:", len(s["database"]["tables"]))
print("SCRATCH COPY MATCHES THE BASELINE (every table's rows and the canaries)" if not bad and s["database"]["revision"] == b["database"]["revision"] else f"MISMATCH in {bad}")
PY
  db scripts/db/cleanup_restore.sh "$target" 2>&1 | tail -2
  echo "scratch containers left: $(sudo docker ps -a --format '{{.Names}}' | grep -c docstore-restore)"
fi
