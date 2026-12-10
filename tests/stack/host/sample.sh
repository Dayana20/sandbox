#!/bin/sh
# Once a second until /tmp/stop-sampling: the host's memory and swap (cgroup v2,
# the 952 MiB cap), and each container's own usage.
out=${1:?output file}
rm -f /tmp/stop-sampling
while [ ! -e /tmp/stop-sampling ]; do
  anon=$(awk '$1=="anon"{print $2}' /sys/fs/cgroup/memory.stat)
  echo "host $(cat /sys/fs/cgroup/memory.current) $(cat /sys/fs/cgroup/memory.swap.current) $anon"
  docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' 2>/dev/null
  sleep 1
done > "$out"
