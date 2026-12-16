#!/bin/bash
# External checks of the lab (or any host running this gateway) from the operator's machine. Read-only and credential-free:
# ordinary requests with no login, a made-up token, and one request that announces a large body and sends none. It never
# reads or prints a password, token or cookie.
#
#   bash scripts/lab_gateway_checks.sh syncflow-m2-lab-61202.duckdns.org
#
# Each check says WHO answered, because that is what matters here: a 401 with a `WWW-Authenticate: Basic` header is the
# gateway's login box; a 401 with a JSON body and no such header is the application refusing a caller who has no usable
# credential. Exit 0 only if every check passes. Certificate verification is on; to test a throwaway certificate, set
# CACERT=<file>. Set HTTPS_PORT, HTTP_PORT and RESOLVE_TO (an address) only to test against a copy on this machine.
# CHECK_SLACK_BOT=1 adds the optional Slack bot's routes (infra/nginx/optional/slack-bot.conf); without it nothing about the bot is checked.
set -uo pipefail

HOST=${1:?usage: lab_gateway_checks.sh <domain>}
HTTPS_PORT=${HTTPS_PORT:-443}
HTTP_PORT=${HTTP_PORT:-80}
BASE="https://$HOST"; [ "$HTTPS_PORT" = 443 ] || BASE="https://$HOST:$HTTPS_PORT"
PLAIN="http://$HOST"; [ "$HTTP_PORT" = 80 ] || PLAIN="http://$HOST:$HTTP_PORT"
args=(-s -m 12)
[ -n "${CACERT:-}" ] && args+=(--cacert "$CACERT")
[ -n "${RESOLVE_TO:-}" ] && args+=(--resolve "$HOST:$HTTPS_PORT:$RESOLVE_TO" --resolve "$HOST:$HTTP_PORT:$RESOLVE_TO" --resolve "$HOST:8000:$RESOLVE_TO")
TOKEN="Bearer sfcli_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"      # made up: 43 characters, no such credential
fail=0

pass() { echo "PASS  $1"; }
miss() { echo "FAIL  $1: $2"; fail=1; }

# check <label> <expected status> <who: gateway|api|agent|none> <curl args...>
check() {
  local label=$1 want=$2 who=$3; shift 3
  local out status header body
  out=$(curl "${args[@]}" -D - "$@" 2> /dev/null) || out=""
  status=$(printf '%s' "$out" | head -n 1 | awk '{print $2}')
  header=$(printf '%s' "$out" | tr -d '\r' | grep -i '^www-authenticate:' || true)
  body=$(printf '%s' "$out" | tr -d '\r' | sed '1,/^$/d')
  [ "$status" = "$want" ] || { miss "$label" "expected $want, got ${status:-no answer}"; return; }
  case "$who" in
    gateway) [ -n "$header" ] || { miss "$label" "no Basic login box (WWW-Authenticate): the gateway did not answer"; return; } ;;
    api|agent)
      [ -z "$header" ] || { miss "$label" "the gateway asked for its login: the route is not exempt"; return; }
      printf '%s' "$body" | grep -q '"code": *"unauthenticated"' || { miss "$label" "the $who did not answer with unauthenticated"; return; } ;;
    bot) [ -z "$header" ] || { miss "$label" "the gateway asked for its login: the bot's route is not installed"; return; } ;;
  esac
  pass "$label ($status, $who)"
}

check "GET /health is public and verified over TLS" 200 none "$BASE/health"
check "GET /health/provider needs the gateway login" 401 gateway "$BASE/health/provider"
check "GET /files needs the gateway login" 401 gateway "$BASE/files"
check "GET /metrics needs the gateway login" 401 gateway "$BASE/metrics"
check "GET /agent/health needs the gateway login" 401 gateway "$BASE/agent/health"
check "GET /v1/whoami is answered by the API, not the login box" 401 api "$BASE/v1/whoami"
check "GET /v1/me is answered by the API" 401 api "$BASE/v1/me"
check "POST /v1/workflows is answered by the API" 401 api -X POST "$BASE/v1/workflows"
check "POST /agent/v1/agent/runs is answered by the agent" 401 agent -X POST -H 'Content-Type: application/json' -d '{"message":"hi"}' "$BASE/agent/v1/agent/runs"
check "a made-up Bearer token is refused by the API" 401 api -H "Authorization: $TOKEN" "$BASE/v1/whoami"
check "a development token is refused by the API" 401 api -H 'Authorization: Bearer dev:alice' "$BASE/v1/whoami"
check "a wrong Basic login is not a credential for the API" 401 api -H 'Authorization: Basic d3Jvbmc6d3Jvbmc=' "$BASE/v1/whoami"
check "a Bearer token does not open a gateway-login route" 401 gateway -H "Authorization: $TOKEN" "$BASE/files"
check "//v1/whoami is not the exempt route (login box)" 401 gateway --path-as-is "$BASE//v1/whoami"
check "/v1/whoami/ is not the exempt route (login box)" 401 gateway --path-as-is "$BASE/v1/whoami/"
check "/v1/workflows/../files is not the exempt route (login box)" 401 gateway --path-as-is "$BASE/v1/workflows/../files"
check "/agent/v1/agent/runs/../health is not the exempt route (login box)" 401 gateway --path-as-is "$BASE/agent/v1/agent/runs/../health"
check "a client's X-Forwarded-Proto: http changes nothing (the API still sees https)" 401 api -H 'X-Forwarded-Proto: http' "$BASE/v1/whoami"
check "plain HTTP is redirected to HTTPS" 301 none "$PLAIN/v1/whoami"
check "an announced body of 151 MiB + 1 is refused by the gateway" 413 none --http1.1 -X POST \
  -H 'Content-Type: multipart/form-data; boundary=x' -H 'Content-Length: 158334977' --max-time 8 "$BASE/files/upload"

# The optional Slack bot: no secret is needed to see that its two routes exist, accept only POST and that the bot itself (not the
# gateway) refuses a request Slack did not sign. A valid signature needs Slack: use `/docagent help` in Slack for that.
if [ "${CHECK_SLACK_BOT:-}" = 1 ]; then
  for route in commands interactions; do
    check "POST /slack/$route unsigned is refused by the bot, not by the login box" 401 bot -X POST -d 'x=1' "$BASE/slack/$route"
    check "GET /slack/$route is not a route (405)" 405 none "$BASE/slack/$route"
    check "/slack/$route with a query string is not the route (404)" 404 none -X POST -d 'x=1' "$BASE/slack/$route?x=1"
  done
  check "//slack/commands is not the route (404)" 404 none --path-as-is -X POST -d 'x=1' "$BASE//slack/commands"
  check "/slack/commands/ is not the route (login box)" 401 gateway --path-as-is -X POST -d 'x=1' "$BASE/slack/commands/"
  check "the bot's token endpoint is closed at the gateway (404)" 404 none -X POST -d 'x=1' -H 'X-Bot-Secret: not-a-secret' "$BASE/v1/auth/slack/bot-token"
fi

# Port 8000 is not reachable from outside (no answer at all).
if curl -s -m 6 -o /dev/null "http://$HOST:8000/health" 2> /dev/null; then miss "port 8000 is closed from outside" "it answered"; else pass "port 8000 is closed from outside"; fi

if [ "$fail" = 0 ]; then echo "ALL LAB GATEWAY CHECKS PASSED"; else echo "LAB GATEWAY CHECKS FAILED"; fi
exit "$fail"
