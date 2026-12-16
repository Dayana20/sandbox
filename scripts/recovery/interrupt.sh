#!/bin/bash
# Experiment 3: an interrupted deployment. Deploys <bundle> as a candidate and kills the deployment process with SIGKILL a
# few seconds after the durable state reaches "replacement_started" (the old containers are gone, the candidate is being
# created): what SSH loss or a cancelled runner does. It then records what the host claims and tries a second deployment.
# It does NOT recover; recovery is a separate, documented step (deploy_release recover).
#   interrupt.sh <bundle> <deployment id> <blocked-attempt bundle> <blocked-attempt id>
. "$(dirname "$0")/common.sh"
bundle=${1:?bundle} id=${2:?deployment id} other=${3:?bundle for the blocked attempt} other_id=${4:?id for the blocked attempt}
safe_to_continue || exit 5
H=$STATE/history/$id/transitions
mark s3-deploy-start
( release deploy "$bundle" "$id" > "$RES/s3-deploy.txt" 2>&1; echo "exit=$?" >> "$RES/s3-deploy.txt" ) &
for _ in $(seq 1 120); do
  ls "$H" 2>/dev/null | head -n 20 | while read -r f; do python3 -c "import json,sys;print(json.load(open('$H/$f'))['to'])"; done | grep -q replacement_started && break
  sleep 0.5
done
sleep "${KILL_AFTER:-4}"
pkill -9 -f "scripts.deploy_release deploy" ; mark s3-killed
wait 2>/dev/null
echo "== killed at $(date -u +%T); what the host says now"
for f in $(ls "$H"); do python3 -c "import json;d=json.load(open('$H/$f'));print('  transition:',d['to'],d['recorded_at'])"; done
python3 - <<PY
import json
from pathlib import Path
s = Path("$STATE")
print("  files:", sorted(p.name for p in s.iterdir()))
kg = json.load(open(s / "known-good.json")); print("  known-good:", kg["deployment_id"], kg["git_commit_sha"][:12], kg["image_id"][:19])
lo = json.load(open(s / "last-outcome.json")); print("  last outcome:", lo.get("deployment_id"), lo.get("result"))
try:
    r = json.load(open(s / "reservation.json")); print("  reservation:", {k: r.get(k) for k in ("deployment_id", "state", "phase", "status")})
except OSError as e:
    print("  reservation: none:", e)
PY
echo "  containers: $(sudo docker ps -a --format '{{.Names}}={{.Status}}' | grep document-storage | tr '\n' ' ')"
echo "  running images: $(for c in document-storage-api document-storage-agent; do sudo docker inspect -f '{{.Image}}' $c 2>/dev/null | cut -c1-19; done | tr '\n' ' ')"
echo "  lock process still running: $(pgrep -fc 'scripts.deploy_release')"
echo "== a second deployment while the reservation is unresolved"
READINESS_TIMEOUT=30 release deploy "$other" "$other_id" 2>&1 | tail -3 | cut -c1-300; echo "  exit=$?"
