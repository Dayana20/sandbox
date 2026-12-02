#!/bin/bash
# Rehearse the production Docker image-store migration (containerd image store -> classic overlay2) in an ISOLATED
# engine, never on a real host. It runs its own containerd and its own dockerd from a throwaway directory (static
# binaries of the production Docker version), with its own socket and data root, a bridge address range of its own and
# no firewall changes. It never talks to the default Docker socket and refuses to run on the production or the
# disposable VM. See docs/HW3-M2-PRODUCTION-DOCKER-MIGRATION.md.
#
#   sudo M1_SOURCE=<dir> scripts/rehearse_docker_store_migration.sh run-all     the whole rehearsal, one report
#   sudo scripts/rehearse_docker_store_migration.sh cleanup                     remove the engine and its directory
#
# Single phases (run-all uses them): fetch | up | down | status | build | identity <ref> | switch-classic |
#   switch-containerd | forget-setting | tool-check
#
# M1_SOURCE is a directory with the M1 source (git archive of the deployed commit), its compose.yaml, a SYNTHETIC .env and
# a secrets/ directory. Nothing from production is copied. The report is $RH/evidence.txt (default $RH=/tmp/docker-store-rehearsal).
#
# What the rehearsal found that the plan depends on:
#   * Removing daemon.json does NOT bring the containerd store back once the data root holds overlay2 content (Docker 29
#     keeps overlay2); the rollback must set "containerd-snapshotter": true explicitly (switch-containerd).
#   * After the switch the classic engine shows no containers and no images: the containerd-store ones are invisible,
#     not deleted, so Compose cannot recreate or remove them; the same is true the other way round.
set -uo pipefail

RH=${RH:-/tmp/docker-store-rehearsal}
DOCKER_VERSION=${DOCKER_VERSION:-29.9.3}
COMPOSE_VERSION=${COMPOSE_VERSION:-5.7.1}
BUILDX_VERSION=${BUILDX_VERSION:-0.39.1}   # production builds with BuildKit through buildx; Compose needs the plugin to do the same
HERE=$(cd "$(dirname "$0")" && pwd)
BIN=$RH/docker
SOCK=$RH/docker.sock
CSOCK=$RH/containerd.sock
ETC=$RH/etc-docker
LOGS=$RH/logs
export DOCKER_CONFIG=$RH/dockercfg
export PATH=$BIN:$PATH

die() { echo "REFUSED: $*" >&2; exit 2; }

# --- guards: this script may only ever drive its own throwaway engine -------------------------------------------------
[ "$(id -u)" = 0 ] || die "run as root (it starts a container engine)"
case "$RH" in /tmp/?*) ;; *) die "RH must be a directory under /tmp (got $RH)" ;; esac
case "$(hostname)" in dsam2lab* | document-storage-api*) die "this is the production or the disposable VM" ;; esac
unset DOCKER_HOST DOCKER_CONTEXT
mkdir -p "$RH" "$LOGS" "$ETC" "$DOCKER_CONFIG/cli-plugins" "$RH/ev"
touch "$RH/.rehearsal-engine"

D() { "$BIN/docker" -H "unix://$SOCK" "$@"; }
CTR() { "$BIN/ctr" --address "$CSOCK" -n moby "$@"; }
chk() { DOCKER_HOST="unix://$SOCK" bash "$HERE/docker_store_check.sh" "$@"; }
say() { printf '%s\n' "$*" | tee -a "$RH/evidence.txt"; }
alive() { [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }
FAILS=0
check() { if eval "$2" > /dev/null 2>&1; then say "PASS  $1"; else say "FAIL  $1"; FAILS=$((FAILS + 1)); fi; }
now() { date +%s.%N; }
el() { python3 -c "print(round($2-$1,1))"; }
wait_health() { for _ in $(seq 1 120); do [ "$(curl -s -m 3 http://127.0.0.1:8000/health)" = '{"status":"ok"}' ] && return 0; sleep 0.5; done; return 1; }

fetch() {
  [ -x "$BIN/dockerd" ] || curl -fsSL "https://download.docker.com/linux/static/stable/x86_64/docker-$DOCKER_VERSION.tgz" | tar xz -C "$RH"
  for plugin in "compose:https://github.com/docker/compose/releases/download/v$COMPOSE_VERSION/docker-compose-linux-x86_64" \
                "buildx:https://github.com/docker/buildx/releases/download/v$BUILDX_VERSION/buildx-v$BUILDX_VERSION.linux-amd64"; do
    file=$DOCKER_CONFIG/cli-plugins/docker-${plugin%%:*}
    [ -x "$file" ] || { curl -fsSL -o "$file" "${plugin#*:}" && chmod +x "$file"; }
  done
  say "engine: $("$BIN/dockerd" --version) | containerd $("$BIN/containerd" --version | awk '{print $3}') | runc $("$BIN/runc" --version | head -1 | awk '{print $3}') | compose $("$DOCKER_CONFIG/cli-plugins/docker-compose" version --short) | buildx $("$DOCKER_CONFIG/cli-plugins/docker-buildx" version | awk '{print $2}')"
}

start_containerd() {
  alive "$RH/containerd.pid" && return 0
  mkdir -p "$RH/containerd/root" "$RH/containerd/state"
  nohup "$BIN/containerd" --root "$RH/containerd/root" --state "$RH/containerd/state" --address "$CSOCK" > "$LOGS/containerd.log" 2>&1 &
  echo $! > "$RH/containerd.pid"
  for _ in $(seq 1 30); do [ -S "$CSOCK" ] && break; sleep 1; done
  [ -S "$CSOCK" ] || die "containerd did not start"
}

start_dockerd() {
  alive "$RH/dockerd.pid" && return 0
  local cfg=(); [ -f "$ETC/daemon.json" ] && cfg=(--config-file "$ETC/daemon.json")
  nohup "$BIN/dockerd" --data-root "$RH/data" --exec-root "$RH/exec" --pidfile "$RH/dockerd.pid" -H "unix://$SOCK" \
    --containerd "$CSOCK" --iptables=false --ip6tables=false --bip 172.31.250.1/24 "${cfg[@]}" > "$LOGS/dockerd.log" 2>&1 &
  for _ in $(seq 1 60); do D info > /dev/null 2>&1 && break; sleep 1; done
  D info > /dev/null 2>&1 || { tail -n 20 "$LOGS/dockerd.log" >&2; die "dockerd did not start"; }
}

stop_dockerd() {
  alive "$RH/dockerd.pid" || return 0
  kill -TERM "$(cat "$RH/dockerd.pid")"
  for _ in $(seq 1 60); do alive "$RH/dockerd.pid" || break; sleep 1; done
  alive "$RH/dockerd.pid" && die "the rehearsal dockerd did not stop"
}

stop_containerd() { alive "$RH/containerd.pid" || return 0; kill -TERM "$(cat "$RH/containerd.pid")"; sleep 2; }

store() { D info --format 'driver={{.Driver}} status={{.DriverStatus}} root={{.DockerRootDir}}'; }
store_kind() { python3 "$HERE/docker_store_identity.py" kind "$(D info --format '{{.DriverStatus}}')"; }

# The production switch is: write /etc/docker/daemon.json, restart Docker. containerd keeps running (it is a system service).
set_store() { # classic | containerd
  local value=false; [ "$1" = containerd ] && value=true
  start_containerd; stop_dockerd
  printf '{\n  "features": {\n    "containerd-snapshotter": %s\n  }\n}\n' "$value" > "$ETC/daemon.json"
  start_dockerd; say "after the setting containerd-snapshotter=$value: $(store)"
}

identity() {
  local ref=$1
  D image inspect "$ref" | python3 -c '
import json,sys
d=json.load(sys.stdin)[0]; desc=d.get("Descriptor") or {}
print("  Id (what docker and the release verifier read) :", d["Id"])
print("  RepoTags / RepoDigests                          :", d.get("RepoTags"), d.get("RepoDigests"))
print("  top-level object (containerd store only)        :", desc.get("mediaType"), desc.get("digest"))
print("  platform / rootfs layers                        :", d.get("Os") + "/" + d.get("Architecture"), len(d["RootFS"].get("Layers", [])))'
  if [ "$(store_kind)" = containerd ]; then
    CTR content get "$(D image inspect "$ref" --format '{{.Descriptor.digest}}')" | python3 -c '
import json,sys,subprocess,os
top=json.load(sys.stdin)
for m in top.get("manifests", []):
    p=m.get("platform") or {}
    kind=(m.get("annotations") or {}).get("vnd.docker.reference.type", "image")
    line="    "+kind.ljust(20)+m["digest"]+" "+str(p.get("os"))+"/"+str(p.get("architecture"))
    if kind=="image":
        out=subprocess.run([os.environ["CTRBIN"],"--address",os.environ["CSOCK"],"-n","moby","content","get",m["digest"]],capture_output=True,text=True).stdout
        line+="  -> config "+json.loads(out)["config"]["digest"]
    print(line)'
  fi
}
export CTRBIN="$BIN/ctr" CSOCK

containerd_config_digest() { # the amd64 image manifest's config digest, read from containerd's own content store
  CTR content get "$(D image inspect "$1" --format '{{.Descriptor.digest}}')" | python3 -c '
import json,sys,subprocess,os
top=json.load(sys.stdin)
for m in top.get("manifests", [top]):
    if (m.get("platform") or {}).get("architecture") == "amd64" or "config" in top:
        d=m if "config" in m else json.loads(subprocess.run([os.environ["CTRBIN"],"--address",os.environ["CSOCK"],"-n","moby","content","get",m["digest"]],capture_output=True,text=True).stdout)
        print(d["config"]["digest"]); break'
}

build() {
  : "${M1_SOURCE:?M1_SOURCE must hold the M1 source (git archive of the deployed commit) with compose.yaml, a synthetic .env and secrets/}"
  # The engine has no firewall or NAT rules (so nothing it does can touch the host's network), which leaves a build
  # container without internet. Only the BUILD step gets host networking through an override; the application is then
  # started from the unmodified production compose.yaml, without building.
  printf 'services:\n  api:\n    build:\n      network: host\n' > "$RH/build-override.yaml"
  (cd "$M1_SOURCE" && D compose -p sandbox -f compose.yaml -f "$RH/build-override.yaml" build 2>&1 | tail -n 3 &&
    D compose -p sandbox up -d --no-build 2>&1 | tail -n 2)
}

tool_check() { # the release tool's own image checks against whichever store is active
  mkdir -p "$RH/shim"; printf '#!/bin/sh\nexec %s -H unix://%s "$@"\n' "$BIN/docker" "$SOCK" > "$RH/shim/docker"; chmod +x "$RH/shim/docker"
  PATH="$RH/shim:$PATH" python3 - "$1" "$HERE/.." <<'PY'
import json, sys, tempfile
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[2])
from scripts.deploy_release import CommandRunner, Docker, DeploymentError, preserve_legacy_image, verify_image, verify_rollback_image
want = sys.argv[1]
docker = Docker(CommandRunner(), Path(tempfile.mkdtemp()), sudo=False, timeout=60)
image_id = json.loads(docker.run("image", "inspect", "sandbox-api:latest").stdout)[0]["Id"]
print(f"  Docker's image ID {image_id[:19]}...  verified configuration digest {want[:19]}...")
manifest = SimpleNamespace(image_id=want, image_reference="sandbox-api:latest", git_commit_sha="0" * 40)
try:
    verify_image(docker, manifest); print("  verify_image (registry releases): passed")
except DeploymentError as exc:
    print(f"  verify_image (registry releases) refuses: {exc}")
try:
    target = preserve_legacy_image(docker, SimpleNamespace(deployment_id="rehearsal"), {"image_id": image_id, "image_reference": "sandbox-api",
             "container_id": "x", "compose_project": "sandbox", "compose_service": "api", "revision": None}, {"compatibility_id": "x"}, {})
    ref, source = verify_rollback_image(docker, target); print(f"  legacy M1 rollback target: preserved as {ref} and verified from the {source} store")
except DeploymentError as exc:
    print(f"  legacy M1 rollback target refused: {exc}")
PY
}

run_all() {
  : "${M1_SOURCE:?set M1_SOURCE}"
  : > "$RH/evidence.txt"; FAILS=0
  fetch; start_containerd; start_dockerd
  say; say "== 1. The production starting point: no daemon.json, the containerd image store"
  say "$(store)"; check "no daemon.json" "[ ! -e '$ETC/daemon.json' ]"; check "containerd image store active" "[ \"\$(store_kind)\" = containerd ]"
  say; say "== 2. The stand-in M1 application (the M1 Dockerfile and compose.yaml, built with BuildKit like production)"
  build; check "application healthy" wait_health
  say; say "== 3. Every identifier of the image under the containerd store"
  identity sandbox-api:latest | tee -a "$RH/evidence.txt"
  ORIG_ID=$(D image inspect sandbox-api:latest --format '{{.Id}}'); CFG=$(containerd_config_digest sandbox-api:latest)
  say "  configuration digest read from containerd's content store: $CFG"
  check "Docker's image ID is NOT the configuration digest (the incompatibility)" "[ '$ORIG_ID' != '$CFG' ]"
  say; say "== 4. Inventory and runtime record (scripts/docker_store_check.sh)"
  chk inventory | tee -a "$RH/evidence.txt"; chk record "$RH/ev/record.json" | tee -a "$RH/evidence.txt"
  say; say "== 5. Export and independent verification of the archive"
  chk save "$RH/archive" | grep -v '^ *"' | tee -a "$RH/evidence.txt"
  ARCH_CFG=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["config_digests"][0])' "$RH/archive/sandbox-api_latest.report.json")
  check "the archive's configuration digest equals the one read from containerd" "[ '$ARCH_CFG' = '$CFG' ]"
  say; say "== 6. The release tool's own checks, containerd store"; tool_check "$ARCH_CFG" | tee -a "$RH/evidence.txt"
  say; say "== 7. The maintenance operation, timed (laptop-class engine, NOT the production host)"
  T0=$(now); D stop -t 30 document-storage-api > /dev/null; T1=$(now)
  check "application stopped by hand (exit 0)" "[ \"\$(D inspect document-storage-api --format '{{.State.Status}} {{.State.ExitCode}}')\" = 'exited 0' ]"
  set_store classic; T2=$(now)
  check "classic overlay2 active" "[ \"\$(store_kind)\" = classic ]"
  check "the classic engine sees no containers and no images (the old ones are invisible, not deleted)" "[ \"\$(D ps -aq | wc -l)\" = 0 ] && [ \"\$(D image ls -q | wc -l)\" = 0 ]"
  D load -i "$RH/archive/sandbox-api_latest.tar" > /dev/null; T3=$(now)
  check "loaded image ID equals the verified configuration digest" "[ \"\$(D image inspect sandbox-api:latest --format '{{.Id}}')\" = '$ARCH_CFG' ]"
  (cd "$M1_SOURCE" && D compose -p sandbox up -d --no-build > /dev/null 2>&1); T4=$(now)
  wait_health; T5=$(now)
  say "  stage timings (s): stop app $(el "$T0" "$T1") | switch store (stop dockerd, write setting, start dockerd) $(el "$T1" "$T2") | load archive $(el "$T2" "$T3") | recreate $(el "$T3" "$T4") | until /health ok $(el "$T4" "$T5") | TOTAL $(el "$T0" "$T5")"
  say; say "== 8. Verification after the migration (scripts/docker_store_check.sh verify)"
  chk verify "$RH/ev/record.json" "$ARCH_CFG" > "$RH/ev/verify.txt" 2>&1; verify_rc=$?; tee -a "$RH/evidence.txt" < "$RH/ev/verify.txt"
  check "verify mode passed" "[ $verify_rc = 0 ]"
  say; say "== 9. The release tool's own checks, classic store"; tool_check "$ARCH_CFG" | tee -a "$RH/evidence.txt"
  say; say "== 10. Rollback: stop the new application by hand, set containerd-snapshotter=true, start the ORIGINAL container"
  D stop -t 30 document-storage-api > /dev/null; set_store containerd
  check "containerd store active again" "[ \"\$(store_kind)\" = containerd ]"
  check "the original image is back with its original ID" "[ \"\$(D image inspect sandbox-api:latest --format '{{.Id}}')\" = '$ORIG_ID' ]"
  check "the original container is back, stopped" "[ \"\$(D inspect document-storage-api --format '{{.State.Status}} {{.Image}}')\" = 'exited $ORIG_ID' ]"
  D start document-storage-api > /dev/null; check "the original application is healthy" wait_health
  salt=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["salt"])' "$RH/ev/record.json")
  D inspect document-storage-api | python3 "$HERE/docker_store_identity.py" summary --salt "$salt" > "$RH/ev/after-rollback.json"
  check "runtime configuration identical to the original record" "python3 '$HERE/docker_store_identity.py' compare '$RH/ev/record.json' '$RH/ev/after-rollback.json'"
  say; say "== 11. The release tool's own checks, containerd store again (production's state today)"; tool_check "$ARCH_CFG" | tee -a "$RH/evidence.txt"
  say; say "== 12. Removing daemon.json is NOT a rollback once overlay2 content exists"
  D stop -t 30 document-storage-api > /dev/null; set_store classic > /dev/null
  D stop -t 30 document-storage-api > /dev/null; stop_dockerd; rm -f "$ETC/daemon.json"; start_dockerd; say "after removing daemon.json: $(store)"
  check "without the setting the engine stays on overlay2" "[ \"\$(store_kind)\" = classic ]"
  say; say "== 13. Forward again after a rollback: nothing was lost, nothing auto-started"
  set_store classic > /dev/null; check "the migrated container is back, stopped, not auto-started" "[ \"\$(D ps -q | wc -l)\" = 0 ] && [ \"\$(D ps -aq | wc -l)\" = 1 ]"
  D start document-storage-api > /dev/null; check "migrated application healthy again" wait_health
  say; say "RESULT: $([ "$FAILS" = 0 ] && echo 'all checks passed' || echo "$FAILS check(s) FAILED")"
  return "$FAILS"
}

cleanup() {
  [ -f "$RH/.rehearsal-engine" ] || die "$RH is not a rehearsal directory"
  stop_dockerd; stop_containerd
  pgrep -f "$RH/docker/(dockerd|containerd)" > /dev/null && die "a rehearsal engine process is still running"
  ip link show docker0 > /dev/null 2>&1 && ip link delete docker0
  for m in $(findmnt -rn -o TARGET | grep "^$RH/" | sort -r); do umount -l "$m"; done
  rm -rf "$RH" && echo "removed $RH"
}

case "${1:-}" in
  fetch) fetch ;;
  up) fetch > /dev/null; start_containerd; start_dockerd; say "engine up: $(store)" ;;
  down) stop_dockerd; stop_containerd; say "engine down" ;;
  status) store; D ps -a --format 'container {{.Names}} | {{.Image}} | {{.Status}}'; D image ls --no-trunc --format 'image {{.Repository}}:{{.Tag}} {{.ID}}' ;;
  build) build ;;
  identity) identity "${2:?image reference}" ;;
  switch-classic) set_store classic ;;
  switch-containerd) set_store containerd ;;
  forget-setting) start_containerd; stop_dockerd; rm -f "$ETC/daemon.json"; start_dockerd; say "after removing daemon.json: $(store)" ;;
  tool-check) tool_check "${2:?expected configuration digest}" ;;
  run-all) run_all ;;
  cleanup) cleanup ;;
  *) sed -n '2,22p' "$0"; exit 2 ;;
esac
