#!/bin/bash
# Checks for the Docker image-store migration (docs/HW3-M2-PRODUCTION-DOCKER-MIGRATION.md), run ON the Docker host.
# Every mode only READS, except `save`, which writes one archive under the directory you give it. Nothing here stops,
# restarts, recreates, prunes or removes anything, and no secret value is printed or stored (see docker_store_identity.py).
#
#   scripts/docker_store_check.sh inventory
#   scripts/docker_store_check.sh record <record.json>                       runtime configuration of the application container
#   scripts/docker_store_check.sh save <directory> [image]                   docker save + verify every blob + checksum
#   scripts/docker_store_check.sh verify <record.json> <config digest>       the post-migration checks; exit 1 on any failure
#   scripts/docker_store_check.sh guard running|none                         exit 1 unless no container is running (running) or exists
#                                                                            (none) AND nothing listens on the application port
#   scripts/docker_store_check.sh wait-docker [seconds]                      wait for the Docker daemon, at most this long (default 120)
#   scripts/docker_store_check.sh wait-health [seconds]                      wait for the application's /health, at most this long (default 300)
#   scripts/docker_store_check.sh same <file> <file>                         exit 1 unless the two files are byte-identical (and both exist)
#
# The last four are for chaining with && in the procedure, so a failed guard or a timeout stops the commands after it:
# nothing waits for ever, and a guard that cannot be evaluated (Docker not answering) FAILS rather than passing.
#
# TIME. Every Docker command here runs under `timeout` (DOCKER_TIMEOUT, default 20 s), and the two waits are loops on the
# WALL CLOCK (not a count of tries). When DEADLINE_CLOCK=forward|rollback is set, each of them is also held to the time left on
# that clock (docker_migration_clock.sh): with a forward clock that is spent or missing they fail at once and start nothing, so a
# `&&` chain stops. Every timeout, spent deadline and failed guard exits NONZERO.
#
# APP_CONTAINER (default document-storage-api), APP_IMAGE (default sandbox-api:latest) and APP_URL
# (default http://127.0.0.1:8000/health) can be set for another host.
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
IDENT="$HERE/docker_store_identity.py"
APP_CONTAINER=${APP_CONTAINER:-document-storage-api}
APP_IMAGE=${APP_IMAGE:-sandbox-api:latest}
APP_URL=${APP_URL:-http://127.0.0.1:8000/health}
APP_PORT=${APP_PORT:-8000}
SAVE_TIMEOUT=${SAVE_TIMEOUT:-900}
DOCKER_TIMEOUT=${DOCKER_TIMEOUT:-20}
CLOCK="$HERE/docker_migration_clock.sh"
if [ "$(id -u)" = 0 ]; then DOCKER=(docker); else DOCKER=(sudo docker); fi

fail=0
ok() { echo "PASS  $*"; }
bad() { echo "FAIL  $*"; fail=1; }
now() { local up; if read -r up _ < /proc/uptime 2> /dev/null; then echo "${up%%.*}"; else date +%s; fi; }
# Seconds left on the active deadline clock (a large number if none is set). Exit 1: that clock is spent or missing.
left() { [ -n "${DEADLINE_CLOCK:-}" ] || { echo 999999; return 0; }; bash "$CLOCK" left "$DEADLINE_CLOCK" 2> /dev/null; }
# One Docker command that cannot hang: at most DOCKER_TIMEOUT seconds and at most the time left on the deadline clock.
# Exit 124 on a timeout, 125 if the deadline was already spent (the command is not started). Both are failures.
dk() {
  local room limit; room=$(left) || { echo "FAIL  the $DEADLINE_CLOCK deadline is spent: not running docker $1" >&2; return 125; }
  limit=$DOCKER_TIMEOUT; [ "$room" -lt "$limit" ] && limit=$room
  timeout -k 2 "$limit" "${DOCKER[@]}" "$@"; local rc=$?
  [ "$rc" != 124 ] || echo "FAIL  docker $1 did not answer within ${limit}s" >&2
  return "$rc"
}
kind() { python3 "$IDENT" kind "$(dk info --format '{{.DriverStatus}}')"; }
image_id() { dk image inspect "$APP_IMAGE" --format '{{.Id}}' 2>/dev/null; }

case "${1:-}" in
  inventory)
    echo "host: $(hostname)   $(. /etc/os-release; echo "$ID $VERSION_ID")   $(uname -r)"
    echo "docker: $(dk version --format '{{.Server.Version}}')   compose: $(dk compose version --short)"
    echo "image store: $(kind)   $(dk info --format 'driver={{.Driver}} root={{.DockerRootDir}}')"
    echo "daemon.json: $([ -e /etc/docker/daemon.json ] && echo present || echo absent)   service overrides: $(ls /etc/systemd/system/docker.service.d 2>/dev/null | wc -l)"
    echo "containers: $(dk ps -a --format '{{.Names}} ({{.Status}})' | tr '\n' ' ')"
    echo "images: $(dk image ls --no-trunc --format '{{.Repository}}:{{.Tag}} {{.ID}}' | tr '\n' ';')"
    echo "application image: $(image_id)"
    dk image inspect "$APP_IMAGE" --format 'top-level object: {{with .Descriptor}}{{.mediaType}} {{.digest}}{{else}}(classic store: none){{end}}   platform: {{.Os}}/{{.Architecture}}'
    echo "writable-layer changes of $APP_CONTAINER: $(dk diff "$APP_CONTAINER" | tr '\n' ' ')"
    echo "free on /: $(df -h --output=avail / | tail -n1 | tr -d ' ')"
    ;;
  record)
    out=${2:?output file}; umask 077
    dk inspect "$APP_CONTAINER" | python3 "$IDENT" summary > "$out" && echo "runtime record written to $out (mode 600, no secret values, keep it out of Git)"
    ;;
  save)
    dir=${2:?directory}; image=${3:-$APP_IMAGE}
    case "$(readlink -f "$dir")" in /var/lib/docker* | /var/lib/containerd*) echo "REFUSED: not inside Docker's own storage" >&2; exit 2 ;; esac
    umask 077; mkdir -p "$dir"; name=$(echo "$image" | tr '/:@' '___')
    timeout "$SAVE_TIMEOUT" "${DOCKER[@]}" save "$image" -o "$dir/$name.tar" || { echo "docker save failed or took longer than ${SAVE_TIMEOUT}s" >&2; exit 1; }
    python3 "$IDENT" archive "$dir/$name.tar" | tee "$dir/$name.report.json"; rc=${PIPESTATUS[0]}
    (cd "$dir" && sha256sum "$name.tar" | tee "$name.tar.sha256")
    [ "$rc" = 0 ] && echo "archive verified: every blob hashes to its own name" || { echo "ARCHIVE NOT VERIFIED" >&2; exit 1; }
    ;;
  verify)
    record=${2:?record file}; want=${3:?expected image configuration digest}
    [ "$(kind)" = classic ] && ok "classic image store is active" || bad "the containerd image store is still active"
    got=$(image_id); [ "$got" = "$want" ] && ok "image ID equals the verified configuration digest" || bad "image ID is '$got', expected $want"
    dk image inspect "$APP_IMAGE" --format '{{.Os}}/{{.Architecture}}' 2>/dev/null | grep -qx linux/amd64 && ok "platform linux/amd64" || bad "platform is not linux/amd64"
    state=$(dk inspect "$APP_CONTAINER" --format '{{.State.Status}} {{.Image}}' 2>/dev/null)
    [ "$state" = "running $want" ] && ok "the application container is running that image" || bad "container state/image: '$state'"
    [ "$(dk ps -q | wc -l)" = 1 ] && ok "exactly one container is running" || bad "the number of running containers is not 1"
    salt=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["salt"])' "$record")
    after=$(mktemp); trap 'rm -f "$after"' EXIT
    dk inspect "$APP_CONTAINER" | python3 "$IDENT" summary --salt "$salt" > "$after"
    if python3 "$IDENT" compare "$record" "$after" > /dev/null; then ok "runtime configuration is unchanged"; else bad "runtime configuration differs from the record"; python3 "$IDENT" compare "$record" "$after"; fi
    cap=5; if room=$(left); then [ "$room" -lt "$cap" ] && cap=$room; else cap=0; fi
    [ "$cap" -gt 0 ] && [ "$(curl -s -m "$cap" "$APP_URL")" = '{"status":"ok"}' ] && ok "health answers ok" || bad "health does not answer ok (or the deadline is spent)"
    echo; [ "$fail" = 0 ] && echo "ALL CHECKS PASSED" || echo "CHECKS FAILED: do not continue; follow the rollback"
    exit "$fail"
    ;;
  guard)
    mode=${2:?running or none}; flag=-q; [ "$mode" = none ] && flag=-aq
    case "$mode" in running | none) ;; *) echo "guard needs running or none" >&2; exit 2 ;; esac
    containers=$(dk ps $flag 2> /dev/null) || { echo "FAIL  Docker does not answer, so the guard cannot be evaluated"; exit 1; }
    count=$(printf '%s' "$containers" | grep -c .); listeners=$(ss -ltnH "sport = :$APP_PORT" 2> /dev/null | grep -c .)
    if [ "$count" = 0 ] && [ "$listeners" = 0 ]; then echo "PASS  guard $mode: no container ($mode) and nothing listening on $APP_PORT"; exit 0; fi
    echo "FAIL  guard $mode: containers=$count listeners_on_$APP_PORT=$listeners. Do not start anything."; exit 1
    ;;
  wait-docker)
    secs=${2:-120}; room=$(left) || { echo "FAIL  the $DEADLINE_CLOCK deadline is spent: not waiting for Docker" >&2; exit 1; }
    [ "$room" -lt "$secs" ] && secs=$room
    end=$(( $(now) + secs ))
    while :; do
      dk info > /dev/null 2>&1 && { echo "PASS  Docker answers"; exit 0; }
      remaining=$(( end - $(now) )); [ "$remaining" -gt 0 ] || break
      sleep 1
    done
    echo "FAIL  Docker did not answer within ${secs}s (wall clock)" >&2; exit 1
    ;;
  wait-health)
    secs=${2:-300}; room=$(left) || { echo "FAIL  the $DEADLINE_CLOCK deadline is spent: not waiting for health" >&2; exit 1; }
    [ "$room" -lt "$secs" ] && secs=$room
    end=$(( $(now) + secs ))
    while :; do
      remaining=$(( end - $(now) )); [ "$remaining" -gt 0 ] || break
      cap=3; [ "$remaining" -lt "$cap" ] && cap=$remaining
      [ "$(curl -s -m "$cap" "$APP_URL")" = '{"status":"ok"}' ] && { echo "PASS  health ok"; exit 0; }
      sleep 1
    done
    echo "FAIL  health did not become ok within ${secs}s (wall clock)" >&2; exit 1
    ;;
  same)
    [ -f "${2:-}" ] && [ -f "${3:-}" ] && cmp -s "$2" "$3" && { echo "PASS  $2 and $3 are identical"; exit 0; }
    echo "FAIL  $2 and $3 differ or one is missing" >&2; exit 1
    ;;
  *) sed -n '2,21p' "$0"; exit 2 ;;
esac
