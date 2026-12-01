# Approval safety and restart survival: live run

Run 2026-11-30 22:10 UTC at commit `079c145` by `scripts/demos/approval_safety.py`: the real API server as a separate process, PostgreSQL 17.12, the real Dropbox account; calendar and issue tracker in memory. Test data in Dropbox was deleted afterwards.

| Check | Expected | Actual | Result |
| --- | --- | --- | --- |
| Proposal created | 201, awaiting_approval | 201, awaiting_approval | ✅ |
| Server killed (SIGKILL) and restarted while the proposal waited | same proposal, still awaiting_approval | awaiting_approval, hash unchanged=True | ✅ |
| Approval with an altered hash | 409 | 409 | ✅ |
| Approval naming a different version | 409 | 409 | ✅ |
| Another user approves | 404 (existence not revealed) | 404 | ✅ |
| Missing proposal id | 404 | 404 | ✅ |
| Nothing saved by the refused attempts | file absent | absent | ✅ |
| Approval | 200, verified_completed, file equals proposal | 200, verified_completed, equal=True | ✅ |
| Replayed approval | 200, recorded result, no second write | 200, verified_completed, Dropbox revision unchanged=True | ✅ |
| Approval after expiry | 409, proposal expired | 409, expired | ✅ |
| Lost write response (saved in Dropbox, reply lost) | reconciled by reading back: verified, one upload | verified_completed, uploads=1, content matches=True | ✅ |

**11/11 checks passed.**

The same rules are also covered by automated tests in `tests/test_v1_workflows.py` (`test_approval_must_name_the_current_hash`, `test_repeated_approval_writes_once`, `test_expired_proposal_cannot_be_approved`, `test_another_user_cannot_see_or_approve`, `test_pending_approval_survives_a_restart`, `test_write_that_succeeded_despite_an_error_is_reconciled`).

Not covered here: restarting the agent service while a run waits (its runs are stored in `agent_runs`; see `tests/agent/`).
