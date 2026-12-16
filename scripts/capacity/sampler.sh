#!/bin/bash
# Phase 2 capacity sampler. Reads /proc and cgroup files only, once a second;
# PostgreSQL connections every 5 s. Run as root on the DISPOSABLE VM.
#   sampler.sh OUTFILE        stops when /tmp/lt/stop-sampling exists
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
out=${1:?output file}
names="document-storage-api document-storage-agent document-storage-db"
declare -A dir
resolve() {
  for n in $names; do
    id=$(docker inspect -f '{{.Id}}' "$n" 2>/dev/null) || continue
    dir[$n]=/sys/fs/cgroup/system.slice/docker-$id.scope
  done
}
nic=$(ip -o route get 1.1.1.1 2>/dev/null | sed -n 's/.* dev \([^ ]*\).*/\1/p')
resolve; tick=0
while [ ! -e /tmp/lt/stop-sampling ]; do
  t=$(date +%s.%N)
  awk -v t="$t" -v nic="${nic:-ens3}:" '
    FILENAME=="/proc/meminfo" { if($1=="MemAvailable:")a=$2; if($1=="SwapTotal:")st=$2; if($1=="SwapFree:")sf=$2; if($1=="MemTotal:")mt=$2 }
    FILENAME=="/proc/stat" && $1=="cpu" { user=$2; nice=$3; sys=$4; idle=$5; iow=$6; irq=$7; sirq=$8; steal=$9 }
    FILENAME=="/proc/loadavg" { l1=$1 }
    FILENAME=="/proc/net/dev" && $1==nic { rx=$2; tx=$10 }
    END { printf "host %s %d %d %d %s %d %d %d %d %d %d %d %d %d\n", t, a, st-sf, mt, l1, user+nice, sys+irq+sirq, idle, iow, steal, rx, tx, 0, 0 }
  ' /proc/meminfo /proc/stat /proc/loadavg /proc/net/dev
  for n in "${!dir[@]}"; do
    d=${dir[$n]}
    [ -r "$d/memory.current" ] || { resolve; continue; }
    anon=$(awk '$1=="anon"{print $2}' "$d/memory.stat")
    cpu=$(awk '$1=="usage_usec"{print $2}' "$d/cpu.stat")
    oom=$(awk '$1=="oom_kill"{print $2}' "$d/memory.events")
    echo "ctr $t $n $(cat "$d/memory.current") $anon $(cat "$d/memory.swap.current" 2>/dev/null || echo 0) $cpu $(cat "$d/pids.current") ${oom:-0} $(cat "$d/memory.max")"
  done
  echo "disk $t $(df -Pk / | awk 'NR==2{print $3, $4}')"
  echo "psi $t $(awk -F'[= ]' '$1=="some"{print $3}' /proc/pressure/cpu) $(awk -F'[= ]' '$1=="some"{print $3}' /proc/pressure/memory) $(awk -F'[= ]' '$1=="full"{print $3}' /proc/pressure/memory) $(awk -F'[= ]' '$1=="some"{print $3}' /proc/pressure/io)"
  # Nginx (a throwaway one during upload tests) and the load generator: resident KiB and CPU ticks, summed
  for who in nginx load_test; do
    pids=$(pgrep -f "$who" 2>/dev/null | tr '
' ' ')
    r=0; c=0
    for pid in $pids; do
      [ -r /proc/$pid/stat ] || continue
      r=$((r + $(awk '/^VmRSS:/{print $2}' /proc/$pid/status 2>/dev/null || echo 0)))
      c=$((c + $(awk '{print $14+$15}' /proc/$pid/stat 2>/dev/null || echo 0)))
    done
    echo "proc $t $who $r $c"
  done
  if [ $((tick % 5)) -eq 0 ]; then
    pg=$(docker exec document-storage-db sh -c 'psql -U "$POSTGRES_USER" -d docstore -At -F" " -c "select count(*), count(*) filter (where state=\$\$active\$\$), count(*) filter (where state=\$\$idle\$\$), count(*) filter (where state=\$\$idle in transaction\$\$), count(*) filter (where wait_event_type=\$\$Lock\$\$), (select setting from pg_settings where name=\$\$max_connections\$\$) from pg_stat_activity where backend_type=\$\$client backend\$\$"' 2>/dev/null)
    [ -n "$pg" ] && echo "pg $t $pg"
  fi
  tick=$((tick+1)); sleep 1
done >> "$out"
