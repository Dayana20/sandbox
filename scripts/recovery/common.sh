# Shared helpers for the Phase 3 recovery stages (docs/HW3-M2-RECOVERY.md). Sourced, not run.
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop and kill
# containers and processes, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
set -u

SANDBOX=$HOME/sandbox
REC=$HOME/recovery                   # scripts, bundles and results live here, outside the repository
RES=$REC/results
STATE=$SANDBOX/.release-state
REPO=localhost:5000/rehearsal/document-storage
mkdir -p "$RES" "$REC/bundles"

mark() { echo "$(date +%s.%N) $*" >> "$RES/marks.txt"; }

# SQL on standard input, as the database's own superuser, against the application database.
q() { sudo docker exec -i document-storage-db sh -c 'psql -U "$POSTGRES_USER" -d docstore -At -F "|" -f -'; }

code() { curl -s -m 3 -o /dev/null -w '%{http_code}' "$1" || true; }
ready() { echo "api_ready=$(code http://127.0.0.1:8000/health/ready) agent_ready=$(code http://127.0.0.1:8001/health/ready)"; }

# Stop an experiment before it can hurt the host: low memory, heavy swap or little disk.
safe_to_continue() {
  avail_kb=$(awk '$1=="MemAvailable:"{print $2}' /proc/meminfo)
  swap_kb=$(awk '$1=="SwapTotal:"{t=$2} $1=="SwapFree:"{f=$2} END{print t-f}' /proc/meminfo)
  disk_kb=$(df -Pk / | awk 'NR==2{print $4}')
  if [ "$avail_kb" -lt 153600 ] || [ "$swap_kb" -gt 1258291 ] || [ "$disk_kb" -lt 3145728 ]; then
    echo "SAFETY STOP: MemAvailable ${avail_kb} kB, swap in use ${swap_kb} kB, disk free ${disk_kb} kB" >&2
    return 1
  fi
}

# release <mode> <bundle> <deployment id> [more arguments]: the real deployment tool, as for a rehearsal.
# A bundle is a folder under $REC/bundles with release-manifest.json and trusted-origin.json.
release() {
  mode=$1 bundle=$2 id=$3; shift 3
  # State who ran the external checks (an operator) only where the checked-out tool has the option (PR #89 and later);
  # an older checkout, such as the one on the disposable VM at d932d82, would refuse an unknown argument.
  stated=(); (cd "$SANDBOX" && python3 -m scripts.deploy_release --help 2>&1 < /dev/null | grep -q -- --external-checks-source)     && stated=(--external-checks-source operator_manual)
  (cd "$SANDBOX" && python3 -m scripts.deploy_release "$mode" --rehearsal \
    --manifest "$REC/bundles/$bundle/release-manifest.json" --trusted-origin "$REC/bundles/$bundle/trusted-origin.json" \
    --compose-file compose.production.yaml --runtime-env "$SANDBOX/.env" --agent-env "$SANDBOX/agent.env" \
    --secrets-dir "$SANDBOX/secrets" --state-dir "$STATE" --authorized-image-repository "$REPO" \
    --deployment-id "$id" --docker-sudo "${stated[@]}" --readiness-timeout "${READINESS_TIMEOUT:-90}" --command-timeout 300 "$@" < /dev/null)
}
