#!/usr/bin/env bash
# The release pipeline against real Docker, on the capped host.
set -uo pipefail
cd /home/ubuntu/sandbox || exit 1
repo=localhost:5000/team/document-storage
state=.release-state
failures=0

result() { if [ "$2" = ok ]; then echo "PASS  $1"; else echo "FAIL  $1 ($2)"; failures=$((failures + 1)); fi; }
expect() { # description, command...
  local what=$1; shift
  if "$@" >/tmp/last.log 2>&1; then result "$what" ok; else result "$what" "$(tail -n 3 /tmp/last.log | tr '\n' ' ')"; fi
}
refused() { # description, expected message, command...
  local what=$1 message=$2; shift 2
  if "$@" >/tmp/last.log 2>&1; then result "$what" "was accepted"
  elif grep -q "$message" /tmp/last.log; then result "$what" ok
  else result "$what" "$(tail -n 3 /tmp/last.log | tr '\n' ' ')"; fi
}

manifest() { # image tag, commit letter
  local digest image_id sha
  sha=$(printf "$2%.0s" $(seq 1 40))
  image_id=$(docker image inspect "dsa:$1" --format '{{.Id}}')
  digest=$(docker image inspect "dsa:$1" --format '{{range .RepoDigests}}{{println .}}{{end}}' | grep "^$repo@" | head -n1 | cut -d@ -f2)
  mkdir -p "/home/ubuntu/bundle/$1"
  REPO=$repo SHA=$sha IMAGE_ID=$image_id DIGEST=$digest python3 - "/home/ubuntu/bundle/$1" <<'PY'
import os, sys
from pathlib import Path
sys.path.insert(0, "/home/ubuntu/sandbox")
from tests.release_helpers import RUN_ID, manifest_data, origin_data, write_evidence
sha, repo = os.environ["SHA"], os.environ["REPO"]
write_evidence(Path(sys.argv[1]),
    manifest=manifest_data(git_commit_sha=sha, image_repository=repo, image_id=os.environ["IMAGE_ID"],
        registry_config_digest=os.environ["IMAGE_ID"], image_digest=os.environ["DIGEST"],
        image_reference=f"{repo}@{os.environ['DIGEST']}", image_tag=f"sha-{sha}-run-{RUN_ID}-1"),
    origin=origin_data(head_sha=sha, github_repository=repo, artifact_name=f"release-manifest-{sha}-{RUN_ID}-2"))
PY
}
reference() { python3 -c "import json;print(json.load(open('/home/ubuntu/bundle/$1/release-manifest.json'))['image_reference'])"; }

release() { # mode, image tag, deployment id, extra args...
  local mode=$1 tag=$2 id=$3; shift 3
  python3 -m scripts.deploy_release "$mode" \
    --manifest "/home/ubuntu/bundle/$tag/release-manifest.json" \
    --trusted-origin "/home/ubuntu/bundle/$tag/trusted-origin.json" \
    --compose-file compose.production.yaml --runtime-env "$PWD/.env" --agent-env "$PWD/agent.env" \
    --secrets-dir "$PWD/secrets" --state-dir "$PWD/$state" \
    --authorized-image-repository "$repo" --deployment-id "$id" --readiness-timeout 90 "$@"
}
running_images() { for c in document-storage-api document-storage-agent; do docker inspect -f '{{.Config.Image}}' "$c" 2>/dev/null || echo none; done | tr '\n' ' '; }
known_good() { python3 -c "import json;d=json.load(open('$state/known-good.json'));print(d.get('image_reference') or d.get('local_backup_tag'))"; }
last() { python3 -c "import json;print(json.load(open('$state/last-outcome.json')).get('$1'))"; }

manifest a a; manifest b e; manifest broken f

echo "== Milestone 1 to Milestone 2: configuration transition"
refused "release is refused while the env file is still Milestone 1" "DATABASE_URL" release deploy a t0
pw=$(sed -n 's/^DOCSTORE_APP_PASSWORD=//p' db.env)
cp -p .env .env.m1
printf 'DATABASE_URL=postgresql+psycopg://docstore_app:%s@db:5432/docstore\n' "$pw" >> .env
docker compose -p sandbox --project-directory "$PWD" -f /home/ubuntu/m1/compose.yaml up -d --no-build --force-recreate api >/dev/null 2>&1
expect "Milestone 1 still serves with the Milestone 2 runtime file" \
  bash -c 'for i in $(seq 1 40); do curl -fs http://127.0.0.1:8000/health && exit 0; sleep 1; done; exit 1'

echo "== database preparation and the pre-replacement database gate"
refused "release is refused before the data stack exists" "." release deploy a t1
expect "M1 is still the running service" bash -c '[ "$(docker inspect -f "{{index .Config.Labels \"com.docker.compose.project\"}}" document-storage-api)" = sandbox ]'
expect "release_data.sh starts PostgreSQL and migrates an empty database" scripts/release_data.sh "$(reference a)"
grep -E 'schema current|migrate_ok|empty database|^ok |release_data_ok' /tmp/last.log | sed 's/^/        /'

echo "== first release, external failure, rollback to Milestone 1"
expect "release A is deployed and host-verified" release deploy a d1
result "API and agent run release A" "$([ "$(running_images)" = "$(reference a) $(reference a) " ] && echo ok || running_images)"
expect "an external failure rolls back" release fail a d1 --failure-kind public_https
result "rollback restored the Milestone 1 API" "$([ "$(docker inspect -f '{{.Config.Image}}' document-storage-api)" = "$(known_good)" ] && echo ok || running_images)"
result "rollback removed the agent" "$(docker inspect document-storage-agent >/dev/null 2>&1 && echo still-present || echo ok)"
expect "Milestone 1 answers" curl -fs http://127.0.0.1:8000/health
expect "rollback is finalised" release finalize a d1

echo "== first release again, accepted"
expect "release A is deployed" release deploy a d2
expect "release A is finalised" release finalize a d2
result "known-good is release A" "$([ "$(known_good)" = "$(reference a)" ] && echo ok || known_good)"

result "the release refuses a development token" "$([ "$(curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer dev:alice' http://127.0.0.1:8000/v1/whoami)" = 401 ] && echo ok || echo accepted)"
result "the released agent refuses it too" "$([ "$(curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer dev:alice' -H 'Content-Type: application/json' -d '{"message":"hi"}' http://127.0.0.1:8001/v1/agent/runs)" = 401 ] && echo ok || echo accepted)"

echo "== a broken release rolls back by itself"
release deploy broken d3 >/tmp/last.log 2>&1
result "broken release reports failure and host rollback" "$([ "$(last rollback_result)" = rollback_host_verified_pending_external_checks ] && echo ok || tail -n 2 /tmp/last.log)"
result "API and agent are back on release A" "$([ "$(running_images)" = "$(reference a) $(reference a) " ] && echo ok || running_images)"
expect "restored release is ready" curl -fs http://127.0.0.1:8000/health/ready
expect "rollback is finalised" release finalize broken d3

echo "== database gate"
q() { docker exec document-storage-db psql -XAtq -U docstore_owner -d docstore -c "$1"; }
q "UPDATE alembic_version SET version_num='0005'" >/dev/null
refused "a database behind the image refuses the release before replacement" "release_data.sh" release deploy b d4
result "release A kept running" "$([ "$(running_images)" = "$(reference a) $(reference a) " ] && echo ok || running_images)"
expect "readiness reports the stale schema" bash -c '[ "$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/health/ready)" = 503 ]'
q "UPDATE alembic_version SET version_num='0006'" >/dev/null

echo "== second release"
expect "release B is deployed" release deploy b d5
expect "release B is finalised" release finalize b d5
result "API and agent run release B" "$([ "$(running_images)" = "$(reference b) $(reference b) " ] && echo ok || running_images)"
result "build_info carries release B's commit" "$(curl -s http://127.0.0.1:8001/metrics | grep -q 'release="eeeeeeeeeeeee' && echo ok || curl -s http://127.0.0.1:8001/metrics | grep build_info)"

echo "== runtime change and authorized re-baselining"
echo 'AGENT_MAX_CONCURRENT_RUNS=3' >> agent.env
refused "a changed runtime file blocks the next release" "incompatible" release deploy a d6
refused "re-baselining needs the recorded compatibility id" "compatibility id" release rebaseline b r0 --confirm sha256:wrong
current=$(python3 -c "import json;print(json.load(open('$state/known-good.json'))['compatibility']['compatibility_id'])")
expect "re-baseline recreates the known-good release with the new file" release rebaseline b r1 --confirm "$current"
expect "release A can be released after re-baselining" release deploy a d7
expect "and finalised" release finalize a d7

echo "== backup and restore with the team's database tools"
export COMPOSE_FILE=compose.data.yaml DOCSTORE_IMAGE=$(reference a)
umask 077
expect "create a backup key pair" scripts/db/init_backup_keys.sh /home/ubuntu/backup-key.txt
expect "encrypted backup" scripts/db/backup.sh
id=$(ls backups/*.manifest.json 2>/dev/null | head -n1 | xargs -r basename | sed 's/.manifest.json//')
expect "restore into a new, separate database" scripts/db/restore.sh "$id" /home/ubuntu/backup-key.txt
target=$(sed -n 's/^restore_target=\([^ ]*\).*/\1/p' /tmp/last.log | tail -n1)
result "restored copy holds the same revision" "$([ "$(docker exec "$target" psql -XAtq -U docstore_owner -d docstore -c 'select version_num from alembic_version')" = 0006 ] && echo ok || echo "target=$target")"
expect "remove the restore target" scripts/db/cleanup_restore.sh "$target"
unset COMPOSE_FILE DOCSTORE_IMAGE

echo "== state records hold no secret"
leak=0
for value in $(sed -n 's/.*PASSWORD=//p' db.env) synthetic-not-real; do grep -rq -- "$value" "$state" && leak=1; done
result "no password or token in release state" "$([ $leak = 0 ] && echo ok || echo found)"
echo "release scenarios: $failures failure(s)"
exit $failures
