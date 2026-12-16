# Stage 5: controlled overload. Watchdog armed. Usage: COMBO="rps:tpm" bash overload.sh
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
set -u
. ~/capacity/common.sh
cd ~/loadtest
gen() { # label, then load_test arguments
  label=$1; shift; [ -e $R/ABORT ] && { echo "ABORT: $(cat $R/ABORT)"; return 1; }
  mark "$label-start"
  timeout 400 python3 -m scripts.observability.load_test "$@" --label "$label" --workers 96 --users 10 \
    --environment "disposable OCI VM dsa-m2-lab (loopback, generator on the VM)" \
    --provider-mode "controlled: in-memory storage (50 ms read), calendar and tracker" --model-mode "scripted, 300 ms per turn" > $R/step-$label.out 2>&1
  mark "$label-end"; sed -n '/## Against the targets/,/## Counts/p' $R/step-$label.out | head -14
  grep -E 'tasks_(attempted|accepted|rejected_overloaded|completed_correctly|failed)|api_(attempted|unexpected_errors|no_answer|4xx)|recovered_after' $R/step-$label.out | tr -s ' ' | tr '\n' ' '; echo
  sleep 20; echo "  after: $(ready) | $(sudo docker inspect -f '{{.Name}} restarts={{.RestartCount}} oom={{.State.OOMKilled}}' document-storage-api document-storage-agent document-storage-db | tr '\n' ' ')"
}
gen overload-w12 --scenario overload --duration 120 --api-rps 5 --concurrency-limit 4
gen overload-w48 --scenario overload --duration 120 --api-rps 5 --concurrency-limit 16
[ -n "${COMBO:-}" ] && gen overload-combo --scenario expected --duration 120 --api-rps "${COMBO%%:*}" --tasks-per-min "${COMBO##*:}"
gen recovery --scenario baseline --duration 120 --api-rps 5 --tasks-per-min 6
echo "overload stage finished $(date -u +%FT%TZ) abort=$( [ -e $R/ABORT ] && cat $R/ABORT || echo none)"
