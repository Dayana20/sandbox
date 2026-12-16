# Defines `release <mode> <deployment id> [extra]` for this rehearsal on the VM.
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
set -eu
cd ~/sandbox
release() {
  mode=$1 id=$2; shift 2
  python3 -m scripts.deploy_release "$mode" --rehearsal \
    --manifest ~/rehearsal/evidence/release-manifest.json \
    --trusted-origin ~/rehearsal/evidence/trusted-origin.json \
    --compose-file compose.production.yaml --runtime-env "$HOME/sandbox/.env" --agent-env "$HOME/sandbox/agent.env" \
    --secrets-dir "$HOME/sandbox/secrets" --state-dir "$HOME/sandbox/.release-state" \
    --authorized-image-repository localhost:5000/rehearsal/document-storage --deployment-id "$id" \
    --docker-sudo --readiness-timeout 180 --command-timeout 300 "$@" < /dev/null
}
