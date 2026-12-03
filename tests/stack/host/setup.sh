#!/usr/bin/env bash
# Inside the capped Docker-in-Docker "VM": tools, images, registry, host layout.
# All credentials are synthetic and random.
set -euo pipefail
apk add -q --no-cache bash git curl python3 py3-requests coreutils >/dev/null
for tar in /host/images/*.tar; do docker load -q -i "$tar" >/dev/null; done

docker run -d --name registry -p 127.0.0.1:5000:5000 registry:2 >/dev/null
until curl -fs http://127.0.0.1:5000/v2/ >/dev/null; do sleep 1; done

repo=localhost:5000/team/document-storage
mkdir -p /host/out /home/ubuntu
for name in a b broken; do
  docker tag "dsa:$name" "$repo:$name"
  docker push -q "$repo:$name" >/dev/null
done

# The application directory: a checkout of the release, as on the VM.
mkdir -p /home/ubuntu/sandbox /home/ubuntu/m1 /home/ubuntu/bundle
cd /home/ubuntu/sandbox
tar -xf /host/tree.tar
grep -rlI $'\r' . | xargs -r sed -i 's/\r$//'
cp /host/m1-compose.yaml /home/ubuntu/m1/compose.yaml
mkdir -m 0711 secrets
mkdir -m 0700 .release-state

pw() { head -c 24 /dev/urandom | base64 | tr -d '/+=\n'; }
umask 077
cat > db.env <<EOF
POSTGRES_USER=postgres
POSTGRES_PASSWORD=$(pw)
DOCSTORE_DB=docstore
DOCSTORE_OWNER_PASSWORD=$(pw)
DOCSTORE_APP_PASSWORD=$(pw)
DOCSTORE_AGENT_PASSWORD=$(pw)
EOF
get() { sed -n "s/^$1=//p" db.env; }
# The Milestone 1 runtime file, as it is on the VM today (synthetic values).
printf 'DROPBOX_ACCESS_TOKEN=synthetic-not-real\nCALENDAR_IMPL=fake\nTRACKER_IMPL=fake\n' > .env
printf 'DATABASE_URL=postgresql+psycopg://docstore_agent:%s@db:5432/docstore\nAGENT_MODEL_PROVIDER=fake\n' \
  "$(get DOCSTORE_AGENT_PASSWORD)" > agent.env

# Milestone 1 running, as in production: project "sandbox", built locally.
docker tag dsa:m1 sandbox-api:latest
docker compose -p sandbox --project-directory /home/ubuntu/sandbox -f /home/ubuntu/m1/compose.yaml up -d --no-build api 2>&1 | tail -1
until curl -fs http://127.0.0.1:8000/health >/dev/null; do sleep 1; done
echo "setup done; M1 is serving"
