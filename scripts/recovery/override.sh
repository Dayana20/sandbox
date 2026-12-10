#!/bin/bash
# The Phase 1/2 verification override, for the agent experiments only: the same image as the release, development
# sign-in, controlled providers and a scripted model, on LOOPBACK ONLY, with Nginx stopped so nothing is reachable
# from outside while development sign-in is on. "down" restores the release with the deployment tool's own
# re-baselining and starts Nginx. Never leave it up.
#   override.sh up [model delay in ms]      override.sh down
. "$(dirname "$0")/common.sh"
cd "$SANDBOX" || exit 1
case "${1:-}" in
  up)
    safe_to_continue || exit 5
    delay=${2:-12000}; ref=$(cat "$REC/bundles/B/reference.txt")
    mark override-up; sudo systemctl stop nginx; echo "nginx: $(systemctl is-active nginx || true)"
    umask 077
    cat > /tmp/local.env <<ENV
DOCSTORE_IMAGE=$ref
DOCSTORE_ENV_FILE=$PWD/.env
DOCSTORE_AGENT_ENV_FILE=$PWD/agent.env
DOCSTORE_SECRETS_DIR=$PWD/secrets
DOCSTORE_TESTS_DIR=$PWD/tests
DOCSTORE_RELEASE=$(git rev-parse HEAD)
FAKE_MODEL_DELAY_MS=$delay
ENV
    app="-p document-storage-production -f compose.production.yaml -f tests/stack/compose.verification.yaml --env-file /tmp/local.env"
    sudo docker compose $app up -d --no-build --force-recreate api agent < /dev/null 2>&1 | tail -2
    rm -f /tmp/local.env
    for _ in $(seq 1 90); do [ "$(code http://127.0.0.1:8000/health/ready)" = 200 ] && [ "$(code http://127.0.0.1:8001/health/ready)" = 200 ] && break; sleep 2; done
    echo "override up; $(ready); model delay ${delay} ms per turn; listeners: $(sudo ss -ltn | awk '/:800[01] /{print $4}' | tr '\n' ' ')"
    ;;
  down)
    compat=$(python3 -c "import json;print(json.load(open('$STATE/known-good.json'))['compatibility']['compatibility_id'])")
    mark override-down
    release rebaseline B "${2:-rec-restore-after-agent-experiments}" --confirm "$compat" 2>&1 | tail -3 | cut -c1-250
    sudo systemctl start nginx; sleep 2; echo "nginx: $(systemctl is-active nginx)"
    for _ in $(seq 1 60); do [ "$(code http://127.0.0.1:8000/health/ready)" = 200 ] && [ "$(code http://127.0.0.1:8001/health/ready)" = 200 ] && break; sleep 2; done
    echo "restored; $(ready)"
    for c in document-storage-api document-storage-agent; do echo "  $c env: $(sudo docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' $c | grep -E '^(ENV|AUTH_MODE)=' | tr '\n' ' ') mounts: $(sudo docker inspect -f '{{range .Mounts}}{{.Destination}} {{end}}' $c)"; done
    ;;
  *) echo "usage: override.sh up [ms] | down" >&2; exit 2;;
esac
