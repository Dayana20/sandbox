#!/bin/sh
# Write the cloud-init document exactly as a disposable environment builds it,
# using the example variables. No credentials and no OCI calls are needed.
# Usage: render_cloud_init.sh <output-file>
set -eu

output=${1:?usage: render_cloud_init.sh <output-file>}
environment=$(cd "$(dirname "$0")/../envs/disposable" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export TF_DATA_DIR="$work/data"

terraform -chdir="$environment" init -input=false -lockfile=readonly \
  -backend-config="path=$work/unused.tfstate" > /dev/null
echo 'base64encode(local.user_data)' \
  | terraform -chdir="$environment" console \
      -var-file=terraform.tfvars.example -var cost_and_quota_reviewed=true \
  | tr -d '"\n' | base64 -d > "$output"
head -n 1 "$output" | grep -qx '#cloud-config'
