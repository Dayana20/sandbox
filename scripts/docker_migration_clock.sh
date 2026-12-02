#!/bin/bash
# Wall-clock deadlines for the Docker image-store migration (docs/HW3-M2-PRODUCTION-DOCKER-MIGRATION.md, 7.2 and 8), run ON the
# Docker host. It holds two SEPARATE clocks, so a forward deadline can never take time away from, or block, the rollback:
#
#   forward   900 s (15 minutes) from `start forward`. HARD: once it is spent, nothing new starts and every command fails.
#   rollback  1500 s (25 minutes) from `start rollback`. Never refuses: a host that is down must be brought back, so the
#             rollback's operations keep their own individual limits after the budget is spent, and the output says OVER BUDGET
#             (the owner's decision, with the boot-volume backup as the last resort).
#
#   docker_migration_clock.sh start  <forward|rollback> [seconds]      begin a clock (refuses if one is running: use reset)
#   docker_migration_clock.sh reset  <forward|rollback>                move the old clock and its log aside, to begin again
#   docker_migration_clock.sh left   <forward|rollback>                seconds left (exit 1 when a forward clock is spent or missing)
#   docker_migration_clock.sh stage  <forward|rollback> <label>        record the elapsed time at a stage (exit 1 when forward is spent)
#   docker_migration_clock.sh run    <forward|rollback> <label> <max seconds> <command...>
#                                                                      run one command for at most min(max, time left); a timeout or
#                                                                      a spent forward clock is a NONZERO exit, so a `&&` chain stops
#   docker_migration_clock.sh show   <forward|rollback>                print the clock and its log
#
# Time is the host's monotonic uptime in whole seconds (so a changed wall clock does not matter; a reboot voids the clock: a forward
# clock then refuses and a rollback clock is unaffected). The state is two small files in ./clock (mode 700): <name>.clock and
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
usage() { sed -n '2,24p' "$0"; exit 2; }
isint() { case "$1" in '' | *[!0-9]*) return 1 ;; *) return 0 ;; esac; }

name=${2:-}
case "$name" in forward | rollback) ;; *) usage ;; esac
file="$DIR/$name.clock"; log="$DIR/$name.log"
budget_default=$FORWARD_BUDGET; [ "$name" = rollback ] && budget_default=$ROLLBACK_BUDGET

record() { mkdir -p "$DIR" && chmod 700 "$DIR" && printf '%s %s\n' "$(stamp)" "$*" >> "$log"; }

# Sets START, BUDGET, ELAPSED. Returns 1 if there is no clock.
load() {
  [ -f "$file" ] || return 1
  read -r START BUDGET < "$file" || return 1
  isint "${START:-}" && isint "${BUDGET:-}" || return 1
  ELAPSED=$(( $(now) - START ))
}

# Prints the seconds left. Exit 1: a forward clock that is spent, void or missing. A rollback clock never refuses.
left() {
  if ! load; then
    if [ "$name" = forward ]; then echo "FAIL  there is no forward clock: run 'docker_migration_clock.sh start forward' first" >&2; echo 0; return 1; fi
    echo "NOTE  the rollback clock was not started; starting it now" >&2
    bash "$0" start rollback > /dev/null || true; load || { echo "$NO_LIMIT"; return 0; }
  fi
  if [ "$ELAPSED" -lt 0 ]; then   # the host rebooted: the clock is void
    if [ "$name" = forward ]; then echo "FAIL  the host rebooted since the forward clock started: stop and roll back" >&2; echo 0; return 1; fi
    echo "$NO_LIMIT"; return 0
  fi
  local remaining=$(( BUDGET - ELAPSED ))
  if [ "$remaining" -le 0 ]; then
    if [ "$name" = forward ]; then echo 0; return 1; fi
    echo "OVER BUDGET  the rollback has used ${ELAPSED}s of its ${BUDGET}s: every step still has its own limit; tell the owner" >&2
    echo "$NO_LIMIT"; return 0
  fi
  echo "$remaining"
}

case "${1:-}" in
  start)
    budget=${3:-$budget_default}
    isint "$budget" || { echo "the budget is a whole number of seconds" >&2; exit 2; }
    if [ -f "$file" ]; then echo "FAIL  a $name clock already exists: 'docker_migration_clock.sh reset $name' first, so a deadline is never extended by accident" >&2; exit 1; fi
    mkdir -p "$DIR" && chmod 700 "$DIR" && printf '%s %s\n' "$(now)" "$budget" > "$file" && chmod 600 "$file" || exit 1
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
    remaining=$(( BUDGET - ELAPSED )); status=ok; [ "$remaining" -le 0 ] && status=OVER
    record "STAGE $label elapsed=${ELAPSED}s remaining=${remaining}s $status"
    echo "STAGE  $label  elapsed=${ELAPSED}s  remaining=${remaining}s  ($name budget ${BUDGET}s)"
    if [ "$remaining" -le 0 ] || [ "$ELAPSED" -lt 0 ]; then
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
    left_now=$(( BUDGET - ELAPSED ))
    if [ "$rc" = 124 ] || [ "$rc" = 137 ]; then
      why="its ${max}s limit"; [ "$limit" -lt "$max" ] && why="the $name deadline (${remaining}s were left)"
      record "TIMEOUT $label after ${limit}s ($why) elapsed=${ELAPSED}s"
      echo "FAIL  $label timed out after ${limit}s, at $why: do not continue" >&2; exit 1
    fi
    record "RUN $label rc=$rc took=${took}s elapsed=${ELAPSED}s remaining=${left_now}s"
    if [ "$rc" = 0 ]; then echo "STAGE  $label  ok  took=${took}s  elapsed=${ELAPSED}s  remaining=${left_now}s"; else echo "FAIL  $label exited $rc after ${took}s  (elapsed ${ELAPSED}s)" >&2; fi
    exit "$rc"
    ;;
  show)
    if load; then echo "$name: started at uptime ${START}s, budget ${BUDGET}s, elapsed ${ELAPSED}s, remaining $(( BUDGET - ELAPSED ))s"; else echo "$name: no clock"; fi
    [ ! -f "$log" ] || cat "$log"
    ;;
  *) usage ;;
esac
