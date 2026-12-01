#!/usr/bin/env bash
# Functional checks on the capped host: release image A with the local
# verification override (development sign-in, controlled providers).
set -uo pipefail
cd /home/ubuntu/sandbox || exit 1
docker stop registry >/dev/null 2>&1 || true
image=$(python3 -c "import json;print(json.load(open('/home/ubuntu/bundle/a/release-manifest.json'))['image_reference'])")
cat > /tmp/local.env <<EOF
DOCSTORE_IMAGE=$image
DOCSTORE_ENV_FILE=$PWD/.env
DOCSTORE_AGENT_ENV_FILE=$PWD/agent.env
DOCSTORE_SECRETS_DIR=$PWD/secrets
DOCSTORE_TESTS_DIR=$PWD/tests
DOCSTORE_RELEASE=$(printf 'a%.0s' $(seq 1 40))
EOF
# The test files are read by uid 10001; the checkout was made with umask 077.
chmod -R a+rX tests
app="-p document-storage-production -f compose.production.yaml -f tests/stack/compose.verification.yaml --env-file /tmp/local.env"
# shellcheck disable=SC2086
docker compose $app up -d --no-build --force-recreate api agent 2>&1 | tail -2
echo "$app" > /tmp/app-compose
python3 tests/stack/verify.py --compose "$app" --data-compose "-f compose.data.yaml" --out /host/out/functional.json
