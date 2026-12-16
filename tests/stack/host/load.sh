#!/usr/bin/env bash
# Annie's load test against the running verification stack, then the largest
# accepted upload (150 MiB) with a second one alongside it.
set -uo pipefail
cd /home/ubuntu/sandbox || exit 1
run() { echo "== $*"; timeout 600 python3 -m scripts.observability.load_test "$@" 2>&1 | grep -iE 'pass|fail|p95|tasks|requests|isolation|duplicate|saved|result' | head -14; }
run --scenario expected --duration 180
run --scenario burst
run --scenario overload
dd if=/dev/urandom of=/tmp/big.bin bs=1M count=150 status=none
echo "== one 150 MiB upload"
curl -s -o /dev/null -w 'HTTP %{http_code} in %{time_total}s\n' -F path=/load/big1.bin -F file=@/tmp/big.bin http://127.0.0.1:8000/files
docker stats --no-stream --format '{{.Name}} {{.MemUsage}}'
echo "== delete it, then two at once"
curl -s -o /dev/null -w 'delete HTTP %{http_code}\n' -X DELETE 'http://127.0.0.1:8000/files?path=/load/big1.bin'
for n in 2 3; do curl -s -o /dev/null -w "upload $n HTTP %{http_code} in %{time_total}s\n" -F path=/load/big$n.bin -F file=@/tmp/big.bin http://127.0.0.1:8000/files & done; wait
docker inspect -f '{{.Name}} restarts={{.RestartCount}} oom={{.State.OOMKilled}}' document-storage-api document-storage-agent document-storage-db
rm -f /tmp/big.bin
