# Stage 0: directories, loadtest clone, scripts in place, identity record. Changes nothing on the release.
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
set -euo pipefail
cd ~
mkdir -p ~/capacity/run1 /tmp/lt
if [ ! -d ~/loadtest ]; then git clone -q ~/sandbox ~/loadtest; fi
cp ~/capacity/load_test.py ~/loadtest/scripts/observability/load_test.py
cp ~/capacity/sampler.sh ~/capacity/watchdog.sh /tmp/lt/ && chmod 755 /tmp/lt/*.sh
rm -f /tmp/lt/stop-sampling /tmp/lt/ABORT
cd ~/sandbox
out=~/capacity/run1/pre-state.txt
{
 echo "date $(date -u +%FT%TZ)"; echo "host $(hostname) kernel $(uname -r)"
 echo "git $(git rev-parse HEAD)"
 echo "known-good-sha256 $(sha256sum .release-state/known-good.json | cut -d' ' -f1)"
 echo "current-sha256 $(sha256sum .release-state/current.json | cut -d' ' -f1)"
 echo "compat $(python3 -c "import json;print(json.load(open('.release-state/known-good.json'))['compatibility'])")"
 for c in document-storage-api document-storage-agent document-storage-db; do
   sudo docker inspect -f '{{.Name}} id={{.Id}} image={{.Image}} started={{.State.StartedAt}} restarts={{.RestartCount}} oom={{.State.OOMKilled}} confighash={{index .Config.Labels "com.docker.compose.config-hash"}}' $c
 done
 echo "nginx $(systemctl is-active nginx)"; echo "daemon.json $(sudo sha256sum /etc/docker/daemon.json | cut -d' ' -f1)"
 echo "compose.production $(sha256sum compose.production.yaml | cut -d' ' -f1)"; echo ".env $(sha256sum .env | cut -d' ' -f1)"; echo "agent.env $(sha256sum agent.env | cut -d' ' -f1)"
} > "$out"
cat "$out" | sed 's/confighash=\(.\{12\}\)[0-9a-f]*/confighash=\1…/'
sudo docker exec document-storage-db sh -c 'pg_dump -U "$POSTGRES_USER" --schema-only 2>/dev/null | sha256sum' | sed 's/^/schema-sha /' | tee -a "$out"
sudo docker exec document-storage-db sh -c 'psql -U "$POSTGRES_USER" -At -c "select relname, n_live_tup from pg_stat_user_tables order by 1"' | tee ~/capacity/run1/pre-tables.txt | wc -l
