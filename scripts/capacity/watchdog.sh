#!/bin/bash
# Safety watchdog for the Phase 2 workloads. Run as root, on the DISPOSABLE VM only.
#   watchdog.sh OUTDIR
# Aborts every load generator the moment a threshold is crossed, writes
# OUTDIR/ABORT with the reason, and keeps killing generators until ABORT is removed.
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
out=${1:?output dir}
MIN_AVAIL_KB=${MIN_AVAIL_KB:-131072}        # host MemAvailable below 128 MiB
MAX_SWAP_KB=${MAX_SWAP_KB:-1048576}         # swap in use above 1 GiB (of 2 GiB)
MAX_ANON_PCT=${MAX_ANON_PCT:-90}            # a container's anonymous memory above 90% of its limit
MIN_DISK_KB=${MIN_DISK_KB:-3145728}         # less than 3 GiB free on /
HEALTH_FAILS=${HEALTH_FAILS:-6}             # consecutive failed /health probes (about 12 s)
MAX_LAG_S=${MAX_LAG_S:-8}                   # this loop not running for 8 s: the host is stalled
DEADLINE=${DEADLINE:-0}                     # absolute epoch; 0 = none
names="document-storage-api document-storage-agent document-storage-db"
declare -A dir base_oom base_restarts
for n in $names; do
  id=$(docker inspect -f '{{.Id}}' "$n") || { echo "missing container $n" >&2; exit 1; }
  dir[$n]=/sys/fs/cgroup/system.slice/docker-$id.scope
  base_oom[$n]=$(awk '$1=="oom_kill"{print $2}' "${dir[$n]}/memory.events")
  base_restarts[$n]=$(docker inspect -f '{{.RestartCount}}' "$n")
done
kill_load() { pkill -f 'scripts.observability.load_test' 2>/dev/null; pkill -f 'curl .*127.0.0.1:800[01]' 2>/dev/null; pkill -f '/tmp/lt/upload' 2>/dev/null; true; }
abort() { echo "$(date -u +%FT%TZ) $1" >> "$out/ABORT"; kill_load; }
fails=0; last=$(date +%s); i=0
echo "watchdog armed $(date -u +%FT%TZ)" > "$out/watchdog.log"
while [ ! -e /tmp/lt/stop-sampling ]; do
  now=$(date +%s)
  [ $((now - last)) -gt "$MAX_LAG_S" ] && [ ! -e "$out/ABORT" ] && abort "watchdog loop stalled $((now - last)) s: host unresponsive"
  last=$now
  [ "$DEADLINE" -gt 0 ] && [ "$now" -gt "$DEADLINE" ] && [ ! -e "$out/ABORT" ] && abort "wall-clock deadline reached"
  if [ -e "$out/ABORT" ]; then kill_load; sleep 1; continue; fi
  read -r avail swapfree swaptotal < <(awk '$1=="MemAvailable:"{a=$2} $1=="SwapFree:"{f=$2} $1=="SwapTotal:"{t=$2} END{print a,f,t}' /proc/meminfo)
  [ "$avail" -lt "$MIN_AVAIL_KB" ] && abort "host MemAvailable ${avail} kB below ${MIN_AVAIL_KB} kB"
  [ $((swaptotal - swapfree)) -gt "$MAX_SWAP_KB" ] && abort "swap in use $((swaptotal - swapfree)) kB above ${MAX_SWAP_KB} kB"
  free_kb=$(df -Pk / | awk 'NR==2{print $4}'); [ "$free_kb" -lt "$MIN_DISK_KB" ] && abort "disk free ${free_kb} kB below ${MIN_DISK_KB} kB"
  for n in $names; do
    d=${dir[$n]}
    [ -r "$d/memory.events" ] || { abort "container $n cgroup vanished (restarted?)"; continue; }
    oom=$(awk '$1=="oom_kill"{print $2}' "$d/memory.events"); [ "$oom" -gt "${base_oom[$n]}" ] && abort "OOM kill in $n"
    max=$(cat "$d/memory.max"); anon=$(awk '$1=="anon"{print $2}' "$d/memory.stat")
    if [ "$max" != max ] && [ $((anon * 100 / max)) -ge "$MAX_ANON_PCT" ]; then abort "$n anonymous memory $((anon / 1048576)) MiB is $((anon * 100 / max))% of its limit"; fi
  done
  if [ $((i % 2)) -eq 0 ]; then
    if curl -s -m 2 -o /dev/null http://127.0.0.1:8000/health && curl -s -m 2 -o /dev/null http://127.0.0.1:8001/health; then fails=0; else fails=$((fails+1)); fi
    [ "$fails" -ge "$HEALTH_FAILS" ] && abort "API or agent /health failed $fails probes in a row"
  fi
  if [ $((i % 10)) -eq 0 ]; then
    for n in $names; do r=$(docker inspect -f '{{.RestartCount}}' "$n"); [ "$r" != "${base_restarts[$n]}" ] && abort "$n restart count changed"; done
  fi
  i=$((i+1)); sleep 1
done
echo "watchdog stopped $(date -u +%FT%TZ)" >> "$out/watchdog.log"
