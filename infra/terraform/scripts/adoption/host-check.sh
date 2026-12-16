#!/usr/bin/env bash
# Read-only checks on the VM, run from the operator's machine (Git Bash on
# Windows):   bash host-check.sh pre|post [--config FILE]
# "post" is compared with "pre"; disk and memory figures are ignored.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
label=${1:-}
case "$label" in pre | post) shift ;; *) echo "usage: host-check.sh pre|post [--config FILE]" >&2; exit 2 ;; esac
config=()
if [ "${1:-}" = "--config" ]; then config=(--config "$2"); fi
setting() { python -I "$here/adoption_checks.py" ${config[@]+"${config[@]}"} get "$1"; }

key=$(setting ssh_key)
user=$(setting ssh_user)
ip=$(setting public_ip)
health=$(setting health)
app=$(setting remote_app_dir)
container=$(setting container_name)
certificate=$(setting certificate_name)
cron_file=$(setting renewal_cron_file)
[ -f "$key" ] || { echo "no SSH key at the configured ssh_key path" >&2; exit 1; }
mkdir -p "$health"

out="$health/host-$label.txt"
# The host key must already be known: an unknown host is refused.
# Bounded: a host that stops answering must not hold the operator (or the maintenance window) for ever.
timeout 120 ssh -i "$key" -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -o ConnectTimeout=15 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 "$user@$ip" \
  "bash -s -- '$app' '$container' '$certificate' '${cron_file:-/etc/cron.d/docstore-certbot}'" <"$here/host-state.sh" | tee "$out"

failed=0
for want in '^local_health=200$' '^nginx_config=valid$' '^port_8000_listeners=127\.0\.0\.1:8000 $' '^container=status=running '; do
  grep -qE "$want" "$out" || { echo "FAIL  expected $want"; failed=1; }
done
if [ "$label" = post ]; then
  [ -f "$health/host-pre.txt" ] || { echo "FAIL  there is no pre-import run to compare with" >&2; exit 1; }
  if diff <(grep -vE '^(disk_root|memory)=' "$health/host-pre.txt") <(grep -vE '^(disk_root|memory)=' "$out"); then
    echo "same as the pre-import run"
  else
    failed=1
  fi
fi
if [ "$failed" != 0 ]; then
  echo "HOST CHECK FAILED" >&2
  exit 1
fi
echo "HOST CHECK PASSED"
