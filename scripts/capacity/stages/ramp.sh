# usage: STEPS="rps:tasks_per_min ..." DUR=120 PREFIX=api bash ramp.sh
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
set -u
. ~/capacity/common.sh
DUR=${DUR:-120}; PREFIX=${PREFIX:-ramp}; USERS=${USERS:-10}; WORKERS=${WORKERS:-64}
cd ~/loadtest
knees=0
for step in $STEPS; do
  rps=${step%%:*}; tpm=${step##*:}; label="$PREFIX-r${rps}-t${tpm}"
  [ -e $R/ABORT ] && { echo "ABORT present: $(cat $R/ABORT)"; break; }
  mark "$label-start"
  timeout $((DUR + 150)) python3 -m scripts.observability.load_test --scenario expected --duration $DUR \
    --api-rps "$rps" --tasks-per-min "$tpm" --users $USERS --workers $WORKERS --label "$label" \
    --environment "disposable OCI VM dsa-m2-lab (loopback, generator on the VM)" \
    --provider-mode "controlled: in-memory storage (50 ms read), calendar and tracker" \
    --model-mode "scripted, 300 ms per turn" > $R/step-$label.out 2>&1
  code=$?
  mark "$label-end"
  python3 - "$R" "$label" <<'PY'
import json,glob,sys
R,label=sys.argv[1:3]
f=sorted(glob.glob(f"/home/ubuntu/loadtest/docs/evidence/observability/load-expected-{label}-*.json"))
if not f: print(label,"NO RESULT FILE"); sys.exit(0)
d=json.load(open(f[-1])); c=d["counts"]; l=d["latency"]; t=d["throughput"]
o=l["ordinary_api_ms"]; a=l["agent_completion_ms"]; r=l["agent_rejection_ms"]
bad=c["api_unexpected_errors"]+c["api_no_answer"]
print(f"{label}: offered {t['api_offered_rps']} rps ok {t['api_successful_rps']} | ordinary p50/p95/p99/max {o['p50']}/{o['p95']}/{o['p99']}/{o['max']} ms n={o['n']} | 5xx+none {bad}/{c['api_attempted']} | tasks acc {c['tasks_accepted']} rej {c['tasks_rejected_overloaded']} ok {c['tasks_completed_correctly']} | agent p50/p95 {a['p50']}/{a['p95']} ms | lag p99 {l['schedule_lag_ms']['p99']} ms")
p95=o["p95"] or 1e9
knee = p95>500 or bad/max(1,c['api_attempted'])>0.01 or (c['tasks_attempted'] and c['tasks_failed']/c['tasks_attempted']>0.05)
print("KNEE (a launch target is missed)" if knee else "within-targets")
sys.exit(3 if knee else 0)
PY
  if [ $? -eq 3 ]; then knees=$((knees + 1)); else knees=0; fi
  tail -n 1 $R/step-$label.out | head -1 >/dev/null
  sleep 20; echo "  after: $(ready)"
  [ $knees -ge 2 ] && { echo "two steps in a row past the knee: stopping the ramp here"; break; }
done
echo "ramp finished $(date -u +%FT%TZ)"
