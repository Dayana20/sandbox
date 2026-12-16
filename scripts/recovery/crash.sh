#!/bin/bash
# Experiments 5a and 5b: a process crash. Kills the container's main process with SIGKILL from the host (what an
# out-of-memory kill or a fault does: no signal handling, no Docker "stop"), so recovery is Docker's restart policy alone.
#   crash.sh <api|agent> <label>
. "$(dirname "$0")/common.sh"
which=${1:?api or agent} label=${2:?label}
case "$which" in api) name=document-storage-api; port=8000;; agent) name=document-storage-agent; port=8001;; *) exit 2;; esac
safe_to_continue || exit 5
info() { sudo docker inspect -f 'restarts={{.RestartCount}} started={{.State.StartedAt}} health={{if .State.Health}}{{.State.Health.Status}}{{end}} pid={{.State.Pid}} oom={{.State.OOMKilled}} exit={{.State.ExitCode}}' "$name"; }
echo "before: $(info)"
pid=$(sudo docker inspect -f '{{.State.Pid}}' "$name")
mark "$label-kill"; t0=$(date +%s.%N)
sudo kill -9 "$pid"
live=""; ready_at=""
for _ in $(seq 1 600); do
  now=$(date +%s.%N)
  [ -z "$live" ] && [ "$(code http://127.0.0.1:$port/health)" = 200 ] && live=$now
  if [ "$(code http://127.0.0.1:$port/health/ready)" = 200 ]; then ready_at=$now; break; fi
  sleep 0.2
done
mark "$label-ready"
echo "killed pid $pid at $t0"
[ -n "$live" ] && echo "liveness back after $(echo "$live - $t0" | bc) s"
[ -n "$ready_at" ] && echo "readiness back after $(echo "$ready_at - $t0" | bc) s" || echo "READINESS DID NOT RETURN within 120 s"
sleep 3; echo "after:  $(info)"
echo "container id unchanged: $(sudo docker inspect -f '{{.Id}}' "$name" | cut -c1-12); $(ready)"
