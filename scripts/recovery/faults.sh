#!/bin/bash
# Fault-injection images for the failure experiments: release B with ONLY its start command replaced. They are test
# fixtures, not releases: they inherit B's labels (so the identity checks run as for a real release) and nothing here
# claims they were smoke-tested. Built on the host from B's registry digest; no rollback ever builds an image.
#   faults.sh <B registry reference>
. "$(dirname "$0")/common.sh"
base=${1:?registry reference of release B}
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
build() { # name, CMD json
  printf 'FROM %s\nCMD %s\n' "$base" "$2" > "$work/Dockerfile.$1"
  sudo docker build -q -t "$REPO:fault-$1" -f "$work/Dockerfile.$1" "$work" > /dev/null && echo "built $REPO:fault-$1 $(sudo docker image inspect "$REPO:fault-$1" --format '{{.Id}}')"
  cp "$work/Dockerfile.$1" "$REC/bundles-dockerfile-$1.txt"
}
# exit: the process stops at once. port: the process runs, healthy to Docker's eyes, but not where it is expected.
build exit '["python","-c","raise SystemExit(1)"]'
build port '["python","-m","uvicorn","app.main:app","--host","0.0.0.0","--port","9000","--workers","1","--no-access-log"]'
