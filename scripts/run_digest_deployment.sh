#!/bin/sh
set -eu

mode=${1-}
bundle=${2-}
repository=${3-}
deployment_id=${4-}
failure_kind=${5-}

case "$mode" in
  deploy|finalize|fail|recover) ;;
  *) echo "invalid deployment mode" >&2; exit 2 ;;
esac
case "$repository" in
  ghcr.io/*/*) ;;
  *) echo "invalid authorized image repository" >&2; exit 2 ;;
esac
case "$deployment_id" in
  ''|*[!A-Za-z0-9_.-]*) echo "invalid deployment ID" >&2; exit 2 ;;
esac
case "$bundle" in
  .document-storage-m2/releases/*) ;;
  *) echo "invalid deployment bundle path" >&2; exit 2 ;;
esac

cd "$HOME/$bundle"

if [ "$mode" = fail ]; then
  case "$failure_kind" in
    public_https|gateway_enforcement|public_port_exposure|finalization|workflow_interrupted|cancelled) ;;
    *) echo "invalid external failure kind" >&2; exit 2 ;;
  esac
  set -- --registry-auth-stdin --failure-kind "$failure_kind"
elif [ "$mode" = finalize ]; then
  # Only the protected deployment workflow calls this script, after its own external checks passed.
  set -- --external-checks-source protected_workflow
else
  set -- --registry-auth-stdin
fi

# The optional Slack bot runs only when its env file exists on the host (infra/lab/slack.env.example). Every mode
# gets the same answer, so a deployment, its finalization and its rollback agree on which services the release has.
if [ -f "$HOME/sandbox/slack.env" ]; then
  set -- "$@" --slack-env "$HOME/sandbox/slack.env"
fi

exec python3 -m scripts.deploy_release "$mode" \
  --manifest release-manifest.json \
  --trusted-origin trusted-origin.json \
  --compose-file compose.production.yaml \
  --runtime-env "$HOME/sandbox/.env" \
  --agent-env "$HOME/sandbox/agent.env" \
  --secrets-dir "$HOME/sandbox/secrets" \
  --state-dir "$HOME/sandbox/.release-state" \
  --authorized-image-repository "$repository" \
  --deployment-id "$deployment_id" \
  --docker-sudo "$@"
