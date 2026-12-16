#!/bin/sh
# Create the backup encryption key pair, once per environment.
#   scripts/db/init_backup_keys.sh <where-to-write-the-private-key>
# The PUBLIC key goes to infra/db/backup-recipients.txt (the server only ever
# encrypts). Move the PRIVATE key off the server right away and store it
# with the team's secrets: without it no backup can be restored.
. "$(dirname "$0")/lib.sh"
out=${1:?usage: init_backup_keys.sh <private-key-output-path>}
[ ! -e "$out" ] || die "$out already exists; not overwriting a key"
recipients=${DB_BACKUP_RECIPIENTS:-infra/db/backup-recipients.txt}
compose --profile tools build -q db-tools
umask 077
docker run --rm --entrypoint age-keygen document-storage-db-tools:17.12 > "$out" 2>/dev/null
chmod 600 "$out"
grep '^# public key:' "$out" | sed 's/^# public key: //' >> "$recipients"
say "backup_key_created public_key_in=$recipients private_key_in=$out (move it off this machine)"
