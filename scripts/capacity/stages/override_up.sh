# Stage 2: the Phase 1 verification overlay, loopback only, Nginx stopped. Never a release.
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
set -eu
. ~/capacity/common.sh
cd ~/sandbox
mark override-up
sudo systemctl stop nginx
echo "nginx: $(systemctl is-active nginx || true)"
ref=$(head -n1 ~/rehearsal/reference.txt)
umask 077
cat > /tmp/local.env <<EOT
DOCSTORE_IMAGE=$ref
DOCSTORE_ENV_FILE=$PWD/.env
DOCSTORE_AGENT_ENV_FILE=$PWD/agent.env
DOCSTORE_SECRETS_DIR=$PWD/secrets
DOCSTORE_TESTS_DIR=$PWD/tests
DOCSTORE_RELEASE=$(git rev-parse HEAD)
EOT
app="-p document-storage-production -f compose.production.yaml -f tests/stack/compose.verification.yaml --env-file /tmp/local.env"
sudo docker compose $app up -d --no-build --force-recreate api agent </dev/null 2>&1 | tail -3
rm -f /tmp/local.env
for i in $(seq 1 90); do
  a=$(curl -s -m 3 http://127.0.0.1:8000/health/ready || true); g=$(curl -s -m 3 http://127.0.0.1:8001/health/ready || true)
  case "$a$g" in *'"status":"ok"'*'"status":"ok"'*) break;; esac; sleep 2
done
echo "api=$a agent=$g"
sudo docker port document-storage-api; sudo docker port document-storage-agent
echo "listeners on 8000/8001: $(sudo ss -ltn | awk '/:800[01] /{print $4}' | tr '\n' ' ')"
# arm the watchdog against the new containers
rm -f $R/ABORT
sudo nohup /tmp/lt/watchdog.sh $R > $R/watchdog.out 2>&1 < /dev/null &
sleep 4; cat $R/watchdog.log; mark override-up-done
