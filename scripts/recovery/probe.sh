#!/bin/bash
# The services as the host sees them: liveness and readiness of the API and the agent on loopback, every 0.5 s.
#   probe.sh <output file> <seconds>     lines: "<epoch> <api health> <api ready> <agent health> <agent ready>" (000: no answer)
# Stops early when /tmp/recovery-probe-stop exists. Reads only.
. "$(dirname "$0")/common.sh"
out=${1:?output file} seconds=${2:?seconds}
end=$(( $(date +%s) + seconds )); rm -f /tmp/recovery-probe-stop
while [ "$(date +%s)" -lt "$end" ] && [ ! -e /tmp/recovery-probe-stop ]; do
  t=$(date +%s.%N)
  codes=$(curl -s -m 2 -w '%{http_code} ' -o /dev/null http://127.0.0.1:8000/health -o /dev/null http://127.0.0.1:8000/health/ready \
                                          -o /dev/null http://127.0.0.1:8001/health -o /dev/null http://127.0.0.1:8001/health/ready 2>/dev/null)
  echo "$t $codes" >> "$out"
  sleep 0.4
done
