#!/bin/sh
# Checks on a disposable host, sent over SSH (`ssh ... 'sh -s -- <state>'`). Prints key=value lines.
#
# State "bootstrap" (the default) is a freshly provisioned VM: no containers, no application files.
# Docker runs its hello-world image once; that is the only thing that is not a read.
# State "deployed" is the VM with a release on it. It starts and stops nothing (no hello-world either)
# and reads: the containers' settings, the release record, file modes, listeners and the gateway
# configuration. It prints modes, names and counts, never a secret's value.
set -u
state=${1:-bootstrap}
say() { printf '%s=%s\n' "$1" "$2"; }
# stdin carries this script, so any command that might read it gets /dev/null.

timeout 1500 cloud-init status --wait < /dev/null > /dev/null 2>&1
say cloud_init "$(cloud-init status 2>/dev/null | sed -n 's/^status: //p' | head -n 1)"
say cloud_init_detail "$(cloud-init status --long 2>/dev/null | sed -n 's/^extended_status: //p' | head -n 1)"
# shellcheck source=/dev/null
. /etc/os-release
say os "$ID $VERSION_ID"
say arch "$(uname -m)"

say docker "$(sudo docker version --format '{{.Server.Version}}' < /dev/null 2>/dev/null)"
say compose "$(sudo docker compose version --short < /dev/null 2>/dev/null)"
if [ "$state" = deployed ]; then
  say docker_run skipped
elif sudo docker run --rm hello-world < /dev/null > /dev/null 2>&1; then say docker_run ok; else say docker_run failed; fi
say containers_running "$(sudo docker ps -q < /dev/null | wc -l | tr -d ' ')"

for service in docker nginx cron; do say "${service}_service" "$(systemctl is-active "$service")"; done
if sudo nginx -t < /dev/null > /dev/null 2>&1; then say nginx_config valid; else say nginx_config invalid; fi
say certbot "$(/opt/certbot/bin/certbot --version 2>/dev/null | awk '{print $2}')"
say gateway_script "$([ -x /usr/local/sbin/docstore-enable-gateway ] && echo present || echo missing)"

say memory_total_mib "$(free -m | awk '/^Mem:/{print $2}')"
say memory_available_mib "$(free -m | awk '/^Mem:/{print $7}')"
say swap_mib "$(free -m | awk '/^Swap:/{print $2}')"
say root_disk_gib "$(df -BG --output=size / | tail -n 1 | tr -dc '0-9')"
say root_free_gib "$(df -BG --output=avail / | tail -n 1 | tr -dc '0-9')"

for port in 80 443; do
  if sudo iptables -C INPUT -p tcp -m state --state NEW -m tcp --dport "$port" -j ACCEPT < /dev/null 2>/dev/null; then
    say "firewall_$port" accept
  else
    say "firewall_$port" missing
  fi
done
say firewall_8000_rules "$(sudo iptables -S INPUT < /dev/null | grep -c -- '--dport 8000')"
# TCP ports listening on anything but loopback.
say listening "$(sudo ss -H -ltn < /dev/null | awk '$4 !~ /^(127\.|\[::1\])/ {print $4}' | sed 's/.*://' | sort -un | tr '\n' ' ')"

directory() { say "$1" "$(sudo stat -c '%U:%a' "$HOME/$2" < /dev/null 2>/dev/null || echo missing)"; }
directory dir_sandbox sandbox
directory dir_secrets sandbox/secrets
directory dir_release_state sandbox/.release-state
directory dir_m2 .document-storage-m2
say env_file "$([ -e "$HOME/sandbox/.env" ] && echo present || echo absent)"

ssh_setting() { sudo sshd -T < /dev/null 2>/dev/null | awk -v key="$1" '$1 == key {print $2}'; }
say password_authentication "$(ssh_setting passwordauthentication)"
say permit_root_login "$(ssh_setting permitrootlogin)"

if [ "$state" = deployed ]; then
  # Reads only. Every command gets /dev/null on stdin: this script is stdin.
  say state deployed
  say docker_driver "$(sudo docker info -f '{{.Driver}}' < /dev/null 2>/dev/null)"
  say containers_running_names "$(sudo docker ps --format '{{.Names}}' < /dev/null | sort | tr '\n' ' ')"
  inspect() { sudo docker inspect -f "$2" "$1" < /dev/null 2>/dev/null; }
  # Only variables that hold no secret: the mode switches and the providers' implementation names.
  envvalues() { sudo docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" < /dev/null 2>/dev/null |
    grep -E "^($2)=" | sort | tr '\n' ' '; }
  for pair in api:document-storage-api agent:document-storage-agent db:document-storage-db; do
    key=${pair%%:*}; name=${pair#*:}
    say "ctr_${key}_state" "$(inspect "$name" '{{.State.Status}}')"
    say "ctr_${key}_health" "$(inspect "$name" '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}')"
    say "ctr_${key}_restarts" "$(inspect "$name" '{{.RestartCount}}')"
    say "ctr_${key}_oom" "$(inspect "$name" '{{.State.OOMKilled}}')"
    say "ctr_${key}_image" "$(inspect "$name" '{{.Image}}')"
    say "ctr_${key}_user" "$(inspect "$name" '{{.Config.User}}')"
    say "ctr_${key}_memory" "$(inspect "$name" '{{.HostConfig.Memory}}')"
    say "ctr_${key}_pids" "$(inspect "$name" '{{.HostConfig.PidsLimit}}')"
    say "ctr_${key}_restart_policy" "$(inspect "$name" '{{.HostConfig.RestartPolicy.Name}}')"
    # The single quotes are required: $p and $b are variables of Docker's Go template, which Docker must
    # receive literally. In double quotes the shell would expand them (to nothing) before Docker saw them.
    # shellcheck disable=SC2016
    say "ctr_${key}_published" "$(inspect "$name" '{{range $p, $b := .NetworkSettings.Ports}}{{range $b}}{{.HostIp}}:{{.HostPort}}->{{$p}} {{end}}{{end}}')"
    # Same reason: $k and $v are Go template variables, not shell variables.
    # shellcheck disable=SC2016
    say "ctr_${key}_networks" "$(inspect "$name" '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}')"
    say "ctr_${key}_mounts" "$(inspect "$name" '{{range .Mounts}}{{.Destination}} {{end}}')"
  done
  say ctr_api_revision "$(inspect document-storage-api '{{index .Config.Labels "org.opencontainers.image.revision"}}')"
  say ctr_api_env "$(envvalues document-storage-api 'ENV|AUTH_MODE|LOCAL_[A-Z_]+|RELEASE|CALENDAR_IMPL|TRACKER_IMPL')"
  say ctr_agent_env "$(envvalues document-storage-agent 'ENV|AUTH_MODE|RELEASE|AGENT_MODEL_PROVIDER|EXECUTION_API_URL')"
  say backend_network_internal "$(sudo docker network inspect docstore-backend -f '{{.Internal}}' < /dev/null 2>/dev/null)"

  # The release record the deployment tool keeps, and the checkout the scripts were taken from.
  python3 -c '
import json, sys
base = sys.argv[1]
def put(key, value):
    print(f"{key}={value}")
try:
    kg = json.load(open(base + "/known-good.json"))
    cur = json.load(open(base + "/current.json"))
    last = json.load(open(base + "/last-outcome.json"))
except (OSError, ValueError):
    put("release_record", "unreadable")
    sys.exit(0)
run = kg.get("running") or {}
agent = (run.get("companions") or {}).get("agent") or {}
put("release_record", "readable")
put("release_deployment", kg.get("deployment_id"))
put("release_status", kg.get("status"))
put("release_kind", kg.get("kind"))
put("release_rehearsal", kg.get("rehearsal"))
put("release_commit", kg.get("git_commit_sha"))
put("release_image_id", kg.get("image_id"))
put("release_manifest_digest", kg.get("image_digest"))
put("release_compat", (kg.get("compatibility") or {}).get("compatibility_id"))
put("release_api_image", run.get("image_id"))
put("release_agent_image", agent.get("image_id"))
# After a rollback the deployment tool rewrites current.json as "restored_known_good", with the new ids of the
# restored containers, while known-good.json keeps its promotion-time record. They must name the same release; they need not be equal.
same = all(cur.get(key) == kg.get(key) for key in ("git_commit_sha", "image_id", "image_digest", "image_reference", "compatibility"))
put("release_current_is_known_good", "yes" if same and cur.get("status") in ("succeeded", "restored_known_good") else "no")
put("release_last_outcome", last.get("result"))
put("release_last_recovery", str(last.get("rollback_result")) + ":" + str(last.get("external_recovery_verification")) if last.get("rollback_result") else "none")
' "$HOME/sandbox/.release-state" < /dev/null
  say release_checkout_commit "$(git -C "$HOME/sandbox" rev-parse HEAD < /dev/null 2>/dev/null)"

  # Modes only. A secret file must belong to the deploy user and be readable by nobody else.
  mode() { sudo stat -L -c '%U:%a' "$1" < /dev/null 2>/dev/null || echo missing; }
  say file_env "$(mode "$HOME/sandbox/.env")"
  say file_agent_env "$(mode "$HOME/sandbox/agent.env")"
  say file_db_env "$(mode "$HOME/sandbox/db.env")"
  say file_gateway_password "$(mode "$HOME/rehearsal/gateway-password")"
  say file_htpasswd "$(sudo stat -L -c '%U:%G:%a' /etc/nginx/.htpasswd < /dev/null 2>/dev/null || echo missing)"
  say htpasswd_users "$(sudo grep -c . /etc/nginx/.htpasswd < /dev/null 2>/dev/null || echo 0)"
  say file_tls_key "$(mode /etc/letsencrypt/live/docstore-ip/privkey.pem)"

  # The gateway as Nginx has loaded it.
  gateway() { sudo nginx -T < /dev/null 2>/dev/null; }
  say gateway_login_files "$(gateway | grep -c '^[[:space:]]*auth_basic_user_file')"
  say gateway_body_limit "$(gateway | sed -n 's/^[[:space:]]*client_max_body_size[[:space:]]*\([^;]*\);.*/\1/p' | sort -u | tr '\n' ' ')"
  say gateway_agent_route "$(gateway | grep -c 'location /agent/')"
  say gateway_proxy_targets "$(gateway | sed -n 's/^[[:space:]]*proxy_pass[[:space:]]*http:\/\/\([^;\/]*\).*/\1/p' | sort -u | tr '\n' ' ')"
  say gateway_cert_valid_24h "$(sudo openssl x509 -in /etc/letsencrypt/live/docstore-ip/fullchain.pem -noout -checkend 86400 < /dev/null > /dev/null 2>&1 && echo yes || echo no)"
  # The public certificate, so the checker can verify TLS against it from outside. Never the key.
  say gateway_cert_b64 "$(sudo base64 -w0 /etc/letsencrypt/live/docstore-ip/fullchain.pem < /dev/null 2>/dev/null)"

  # Local readiness, and what is listening on loopback.
  say ready_api "$(curl -s -m 8 http://127.0.0.1:8000/health/ready < /dev/null 2>/dev/null)"
  say ready_agent "$(curl -s -m 8 http://127.0.0.1:8001/health/ready < /dev/null 2>/dev/null)"
  say loopback_listening "$(sudo ss -H -ltn < /dev/null | awk '$4 ~ /^(127\.|\[::1\])/ {print $4}' | sed 's/.*://' | sort -un | tr '\n' ' ')"
  say firewall_private_rules "$(sudo iptables -S INPUT < /dev/null | grep -c -E -- '--dport (8000|8001|5432|5000)')"
fi
say end reached
