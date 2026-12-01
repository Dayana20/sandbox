#!/bin/sh
# Checks on a new disposable host, sent over SSH (`ssh ... 'sh -s'`). Reads only,
# except that Docker runs its hello-world image once. Prints key=value lines.
set -u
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
if sudo docker run --rm hello-world < /dev/null > /dev/null 2>&1; then say docker_run ok; else say docker_run failed; fi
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
say end reached
