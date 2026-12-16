# Stage 4a: synthetic uploads straight to the API on loopback (override stack, in-memory storage), watchdog armed.
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
set -u
. ~/capacity/common.sh
API=http://127.0.0.1:8000; U=$R/uploads.txt; cd /tmp/lt
# Sparse files: no disk writes by this script (writing 600 MB stalled the whole host for 10 s and tripped the watchdog).
# The server still spools and holds every byte it receives, which is what is measured.
rm -f rand150 f1 f10 f50 f100 f150 f150p1
for s in 1 10 50 100 150; do truncate -s ${s}M f$s; done
truncate -s 157286401 f150p1
ls -l f1 f10 f50 f100 f150 f150p1 | awk '{print $5, $NF}'
up() { curl -s --max-time 300 -o /tmp/lt/resp.$1 -w "%{http_code} %{time_total} %{size_upload}" -F "path=$2" -F "file=@$3" $API/files; }
del() { curl -s -o /dev/null -w "%{http_code}" -X DELETE "$API/files?path=$1"; }
note() { echo "$*" | tee -a $U; }
note "== sequential single uploads ($(date -u +%T))"
for s in 1 10 50 100 150 150p1; do
  [ -e $R/ABORT ] && { note "ABORT: $(cat $R/ABORT)"; exit 0; }
  label=up-$s; path=/load/$s.bin; mark $label-start
  out=$(up $s $path /tmp/lt/f$s); mark $label-end
  err=$(head -c 120 /tmp/lt/resp.$s | tr -d '\n')
  note "size=$s result[http time_s bytes]=$out body=${err}"
  note "  delete=$(del $path)"; sleep 8
done
note "== concurrent 150 MiB uploads"
for n in 2 3; do
  [ -e $R/ABORT ] && { note "ABORT: $(cat $R/ABORT)"; exit 0; }
  mark up-c$n-start
  for i in $(seq 1 $n); do ( up c$n$i /load/c$n-$i.bin /tmp/lt/f150 > /tmp/lt/c$n$i.out ) & sleep 0.5; done
  wait; mark up-c$n-end
  for i in $(seq 1 $n); do note "concurrent=$n #$i result[http time_s bytes]=$(cat /tmp/lt/c$n$i.out) body=$(head -c 100 /tmp/lt/resp.c$n$i | tr -d '\n')"; done
  for i in $(seq 1 $n); do del /load/c$n-$i.bin >/dev/null; done; sleep 12
  note "  after: $(ready) api_restarts=$(sudo docker inspect -f '{{.RestartCount}} oom={{.State.OOMKilled}}' document-storage-api)"
done
note "== one 150 MiB upload while the launch workload runs ($(date -u +%T))"
[ -e $R/ABORT ] || {
  cd ~/loadtest; mark up-mixed-start
  timeout 300 python3 -m scripts.observability.load_test --scenario expected --duration 120 --api-rps 5 --tasks-per-min 6 --users 10 \
    --workers 64 --label upload-mixed --environment "disposable OCI VM dsa-m2-lab (loopback, generator on the VM)" \
    --provider-mode "controlled: in-memory storage (50 ms read), calendar and tracker" --model-mode "scripted, 300 ms per turn" > $R/step-upload-mixed.out 2>&1 &
  gen=$!; sleep 40
  mark up-mixed-upload-start; out=$(up m /load/m.bin /tmp/lt/f150); mark up-mixed-upload-end
  note "mixed upload result[http time_s bytes]=$out"; del /load/m.bin >/dev/null
  wait $gen; mark up-mixed-end
}
note "done $(date -u +%T) abort=$( [ -e $R/ABORT ] && cat $R/ABORT || echo none)"
