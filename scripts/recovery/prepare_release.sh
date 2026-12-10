#!/bin/bash
# Register an image on the disposable VM as a rehearsal release: (optionally) load it from an archive, check its
# identity, push it to the rehearsal registry, and write its manifest and origin evidence with scripts.rehearsal_manifest.
#   prepare_release.sh <bundle name> <image tag> <expected image id> <commit> <branch> <archive file> [load]
# Nothing here claims a GitHub run: the origin says manual_rehearsal and the run fields are a local build number.
. "$(dirname "$0")/common.sh"
name=${1:?bundle name} tag=${2:?image tag} want=${3:?expected image id} commit=${4:?commit} branch=${5:?branch} archive=${6:?archive}
if ! sudo docker ps --format '{{.Names}}' | grep -qx rehearsal-registry; then
  sudo docker start rehearsal-registry > /dev/null; sleep 4
fi
curl -sf -m 5 http://127.0.0.1:5000/v2/_catalog > /dev/null || { echo "the rehearsal registry does not answer" >&2; exit 3; }
if [ "${7:-}" = load ]; then
  [ "$(sudo docker info -f '{{.Driver}}')" = overlay2 ] || { echo "not the classic image store" >&2; exit 3; }
  gunzip -c "$archive" | sudo docker load 2>&1 | tail -1
fi
got=$(sudo docker image inspect "$tag" --format '{{.Id}}')
[ "$got" = "$want" ] || { echo "image id is $got, expected $want" >&2; exit 4; }
echo "image id verified: $got"
sudo docker push "$tag" 2>&1 | tail -2
digest=$(sudo docker image inspect "$tag" --format '{{range .RepoDigests}}{{println .}}{{end}}' | grep "^$REPO@" | head -n1)
[ -n "$digest" ] || { echo "no registry digest recorded" >&2; exit 5; }
echo "registry reference: $digest"
# The smoke test (smoke.sh, run with SMOKE_REPORT set) must have been executed on this image first; its receipt is required.
smoke=${SMOKE_REPORT:?run smoke.sh on this image with SMOKE_REPORT set, then pass the same file here}
cd "$SANDBOX" && python3 -m scripts.rehearsal_manifest --reference "$digest" --tested-image-id "$got" --smoke-report "$smoke" --archive "$archive" \
  --commit "$commit" --branch "$branch" --out "$REC/bundles/$name" --docker-sudo
echo "$digest" > "$REC/bundles/$name/reference.txt"
