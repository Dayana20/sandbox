#!/bin/bash
# Experiments 5c and 5e, under the override: what happens to agent runs that are in flight when the agent process dies
# (5c) or when the database goes away (5e). Everything is synthetic (a scripted model, in-memory providers); nothing
# leaves the host. Reports what the DURABLE state says (agent_runs, workflows), not what a client was told.
#   agent_runs.sh crash        agent_runs.sh dbdown
. "$(dirname "$0")/common.sh"
U=rec-agent-user; AGENT=http://127.0.0.1:8001; API=http://127.0.0.1:8000
post() { # client_request_id, project key, max seconds -> http code
  curl -s -m "${3:-120}" -o "$RES/run-$1.body" -w '%{http_code}' -H "Authorization: Bearer dev:$U" -H 'Content-Type: application/json' \
    -d "{\"message\":\"What is missing for my $2 project review?\",\"client_request_id\":\"$1\"}" "$AGENT/v1/agent/runs"; }
runs() { echo "select id, status, stop_reason, tool_calls, json_array_length(workflow_ids) as workflows from agent_runs where user_id='$U' order by created_at;" | q | sed 's/run_\(.\{8\}\)[0-9a-f]*/run_\1.../'; }
wfs() { echo "select count(*), count(distinct inputs::text) from workflows where user_id='$U';" | q; }
rid() { python3 -c "import hashlib,sys;print('run_'+hashlib.sha256(('$U\n'+sys.argv[1]).encode()).hexdigest()[:32])" "$1"; }
body() { head -c 160 "$RES/run-$1.body" | tr '\n' ' '; }
safe_to_continue || exit 5
case "${1:-}" in
  crash)
    echo "== a run that completes first (the control)"; echo "HTTP $(post rec-done-1 LTRECDONE 150)"; runs
    echo "== two runs in flight; the agent process is killed while they work"
    ( echo "client rec-crash-1 saw: $(post rec-crash-1 LTRECCRASH1 150)" > "$RES/crash1.code" ) &
    ( sleep 1; echo "client rec-crash-2 saw: $(post rec-crash-2 LTRECCRASH2 150)" > "$RES/crash2.code" ) &
    sleep 17; echo "-- 17 s in, before the crash:"; runs; echo "workflows of the user: $(wfs)"
    mark s5c-agent-crash; bash "$REC/crash.sh" agent s5c-agent
    wait; cat "$RES/crash1.code" "$RES/crash2.code"
    echo "== durable state after the restart"; runs; echo "workflows of the user: $(wfs)"
    echo "== the same client retries both interrupted requests (same client_request_id)"
    for k in rec-crash-1 rec-crash-2; do c=$(post $k LTRECRETRY 30); echo "retry $k -> HTTP $c: $(body $k)"; done
    echo "workflows of the user after the retries: $(wfs)  (a retry that re-ran the work would have added workflows)"
    echo "== the user cancels the interrupted run"; curl -s -m 20 -H "Authorization: Bearer dev:$U" -X POST "$AGENT/v1/agent/runs/$(rid rec-crash-1)/cancel" | head -c 200; echo
    echo "== 75 s later (a run is stopped at 60 s: AGENT_MAX_SECONDS)"; sleep 75; runs
    echo "== the control run, retried after the crash"; c=$(post rec-done-1 LTRECDONE 30); echo "HTTP $c: $(body rec-done-1)"
    echo "== a new request works"; echo "HTTP $(post rec-new-after-crash LTRECNEW 150)"; runs
    ;;
  dbdown)
    echo "== a run starts, then the database goes away while it works"
    ( echo "client rec-db-1 saw: HTTP $(post rec-db-1 LTRECDB1 150): $(body rec-db-1)" > "$RES/db1.code" ) &
    sleep 5; mark s5e-db-stop; sudo docker stop -t 20 document-storage-db > /dev/null; echo "database stopped $(date -u +%T)"
    sleep 4
    echo "-- during the outage:"
    echo "workflow request (needs the database): HTTP $(curl -s -m 20 -o "$RES/wf.body" -w '%{http_code}' -H "Authorization: Bearer dev:$U" -H 'Content-Type: application/json' -d '{"scenario":"review_readiness","inputs":{"project_key":"LTRECDB2"},"idempotency_key":"rec-db-wf"}' "$API/v1/workflows") $(head -c 140 "$RES/wf.body")"
    echo "new agent run during the outage: HTTP $(post rec-db-2 LTRECDB2 40): $(body rec-db-2)"
    echo "read of a run during the outage: HTTP $(curl -s -m 20 -o "$RES/rd.body" -w '%{http_code}' -H "Authorization: Bearer dev:$U" "$AGENT/v1/agent/runs/$(rid rec-db-1)") $(head -c 140 "$RES/rd.body")"
    sleep 25; wait; cat "$RES/db1.code"
    sudo docker start document-storage-db > /dev/null; mark s5e-db-start; t0=$(date +%s.%N)
    for _ in $(seq 1 240); do [ "$(code $API/health/ready)" = 200 ] && [ "$(code $AGENT/health/ready)" = 200 ] && break; sleep 0.25; done
    echo "both services ready $(echo "$(date +%s.%N) - $t0" | bc) s after the database was started again"
    echo "== durable state after the database returned"; runs; echo "workflows of the user: $(wfs)"
    echo "== the client retries the interrupted request"; c=$(post rec-db-1 LTRECDB1 30); echo "HTTP $c: $(body rec-db-1)"
    echo "== a new request works"; echo "HTTP $(post rec-db-3 LTRECDB3 150)"; runs
    ;;
  *) echo "usage: agent_runs.sh crash|dbdown" >&2; exit 2;;
esac
