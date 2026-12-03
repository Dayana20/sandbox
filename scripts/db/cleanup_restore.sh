#!/bin/sh
# Remove one disposable restore target (container, its volume and network).
# Refuses anything that is not a docstore-restore-* target.
#   scripts/db/cleanup_restore.sh <restore-target>
. "$(dirname "$0")/lib.sh"
target=${1:?usage: cleanup_restore.sh <target>}
case "$target" in docstore-restore-[0-9]*) ;; *) die "refusing to remove $target" ;; esac
[ "$(docker inspect --format '{{index .Config.Labels "docstore.restore"}}' "$target" 2>/dev/null)" = "true" ] \
  || die "$target is not labelled as a restore target"
docker rm -f "$target" > /dev/null
docker volume rm "$target-data" > /dev/null
docker network rm "$target-net" > /dev/null
say "cleanup_ok target=$target"
