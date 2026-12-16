#!/bin/bash
# External checks of the production gateway from the operator's machine (Git Bash), on BOTH names, with certificate
# verification ON. Read-only: ordinary GET/HEAD requests, one POST that announces a body and sends none (refused by Nginx),
# and a connection attempt to port 8000. The address comes from the operator's local adoption settings and is never printed.
#
#   bash scripts/production_external_checks.sh [domain]       default domain: syncflow.duckdns.org
#
# Exit 0 only if every check passes. Used before and after the Docker image-store migration
# (docs/HW3-M2-DOCKER-MIGRATION-CHECKLIST.md). For /health/provider WITH the gateway login, run the one command in the checklist
# yourself: this script never reads a login.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 2
IP=$(python -I infra/terraform/scripts/adoption/adoption_checks.py get public_ip) || { echo "no address in the local settings" >&2; exit 2; }
DOMAIN=${1:-syncflow.duckdns.org}
fail=0
chk() { if [ "$2" = "$3" ]; then echo "PASS  $1 ($3)"; else echo "FAIL  $1: expected $2, got $3"; fail=1; fi; }
code() { curl -s -m 12 -o /dev/null -w '%{http_code}' "$@" 2> /dev/null || true; }
for name in "$DOMAIN" "$IP"; do
  label=address; [ "$name" = "$DOMAIN" ] && label=domain
  chk "$label GET /health (TLS verified)" 200 "$(code "https://$name/health")"
  chk "$label HEAD /health" 200 "$(code -I "https://$name/health")"
  chk "$label GET /" 200 "$(code "https://$name/")"
  chk "$label GET /docs" 200 "$(code "https://$name/docs")"
  chk "$label GET /health/provider without a login" 401 "$(code "https://$name/health/provider")"
  chk "$label GET //health (path trick) without a login" 401 "$(code --path-as-is "https://$name//health")"
  chk "$label POST /files/upload without a login" 401 "$(code -X POST "https://$name/files/upload")"
  chk "$label http redirects to https" 301 "$(code "http://$name/health")"
  chk "$label announced body of 151 MiB + 1 is refused" 413 "$(code --http1.1 -X POST -H 'Content-Type: multipart/form-data; boundary=x' -H 'Content-Length: 158334977' --max-time 8 "https://$name/files/upload")"
  chk "$label port 8000 closed from outside" 000 "$(code --connect-timeout 6 "http://$name:8000/health")"
  echo "      /health body: $(curl -s -m 8 "https://$name/health")   TLS verify result: $(curl -s -m 8 -o /dev/null -w '%{ssl_verify_result}' "https://$name/health") (0 = verified)"
done
if [ "$fail" = 0 ]; then echo "ALL EXTERNAL CHECKS PASSED"; else echo "EXTERNAL CHECKS FAILED"; fi
exit "$fail"
