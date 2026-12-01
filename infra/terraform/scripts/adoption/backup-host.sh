#!/usr/bin/env bash
# Back up the VM's secrets and gateway files, run from the operator's machine
# (Git Bash on Windows):   bash backup-host.sh [--config FILE]
#
# The files are read on the VM, sent over SSH and encrypted here with gpg
# (AES-256, a passphrase you type). tar writes to the pipe, so no unencrypted
# archive or file is written on either machine. Nothing on the VM is changed.
set -euo pipefail
umask 077

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
config=()
if [ "${1:-}" = "--config" ]; then config=(--config "$2"); fi
setting() { python -I "$here/adoption_checks.py" ${config[@]+"${config[@]}"} get "$1"; }

key=$(setting ssh_key)
user=$(setting ssh_user)
ip=$(setting public_ip)
out=$(setting host_backups)
app=$(setting remote_app_dir)
release=$(setting remote_release_dir)
certificate=$(setting certificate_name)
cron_file=$(setting renewal_cron_file)
cron_file=${cron_file:-/etc/cron.d/docstore-certbot}
app=${app#/}
release=${release#/}
cron_file=${cron_file#/}
[ -f "$key" ] || { echo "no SSH key at the configured ssh_key path" >&2; exit 1; }

# Even encrypted, the backup must not land in a repository or a synced folder.
case "$out" in *OneDrive* | *Dropbox* | *"Google Drive"*) echo "the backup folder is a synced folder" >&2; exit 1 ;; esac
mkdir -p "$out"
if git -C "$out" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "the backup folder is inside a Git repository" >&2
  exit 1
fi
file="$out/host-$(date +%Y%m%dT%H%M%S).tar.gz.gpg"
partial="$file.partial"
GPG_TTY=$(tty) && export GPG_TTY

# An agent, so that SSH and gpg never prompt at the same moment.
eval "$(ssh-agent -s)" >/dev/null
cleanup() {
  rm -f "$partial"
  ssh-agent -k >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM
ssh-add "$key"
remote_host=(ssh -i "$key" -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -o BatchMode=yes "$user@$ip")
"${remote_host[@]}" 'sudo -n true' || { echo "cannot SSH with passwordless sudo" >&2; exit 1; }

# The first list must exist; tar fails otherwise. The second is added if present.
# Every value inserted here was validated by adoption_checks.py.
remote="set -e; cd /
list=\"$app/.env $app/secrets etc/nginx etc/letsencrypt\"
for p in $cron_file etc/iptables $app/.release-state $release; do
  if [ -n \"\$p\" ] && [ -e \"\$p\" ]; then list=\"\$list \$p\"; fi
done
tar --numeric-owner -czf - \$list"

echo "Choose a NEW backup passphrase. Keep it in a password manager, not on this machine."
"${remote_host[@]}" "sudo -n sh -c '$remote'" | gpg --symmetric --cipher-algo AES256 --no-symkey-cache -o "$partial"

echo "Verifying: type the backup passphrase again."
# Only file names are kept, in memory.
list=$(gpg --no-symkey-cache --quiet --decrypt "$partial" | tar -tzf -)
missing=0
literal() { printf '%s' "${1//./\\.}"; }
for want in "^$(literal "$app")/\\.env\$" "^$(literal "$app")/secrets/.+" '^etc/nginx/\.htpasswd$' \
  '^etc/nginx/nginx\.conf$' '^etc/nginx/sites-available/.+' \
  "^etc/letsencrypt/live/$(literal "$certificate")/privkey\\.pem\$" \
  "^etc/letsencrypt/archive/$(literal "$certificate")/privkey[0-9]+\\.pem\$" \
  "^etc/letsencrypt/renewal/$(literal "$certificate")\\.conf\$"; do
  # grep reads the whole list, so the pipe is never cut short.
  if printf '%s\n' "$list" | grep -E "$want" >/dev/null; then echo "ok       $want"; else echo "MISSING  $want"; missing=1; fi
done
if ! printf '%s\n' "$list" | grep -xF "$cron_file" >/dev/null; then
  echo "note: no /$cron_file on the VM; check how renewal is scheduled"
fi
echo "entries: $(printf '%s\n' "$list" | wc -l)"
[ "$missing" = 0 ] || { echo "BACKUP INCOMPLETE: nothing was kept" >&2; exit 1; }

mv "$partial" "$file"
sha256sum "$file"
echo "BACKUP VERIFIED: $file"
