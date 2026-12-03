#!/bin/bash
# The smoke checks of publish-image.yml, run on the host against a registered image before it is deployed: identity,
# the image's labels, the partner packages and migrations it carries, the API and the agent answering as uid 10001.
# Small memory limits and short life: the API and agent of the running release stay up beside it.
#   smoke.sh <registry reference> <image id> <commit>
. "$(dirname "$0")/common.sh"
ref=${1:?reference} id=${2:?image id} commit=${3:?commit}
# The receipt is what scripts.rehearsal_manifest reads: written on a pass and on a failure, bound to this image and commit.
receipt() { [ -z "${SMOKE_REPORT:-}" ] || printf '{"image_id": "%s", "git_commit_sha": "%s", "result": "%s", "failed_step": "%s", "executed_at": "%s"}\n' "$id" "$commit" "$1" "$2" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$SMOKE_REPORT"; }
fail() { echo "SMOKE FAIL: $*" >&2; receipt failed "$*"; sudo docker rm -f rec-smoke-api rec-smoke-agent > /dev/null 2>&1; exit 1; }
inspect() { sudo docker image inspect "$ref" --format "$1"; }
[ "$(inspect '{{.Id}}')" = "$id" ] || fail "image id"
[ "$(inspect '{{.Architecture}}')" = amd64 ] || fail "architecture"
[ "$(inspect '{{index .Config.Labels "org.opencontainers.image.revision"}}')" = "$commit" ] || fail "revision label"
[ "$(inspect '{{index .Config.Labels "org.opencontainers.image.source"}}')" = https://github.com/Dayana20/sandbox ] || fail "source label"
inspect '{{json .Config.ExposedPorts}}' | grep -q '"8000/tcp"' || fail "exposed port"
safe_to_continue || exit 5
sudo docker run --rm --memory 256m "$ref" python -c "import calendar_contract, cloud_storage_api, dropbox, issue_tracker_contract, redis, team5_calendar, team_4_issue_tracker_trello" || fail "partner packages"
sudo docker run --rm --memory 256m "$ref" python -c "import json; p=json.load(open('/usr/local/share/partner-provenance.json')); assert len(p)==5" || fail "partner provenance"
sudo docker run --rm --memory 256m "$ref" alembic heads | grep -q '(head)' || fail "migrations"
sudo docker run --rm --memory 256m "$ref" python -c "import services.agent.app, scripts.observability.status, scripts.observability.alerts" || fail "agent and operations modules"
# An image that says it contains the Slack bot must really contain it (the release tool trusts the label). Older images
# without the label are still registrable; the release tool will not start the bot from them.
if [ "$(inspect '{{index .Config.Labels "org.docstore.slack-bot"}}')" = 1 ]; then
  sudo docker run --rm --memory 128m "$ref" python -c "import docbot.app, documentagent.http" || fail "slack bot modules"
fi
sudo docker run -d --rm --memory 256m --name rec-smoke-api --env CALENDAR_IMPL=fake --env TRACKER_IMPL=fake --env REDIS_URL= -p 127.0.0.1::8000 "$ref" > /dev/null || fail "api start"
sudo docker run -d --rm --memory 192m --name rec-smoke-agent --env AGENT_MODEL_PROVIDER=fake -p 127.0.0.1::8001 "$ref" \
  python -m uvicorn services.agent.app:create_app --factory --host 0.0.0.0 --port 8001 --no-access-log > /dev/null || fail "agent start"
[ "$(sudo docker exec rec-smoke-api id -u)" = 10001 ] || fail "api user"
api=$(sudo docker port rec-smoke-api 8000/tcp | sed -n 's/^127\.0\.0\.1://p'); agent=$(sudo docker port rec-smoke-agent 8001/tcp | sed -n 's/^127\.0\.0\.1://p')
for i in $(seq 1 45); do [ "$(code "http://127.0.0.1:$api/health")" = 200 ] && [ "$(code "http://127.0.0.1:$agent/health")" = 200 ] && break; sleep 2; done
[ "$(curl -s -m 5 "http://127.0.0.1:$api/health")" = '{"status":"ok"}' ] || fail "api health"
[ "$(code "http://127.0.0.1:$api/")" = 200 ] || fail "api root"
[ "$(curl -s -m 5 "http://127.0.0.1:$agent/health")" = '{"status":"ok"}' ] || fail "agent health"
sudo docker rm -f rec-smoke-api rec-smoke-agent > /dev/null 2>&1
[ "$(inspect '{{.Id}}')" = "$id" ] || fail "image id changed during the smoke test"
receipt passed ""
echo "SMOKE PASSED: $ref"
