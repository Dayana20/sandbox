# Stage 6: remove the override, restore the verified rehearsal release, start Nginx, compare identity.
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
set -u
. ~/capacity/common.sh
. ~/capacity/release-cmd.sh; set +e
mark restore-start
touch /tmp/lt/stop-watchdog-only; rm -f /tmp/lt/stop-watchdog-only
compat=$(python3 -c "import json;print(json.load(open('/home/ubuntu/sandbox/.release-state/known-good.json'))['compatibility']['compatibility_id'])")
echo "rebaseline, confirming compatibility id ${compat:0:19}…"
release rebaseline "rehearsal-cap-restore-1" --confirm "$compat" 2>&1 | tail -8
cd ~/sandbox
sudo systemctl start nginx; sleep 2; echo "nginx: $(systemctl is-active nginx)"
for i in $(seq 1 60); do a=$(curl -s -m 3 http://127.0.0.1:8000/health/ready); g=$(curl -s -m 3 http://127.0.0.1:8001/health/ready); case "$a$g" in *ok*ok*) break;; esac; sleep 2; done
echo "ready: api=$a agent=$g"
mark restore-end
