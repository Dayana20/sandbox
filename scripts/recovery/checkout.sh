#!/bin/bash
# Move the host's checkout (the deployment tooling and compose files; never the settings, which are untracked) to the
# commit of the release being deployed. Fetches that one commit (depth 1) and refuses unless it is exactly the commit
# asked for, or if a tracked file was modified on the host.
#   checkout.sh <repository url or bundle> <branch> <full commit sha>
. "$(dirname "$0")/common.sh"
source=${1:?repository} branch=${2:?branch} commit=${3:?commit}
cd "$SANDBOX" || exit 1
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "tracked files are modified on the host; refusing" >&2; git status --short --untracked-files=no | head -5; exit 3; }
before=$(git rev-parse HEAD)
git fetch -q --depth=1 "$source" "refs/heads/$branch" 2>&1 | tail -2
[ "$(git rev-parse FETCH_HEAD)" = "$commit" ] || { echo "the fetched commit is $(git rev-parse FETCH_HEAD), not $commit; refusing" >&2; exit 4; }
git checkout -q "$commit" && echo "checkout moved $before -> $(git rev-parse HEAD)"
echo "== files that differ between the two commits and matter to a release:"
git diff --stat "$before" "$commit" -- compose.production.yaml compose.data.yaml compose.yaml scripts/deploy_release.py scripts/release_manifest.py scripts/rehearsal_manifest.py migrations Dockerfile 2>/dev/null | tail -3
echo "(none above = identical)"
