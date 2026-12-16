#!/usr/bin/env bash
# Rehearse Stage 1F on one capped "VM": a Docker-in-Docker host limited to
# 952 MiB of memory and 2 GiB of swap, as production is, with its own registry
# and PostgreSQL. Nothing leaves this machine except image and package pulls.
#
#   tests/stack/host/run.sh [work-directory]      (about 15 minutes)
#
# Needs Docker with privileged containers, Git, Python 3, and the Milestone 1
# commit locally (origin/hw3-milestone1). It runs, in order: Milestone 1, the
# configuration transition, releases, failures and rollbacks (releases.sh), the
# end-to-end checks (functional.sh, tests/stack/verify.py), load and large
# uploads (load.sh), and prints the memory measured throughout.
#
# Not covered: OCI, the VM's CPU (an E2.1.Micro is far slower), real providers,
# a real model, GHCR, and the GitHub workflows.
set -euo pipefail

root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
work=${1:-$(mktemp -d)}
host=dsa-stack-host
m1=483e58ca934857cd6d615632a0aec3dab0b7be92
mkdir -p "$work/images" "$work/out"
cd "$root"

# Git Bash on Windows rewrites /paths given to docker.
export MSYS_NO_PATHCONV=1
native() { if command -v cygpath >/dev/null; then cygpath -w "$1"; else printf '%s' "$1"; fi; }
in_host() { docker exec "$host" "$@"; }

revision() { printf "$1%.0s" $(seq 1 40); }
source_label=org.opencontainers.image.source=https://github.com/Dayana20/sandbox
echo "== building release images A and B, a broken one, and Milestone 1"
docker build -q --label "org.opencontainers.image.revision=$(revision a)" --label "$source_label" -t dsa:a . >/dev/null
docker build -q --label "org.opencontainers.image.revision=$(revision e)" --label "$source_label" -t dsa:b . >/dev/null
printf 'FROM dsa:a\nCMD ["python","-c","raise SystemExit(1)"]\n' |
  docker build -q --label "org.opencontainers.image.revision=$(revision f)" -t dsa:broken - >/dev/null
git archive "$m1" | docker build -q -t dsa:m1 - >/dev/null
docker pull -q registry:2 >/dev/null
for name in a b broken m1; do docker save -o "$(native "$work/images/$name.tar")" "dsa:$name"; done
docker save -o "$(native "$work/images/registry.tar")" registry:2

# The working tree, with LF endings applied inside the host.
git ls-files -co --exclude-standard | tar --force-local -cf "$work/tree.tar" -T -
git show "$m1:compose.yaml" > "$work/m1-compose.yaml"
for script in tests/stack/host/*.sh; do tr -d '\r' < "$script" > "$work/$(basename "$script")"; done

echo "== starting the capped host"
docker rm -f "$host" >/dev/null 2>&1 || true
docker volume rm -f "$host-docker" >/dev/null 2>&1 || true
docker run -d --privileged --name "$host" --memory=952m --memory-swap=3000m -e DOCKER_TLS_CERTDIR= \
  -v "$(native "$work"):/host" -v "$host-docker:/var/lib/docker" docker:29-dind >/dev/null
until in_host docker info >/dev/null 2>&1; do read -r -t 2 _ <> <(:) || true; done
in_host sh -c 'apk add -q --no-cache bash && bash /host/setup.sh'

status=0
stage() { # name, script
  echo "== $1"
  docker exec -d "$host" sh /host/sample.sh "/host/out/mem-$1.txt"
  in_host bash "/host/$2" > "$work/out/$1.log" 2>&1 || status=1
  in_host touch /tmp/stop-sampling
  grep -E '^FAIL|release scenarios|checks passed' "$work/out/$1.log" || true
}
stage releases releases.sh
stage functional functional.sh
stage load load.sh
grep -E '^\| |Planned|HTTP|oom=|rejected_overloaded' "$work/out/load.log" || true
python3 -I tests/stack/host/memory.py "$work/out" 2>/dev/null ||
  python -I tests/stack/host/memory.py "$(native "$work/out")"
echo "logs and results: $work/out (remove the host with: docker rm -f $host; docker volume rm $host-docker)"
exit $status
