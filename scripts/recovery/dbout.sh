#!/bin/bash
# Experiment 5b: PostgreSQL unavailable, by a reversible method. "stop" is a refused connection (the process is gone);
# "pause" freezes it, so connections hang until the API's own timeouts. The data volume is never touched. Bounded.
#   dbout.sh <stop|pause> <seconds, at most 90> <label>
. "$(dirname "$0")/common.sh"
how=${1:?stop or pause} secs=${2:?seconds} label=${3:?label}
[ "$secs" -le 90 ] || { echo "at most 90 s" >&2; exit 2; }
safe_to_continue || exit 5
db=document-storage-db
body() { curl -s -m 8 -w ' [http %{http_code}]' "$1" | cut -c1-200; }
echo "before: $(ready); db $(sudo docker inspect -f '{{.State.Status}} restarts={{.RestartCount}}' $db)"
mark "$label-down"
if [ "$how" = stop ]; then sudo docker stop -t 20 $db > /dev/null; else sudo docker pause $db > /dev/null; fi
echo "database $how at $(date -u +%T)"
sleep 8
echo "during (+8 s):  api live $(code http://127.0.0.1:8000/health)  api ready $(body http://127.0.0.1:8000/health/ready)"
echo "                agent live $(code http://127.0.0.1:8001/health)  agent ready $(body http://127.0.0.1:8001/health/ready)"
echo "                unauthenticated v1 request: $(body http://127.0.0.1:8000/v1/whoami)"
echo "                containers: $(sudo docker ps -a --format '{{.Names}}={{.Status}}' | grep -v registry | tr '\n' ' ')"
sleep $(( secs > 8 ? secs - 8 : 0 ))
t0=$(date +%s.%N); mark "$label-up"
if [ "$how" = stop ]; then sudo docker start $db > /dev/null; else sudo docker unpause $db > /dev/null; fi
for _ in $(seq 1 400); do
  if [ "$(code http://127.0.0.1:8000/health/ready)" = 200 ] && [ "$(code http://127.0.0.1:8001/health/ready)" = 200 ]; then break; fi
  sleep 0.25
done
echo "both services ready $(echo "$(date +%s.%N) - $t0" | bc) s after the database was started again"; mark "$label-recovered"
sleep 5
echo "after: $(ready); db $(sudo docker inspect -f '{{.State.Status}} health={{.State.Health.Status}} restarts={{.RestartCount}}' $db); api restarts $(sudo docker inspect -f '{{.RestartCount}}' document-storage-api), agent $(sudo docker inspect -f '{{.RestartCount}}' document-storage-agent)"
