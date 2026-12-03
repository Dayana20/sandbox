#!/bin/bash
# Experiment 4b: the rehearsal registry becomes unavailable DURING a release that then fails and must roll back.
# Starts the registry, deploys <bundle> (a release that fails after replacement), and stops the registry the moment the
# durable state reaches "replacement_started". The rollback therefore runs with no registry; it must use the verified
# local image of the known-good release. Afterwards the registry is left stopped, as it was found.
#   registry_drops.sh <bundle> <deployment id>
. "$(dirname "$0")/common.sh"
bundle=${1:?bundle} id=${2:?deployment id}
safe_to_continue || exit 5
sudo docker start rehearsal-registry > /dev/null; sleep 4
[ "$(code http://127.0.0.1:5000/v2/)" = 200 ] || { echo "the registry did not come up" >&2; exit 3; }
H=$STATE/history/$id/transitions
mark s4b-deploy-start
( READINESS_TIMEOUT=90 release deploy "$bundle" "$id" > "$RES/s4b-deploy.txt" 2>&1; echo "exit=$?" >> "$RES/s4b-deploy.txt" ) &
for _ in $(seq 1 240); do grep -qs replacement_started "$H"/*.json 2>/dev/null && break; sleep 0.25; done
sudo docker stop rehearsal-registry > /dev/null; mark s4b-registry-stopped
echo "registry stopped $(date -u +%T): $(curl -s -m 3 http://127.0.0.1:5000/v2/ > /dev/null && echo STILL-ANSWERING || echo unreachable)"
wait
mark s4b-deploy-end
cat "$RES/s4b-deploy.txt" | tail -2 | cut -c1-250
