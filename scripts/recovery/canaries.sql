-- Deterministic synthetic records that must survive every recovery experiment (docs/HW3-M2-RECOVERY.md).
-- Every id starts with "recovery-canary-". Fixed values and a fixed timestamp, so the same rows hash the same
-- way every time. Loaded once, on the disposable VM only, by baseline.sh, in one transaction.
BEGIN;

INSERT INTO users (id, created_at)
SELECT 'recovery-canary-u' || n, '2026-12-01T23:00:00Z'::timestamptz FROM generate_series(1, 3) AS n;

INSERT INTO workflows (id, user_id, scenario, inputs, idempotency_key, request_digest, status, result, created_at, updated_at, completed_at)
SELECT 'recovery-canary-w' || n, 'recovery-canary-u' || ((n - 1) / 2 + 1), 'review_readiness',
       json_build_object('project_key', 'RECOVERYCANARY' || n), 'recovery-canary-key-' || n,
       md5('recovery-canary-' || n) || md5('digest-' || n), 'completed', json_build_object('canary', true, 'n', n),
       '2026-12-01T23:00:00Z'::timestamptz, '2026-12-01T23:00:00Z'::timestamptz, '2026-12-01T23:00:00Z'::timestamptz
FROM generate_series(1, 6) AS n;

INSERT INTO workflow_steps (workflow_id, ordinal, name, status, result, updated_at)
SELECT 'recovery-canary-w' || w, s, (ARRAY['read_notes', 'read_issues', 'read_calendar'])[s + 1], 'completed',
       json_build_object('canary', true), '2026-12-01T23:00:00Z'::timestamptz
FROM generate_series(1, 6) AS w, generate_series(0, 2) AS s;

INSERT INTO audit_events (user_id, action, target, outcome, request_id, created_at)
SELECT 'recovery-canary-u' || n, 'recovery.canary.created', 'recovery-canary-w' || n, 'success',
       'recovery-canary-req-' || n, '2026-12-01T23:00:00Z'::timestamptz
FROM generate_series(1, 3) AS n;

INSERT INTO agent_runs (id, user_id, status, stop_reason, messages, trace, workflow_ids, tool_calls, model, prompt_version,
                        tool_version, input_tokens, output_tokens, created_at, updated_at)
SELECT 'recovery-canary-r' || n, 'recovery-canary-u' || n, 'completed', 'answered', '[]'::json, '[]'::json,
       json_build_array('recovery-canary-w' || n), 1, 'canary-model', 'v1', 'v1', 0, 0,
       '2026-12-01T23:00:00Z'::timestamptz, '2026-12-01T23:00:00Z'::timestamptz
FROM generate_series(1, 2) AS n;

COMMIT;
