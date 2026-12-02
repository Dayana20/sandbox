# Independent recovery exercise: a failing release rolled back automatically

The independent teammate exercise from [HW3-M2-OPERATIONAL-READINESS.md, section 8](../../HW3-M2-OPERATIONAL-READINESS.md#8-independent-teammate-exercise-handoff),
run on the disposable lab VM by a teammate who did not write the runbook or the deployment tool. Sanitized: no
addresses, keys, passwords or raw logs.

| Field | Value |
| --- | --- |
| Performer (not the author) / observer / date | Shini Agarwal / Yashwanth Kasanneni (access and outside measurements only) / 2026-12-02 |
| Scenario and starting release | Bundle `C_port` (a release that never becomes ready), deployment `indep-shini-1`. Starting release `rec-s1-deploy-b`: commit `d932d82`, image ID `sha256:175ed1834ec7…`, digest `sha256:98a9dfdc2284…`, database schema `0006` |
| Safety checks passed | Host name `dsam2lab`; baseline `sha256sum -c` OK (`baseline.json`, `context.txt`); disk 41 GiB free; memory 604 MiB available; swap 324 MiB in use; three containers healthy before the start; the operator's `disposable.ps1 -Action verify -State deployed` |
| Detection, rollback, total recovery (s); outage seen outside (s) | Detection 111.1 (`replacement_started` 18:10:12 to `rollback_pending` 18:12:03 UTC). Rollback 51.6 (`rollback_in_progress` to `rollback_external_verification`; the tool's `host_recovery_duration_seconds` 51.694). Replacement start to healthy host 162.7. Released after the outside checks at 18:17:55 UTC (485.1 s after the start; about 5 minutes of that was waiting for a person to run the outside checks). Outside prober: 1 outage of 139.11 s (upper bound 140.13 s), 272 failed of 1,761 samples |
| Final release identity equals starting identity? | Yes: `rec-s1-deploy-b`, `d932d82`, same image ID and digest. `last-outcome.json`: `candidate_result: failed`, `rollback_result: rollback_succeeded`, `external_recovery_verification: passed`, `known_good_preserved: true` |
| Data comparison result | `snapshot.py compare before after`: `IDENTICAL: the invariants hold` |
| Operator interventions and anything not covered by the runbook | See below |
| Environment restored and verified? | Rehearsal registry stopped by the performer. The operator's deployed-host verification, production `/health` check and removal of the performer's temporary key and address: confirmed by Yashwanth (see the PR) |
| Pass / fail / not verified, and why | **Pass.** The failing release never became known-good, the host rolled back by itself from the verified local image, outside checks passed, and the release and data afterwards are identical to before |

## Timeline (from `timeline.py indep-shini-1`)

| UTC | Seconds | Transition |
| --- | --- | --- |
| 18:09:49 | 0.0 | `preparing` |
| 18:10:12 | 22.5 | `replacement_started` |
| 18:12:03 | 133.6 | `rollback_pending`, then `rollback_in_progress` |
| 18:12:55 | 185.2 | `rollback_external_verification` (host healthy on the old release) |
| 18:17:54 | 484.7 | `rollback_finalization_in_progress` (after the outside checks) |
| 18:17:55 | 485.1 | `released` |

## Screenshots (performer's terminal on the lab VM)

After the outside checks: `finalize` and the last outcome (rollback succeeded, outside verification passed, known-good preserved).

![finalize and last-outcome.json](images/independent-shini-finalize.png)

After recovery: the data comparison is identical, the release is the starting one, and the three services are healthy.

![snapshot compare, known-good release and containers](images/independent-shini-compare.png)

## What the performer had to work out (not in the runbook)

1. **Mac commands.** The access instructions were written for Windows PowerShell; on macOS the equivalents are
   `ssh-keygen -t ed25519 -f ~/.ssh/docstore-lab`, `cat ~/.ssh/docstore-lab.pub` and `curl -4 https://api.ipify.org`.
2. **Key passphrase.** The first login failed with `Permission denied (publickey)` although the server accepted the key:
   the passphrase typed was wrong. `ssh -v` showed `Server accepts key`, which pointed at the passphrase, not the access setup.
3. **The SSH session dropped while waiting,** and the next command ran on the laptop instead of the VM
   (`command not found: release`). Nothing was deployed. Fix: check that the prompt says `ubuntu@dsam2lab` before each
   step, reconnect with `-o ServerAliveInterval=30`, and load the helpers again (`. ~/recovery/common.sh`), since they
   live only in the shell session.
4. **The outside probe has a fixed length** (900 s). After the dropped session the first probe was too close to its end,
   so the operator started a second one before the deployment.
5. **Section 8 names the steps but not the commands.** The performer used `release deploy|finalize C_port <id>` from
   `scripts/recovery/common.sh`, `known-good.json` and `last-outcome.json` under `~/sandbox/.release-state/`, and
   `timeline.py` for the durations. Suggestion: list these commands in section 8.

No step needed the operator's help beyond access and the two outside measurements (`external.py checks` and `probe`),
which need the operator's local state.

## What this does not cover

The database backup restore is a separate exercise: its runbook ([DATABASE-RECOVERY.md](../../runbooks/DATABASE-RECOVERY.md))
was written by Shini, so someone else must run it. Only the `C_port` scenario was run; the interrupted deployment and the
runtime failures in the full checklist were not repeated here.
