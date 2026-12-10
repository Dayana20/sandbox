#!/bin/bash
# Wall-clock deadlines for the Docker image-store migration (docs/HW3-M2-PRODUCTION-DOCKER-MIGRATION.md, 7.2 and 8), run ON the
# Docker host. It holds two SEPARATE clocks, so a forward deadline can never take time away from, or block, the rollback:
#
#   forward   900 s (15 minutes) from `start forward`. HARD: once it is spent, nothing new starts and every command fails.
#   rollback  1500 s (25 minutes) from `start rollback`. INFORMATIONAL: it never refuses and never shortens anything. Every
#             rollback operation keeps its own full limit whatever is left of the budget (a host that is down must be brought
#             back), and past the budget the output says OVER BUDGET (the owner's decision; the boot-volume backup is the
#             last resort).
#
#   docker_migration_clock.sh start  <forward|rollback> [seconds]      begin a clock (refuses if one is running: use reset)
#   docker_migration_clock.sh reset  <forward|rollback>                move the old clock and its log aside, to begin again
#   docker_migration_clock.sh left   <forward|rollback>                seconds left (exit 1 when a forward clock is spent or missing)
#   docker_migration_clock.sh stage  <forward|rollback> <label>        record the elapsed time at a stage (exit 1 when forward is spent)
#   docker_migration_clock.sh run    <forward|rollback> <label> <max seconds> <command...>
#                                                                      run one command for at most <max> (forward: and at most the time
#                                                                      left; rollback: always the full <max>); a timeout or a spent
#                                                                      forward clock is a NONZERO exit, so a `&&` chain stops
#   docker_migration_clock.sh show   <forward|rollback>                print the clock and its log
#
# Time is the host's monotonic uptime in whole seconds (so a changed wall clock does not matter). A reboot is detected by the Linux
# BOOT ID (/proc/sys/kernel/random/boot_id), saved with the clock and compared on every use; uptime going backwards is the fallback
# where the boot ID cannot be read. A rebooted clock is void: a forward clock then refuses everything, a rollback clock is unaffected. The state is two small files in ./clock (mode 700): <name>.clock and
# <name>.log. The log is the elapsed time at every stage and is what goes into the evidence. A command that runs past its limit
# is sent TERM, and KILL 5 s later, so the worst overrun of the deadline is those 5 seconds. Nothing here touches Docker itself.
set -uo pipefail
umask 077

HERE=$(cd "$(dirname "$0")" && pwd)
DIR=${CLOCK_DIR:-$HERE/clock}
FORWARD_BUDGET=900
ROLLBACK_BUDGET=1500
KILL_AFTER=5
NO_LIMIT=999999

START=0; BUDGET=0; ELAPSED=0      # set by load(); defined so a failed load can never leave them unbound

now() { local up; if read -r up _ < /proc/uptime 2> /dev/null; then echo "${up%%.*}"; else date +%s; fi; }
stamp() { date -u +%FT%TZ; }
usage() { sed -n '2,26p' "$0"; exit 2; }
age() { if [ "$ELAPSED" -lt 0 ]; then echo "unknown(host rebooted)"; else echo "${ELAPSED}s"; fi; }
isint() { case "$1" in '' | *[!0-9]*) return 1 ;; *) return 0 ;; esac; }

name=${2:-}
case "$name" in forward | rollback) ;; *) usage ;; esac
file="$DIR/$name.clock"; log="$DIR/$name.log"
budget_default=$FORWARD_BUDGET; [ "$name" = rollback ] && budget_default=$ROLLBACK_BUDGET

record() { mkdir -p "$DIR" && chmod 700 "$DIR" && printf '%s %s\n' "$(stamp)" "$*" >> "$log"; }

# The kernel's identifier of THIS boot: it changes on every reboot, which uptime alone cannot show reliably (after a reboot the
# uptime can already be larger than the saved start again). BOOT_ID_FILE exists only so a test can pretend to reboot.
boot_id() { local id; id=$(cat "${BOOT_ID_FILE:-/proc/sys/kernel/random/boot_id}" 2> /dev/null) && [ -n "$id" ] && echo "$id" || echo unknown; }

# Sets START, BUDGET, ELAPSED. ELAPSED is -1 when the clock is void because the host rebooted since it started: the boot ID
# differs, or (where the boot ID cannot be read) the uptime is lower than the start. Returns 1 if there is no clock.
load() {
  local saved
  [ -f "$file" ] || return 1
  read -r START BUDGET saved < "$file" || return 1
  isint "${START:-}" && isint "${BUDGET:-}" || return 1
  ELAPSED=$(( $(now) - START ))
  [ "$ELAPSED" -ge 0 ] || ELAPSED=-1
  if [ -n "${saved:-}" ] && [ "$saved" != unknown ] && [ "$(boot_id)" != "$saved" ]; then ELAPSED=-1; fi
  return 0
}

# Prints the seconds left. Exit 1: a forward clock that is spent, void (the host rebooted) or missing.
# A rollback clock NEVER refuses and NEVER shortens anything: it prints NO_LIMIT, so each rollback step keeps its own full
# limit however much of the budget is gone. The budget is only a report (OVER BUDGET, and the elapsed time in the logs).
left() {
  if ! load; then
    if [ "$name" = forward ]; then echo "FAIL  there is no forward clock: run 'docker_migration_clock.sh start forward' first" >&2; echo 0; return 1; fi
    echo "NOTE  the rollback clock was not started; starting it now" >&2
    bash "$0" start rollback > /dev/null || true; load || { echo "$NO_LIMIT"; return 0; }
  fi
  if [ "$ELAPSED" -lt 0 ]; then   # the host rebooted: the clock is void
    if [ "$name" = forward ]; then echo "FAIL  the host rebooted since the forward clock started: stop and roll back" >&2; echo 0; return 1; fi
    echo "NOTE  the host rebooted since the rollback clock started: its elapsed time is unknown; every step keeps its own limit" >&2
    echo "$NO_LIMIT"; return 0
  fi
  local remaining=$(( BUDGET - ELAPSED ))
  if [ "$name" = rollback ]; then
    [ "$remaining" -gt 0 ] || echo "OVER BUDGET  the rollback has used ${ELAPSED}s of its ${BUDGET}s: every step still has its own limit; tell the owner" >&2
    echo "$NO_LIMIT"; return 0
  fi
  [ "$remaining" -gt 0 ] || { echo 0; return 1; }
  echo "$remaining"
}

case "${1:-}" in
  start)
    budget=${3:-$budget_default}
    isint "$budget" || { echo "the budget is a whole number of seconds" >&2; exit 2; }
    if [ -f "$file" ]; then echo "FAIL  a $name clock already exists: 'docker_migration_clock.sh reset $name' first, so a deadline is never extended by accident" >&2; exit 1; fi
    mkdir -p "$DIR" && chmod 700 "$DIR" && printf '%s %s %s\n' "$(now)" "$budget" "$(boot_id)" > "$file" && chmod 600 "$file" || exit 1
    record "START $name budget=${budget}s"
    echo "CLOCK  $name started: ${budget}s ($(( budget / 60 )) min ), hard=$([ "$name" = forward ] && echo yes || echo 'no: reports OVER BUDGET')"
    ;;
  reset)
    [ -f "$file" ] || { echo "no $name clock to reset"; exit 0; }
    suffix=$(stamp | tr -d ':'); mv "$file" "$file.old-$suffix" && { [ ! -f "$log" ] || mv "$log" "$log.old-$suffix"; } && echo "CLOCK  $name moved aside (.old-$suffix)"
    ;;
  left)
    left
    ;;
  stage)
    label=${3:?label}
    if ! load; then left > /dev/null 2>&1; load || { echo "FAIL  no $name clock"; exit 1; }; fi
    remaining=$(( BUDGET - ELAPSED )); status=ok; [ "$remaining" -le 0 ] && status=OVER; [ "$ELAPSED" -lt 0 ] && { remaining=unknown; status=REBOOTED; }
    record "STAGE $label elapsed=$(age) remaining=${remaining}s $status"
    echo "STAGE  $label  elapsed=$(age)  remaining=${remaining}s  ($name budget ${BUDGET}s)"
    if [ "$status" = REBOOTED ]; then
      if [ "$name" = forward ]; then echo "FAIL  the host rebooted since the forward clock started: do not continue; roll back" >&2; exit 1; fi
      echo "NOTE  the host rebooted during the rollback: elapsed time is unknown" >&2
    elif [ "$status" = OVER ]; then
      if [ "$name" = forward ]; then echo "FAIL  the forward deadline is spent: do not continue; roll back" >&2; exit 1; fi
      echo "OVER BUDGET  the rollback is past its ${BUDGET}s: tell the owner" >&2
    fi
    ;;
  run)
    label=${3:?label}; max=${4:?maximum seconds}; shift 4 || usage
    [ "$#" -gt 0 ] || usage
    isint "$max" || { echo "the maximum is a whole number of seconds" >&2; exit 2; }
    if ! remaining=$(left); then
      load > /dev/null 2>&1; record "REFUSED $label ($name deadline spent or missing; elapsed=${ELAPSED:-?}s)"
      echo "FAIL  $label was not started: the $name deadline is spent or missing" >&2; exit 1
    fi
    limit=$max; [ "$remaining" -lt "$limit" ] && limit=$remaining
    began=$(now)
    timeout -k "$KILL_AFTER" "$limit" "$@"; rc=$?
    took=$(( $(now) - began )); load > /dev/null 2>&1
    left_now=$(( BUDGET - ELAPSED )); [ "$ELAPSED" -ge 0 ] || left_now=unknown
    if [ "$rc" = 124 ] || [ "$rc" = 137 ]; then
      why="its ${max}s limit"; [ "$limit" -lt "$max" ] && why="the $name deadline (${remaining}s were left)"
      record "TIMEOUT $label after ${limit}s ($why) elapsed=$(age)"
      echo "FAIL  $label timed out after ${limit}s, at $why: do not continue" >&2; exit 1
    fi
    record "RUN $label rc=$rc took=${took}s elapsed=$(age) remaining=${left_now}s"
    if [ "$rc" = 0 ]; then echo "STAGE  $label  ok  took=${took}s  elapsed=$(age)  remaining=${left_now}s"; else echo "FAIL  $label exited $rc after ${took}s  (elapsed $(age))" >&2; fi
    exit "$rc"
    ;;
  show)
    if load; then echo "$name: started at uptime ${START}s, budget ${BUDGET}s, elapsed $(age)$([ "$ELAPSED" -lt 0 ] || echo ", remaining $(( BUDGET - ELAPSED ))s")"; else echo "$name: no clock"; fi
    [ ! -f "$log" ] || cat "$log"
    ;;
  *) usage ;;
esac
