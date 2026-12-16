# Production Docker image store migration: results

**Executed 2026-12-02, 15:43 to 15:48 UTC. Completed on the forward path; no rollback was needed.** Companion to the
[plan](HW3-M2-PRODUCTION-DOCKER-MIGRATION.md) (the procedure, rehearsal and rollback) and the
[maintenance checklist](HW3-M2-DOCKER-MIGRATION-CHECKLIST.md) (the preparation record and what remains). Machine-readable:
[production-migration.json](evidence/docker-migration/production-migration.json). Sanitized: no address, key, passphrase, login, token or raw log.

## 1. How far this record can be trusted

- **Reported, not observed.** Every figure below comes from what the operator reported after the window: the forward clock's log, the
  external prober and the verification output. The repository author did not access the host during or after the migration and has not seen
  the raw logs, which stay with the operator outside the repository.
- **No observer.** The plan and checklist called for an operator **and** an observer. The migration was performed **without an observer**. No
  independent observation of any step is claimed here.
- **Authorization was operator-reported.** The checklist asked for the owner's written approval. No written approval is in the repository and
  none was shown to the author; the operator reported that the migration was authorized.
- **Derived values are marked.** Offsets from the clock start, intervals and comparisons are arithmetic on the reported times, not additional measurements.

## 2. Outcome

| | Result |
| --- | --- |
| Migration | **Completed.** The containerd image store was replaced by the classic `overlay2` store; the same M1 image was loaded from the verified archive and the one container was recreated from it |
| Rollback | **Not required and not performed.** The rollback path exists and was rehearsed on a laptop (not on production) |
| Forward budget | **345 s used of 900 s; 555 s remaining** when verification completed |
| External outage | **277.79 s observed; 279.02 s upper bound; 219 failed probes** (section 4). Longer than the 1.5 to 4 minutes the plan inferred |
| External gateway checks | **All 20 passed before and all 20 after** the migration (both names) |
| Verification | Forward verification, authenticated provider connectivity and runtime verification **passed** (reported) |
| Application | The original Milestone 1 application, unchanged (commit `483e58c`), healthy on `127.0.0.1:8000` |

## 3. Timeline (2026-12-02, UTC)

The forward clock (`docker_migration_clock.sh`) started at 15:43:01. The offset and interval columns are **derived**.

| Time | Event (reported) | Offset from clock start | Since previous event |
| --- | --- | --- | --- |
| 15:43:01 | Forward clock started | +0 s | |
| 15:43:13 | Original container stopped | +12 s | 12 s |
| 15:44:16 | Docker configuration written and validated | +75 s | 63 s |
| 15:44:47 | Classic `overlay2` store confirmed | +106 s | 31 s (includes the Docker restart) |
| 15:46:44 | **First** archive load completed (**63 s** load) | +223 s | 117 s (so the load began about 15:45:41, 54 s after the store was confirmed) |
| 15:47:00 | **Second** archive load completed (**6 s** load) | +239 s | 16 s (began about 15:46:54) |
| 15:47:33 | Container recreated | +272 s | 33 s |
| 15:47:39 | Application healthy | +278 s | 6 s |
| 15:48:46 | Full forward verification completed | +345 s | 67 s |

The plan's checkpoints were all met with room to spare: store switched and image loaded by T+5 minutes (reached at +239 s), healthy by T+10
(+278 s), verified inside the hard limit of T+15 (+345 s of 900 s). The reported intervals are not broken down further than the table:
what the operator did in the 54 s before the first load began, or the 10 s between the two loads, was not itemised in the report.

## 4. The outage

| Measure | Value |
| --- | --- |
| Observed external outage (the prober's failed probes) | **277.79 s** (4 min 37.8 s) |
| Upper bound (including the probe's own granularity) | **279.02 s** |
| Failed external probes | **219** (the outage is measured in seconds from the probes' timestamps; the count is only a count) |
| Original container stopped to application healthy (derived from the table) | 266 s |
| Plan's inferred range for production | 90 to 240 s |
| Laptop rehearsal | 22 to 28 s |

- **The outage exceeded the inferred upper bound by about 38 s** (derived: 277.79 − 240). It should not be described as within the estimate.
- **The rehearsal was not representative.** The laptop's 22 to 28 s included a 15.7 s archive load; the first load on production took 63 s. The
  rehearsal numbers are an earlier measurement on different hardware, not a result for production.
- **A 12 s difference is unexplained by measurement.** The prober saw 277.79 s of outage, 11.8 s more than the 266 s from the stop's
  completion to a healthy application. The stop itself took 12 s (15:43:01 to 15:43:13), so the service may have stopped answering when the
  stop began rather than when it completed. That is an inference from the arithmetic, not something either log shows.
- **The second load.** The archive was loaded twice. Both loads succeeded, and the reported final image configuration digest is the expected one.
  **The reason for the second load was not recorded in the report this document is based on**; the operator should add it to the private notes.

## 5. Verification and final production state

| Item | Value (reported) |
| --- | --- |
| Storage driver | `overlay2` (the classic store) |
| Image configuration digest | `sha256:40a35438de929cbd932603fdaa797fa8bff7ecd0387742fda3bbafa5434fdb77`, the value the release tool's identity check requires |
| Application | The original M1 application (commit `483e58c`), from the archive taken from the running container before the window |
| New container | ID prefix `52e2867ea79d` (the container that ran before the window was `3d4a09a807ac`) |
| API binding | `127.0.0.1:8000` (loopback only; "port 8000 closed from outside" is one of the 20 external checks) |
| Rollback image tag | `document-storage-rollback:m1-483e58c` |
| Image archive | Checksum verified (SHA-256 `1a1b0c61…745d`, as taken before the window) |
| Production configuration inputs | Unchanged (`.env` and `secrets/` hashes) |
| Original containerd store | **Retained.** The procedure never pruned, removed or edited it. Its size after the migration was not part of the report (it was 2,483,288 KiB before) |
| External gateway checks | 20 of 20 before, 20 of 20 after |
| Authenticated provider connectivity | Passed (reported) |
| Rollback | Not performed |

Not claimed: any step observed by a second person; the Docker image ID equalling the digest as seen by the author (the operator reports the
verification passed; the author has no host access); the contents of the old containerd store after the migration.

## 6. Rollback readiness after the migration

- **Immediate rollback is available.** The original containerd store is intact and is the first rollback target. `docker_store_check.sh`'s `same`
  guard, `rollback-daemon.json`, the recorded runtime configuration and the OCI boot-volume backup `document-storage-api-pre-docker-store-migration-20261202`
  (operator-reported, not seen by the author) all remain. The rollback procedure is the plan's section 8; `/etc/docker/daemon.json` now holds the forward setting
  and the rollback overwrites it only after checking that it is still exactly that file.
- **It has not been exercised on production.** It was rehearsed on a laptop and its tools were tested against stand-ins. A production reboot
  was not tested either: Docker should start in the classic store because the setting is persistent, and the container restarts by policy, but that is unverified.
- **Do not remove anything yet.** Keep the old store, the archive, the encrypted copies and the rollback tag until the Milestone 2 release has run on the
  migrated host and been accepted. Removing the old store is a separate decision with its own approval; no `docker system prune`.

## 7. Deviations and limitations

1. **No observer** (section 1). The checklist's observer steps (re-running the laptop archive verification, a second pair of eyes on each result) did not happen.
2. **Authorization operator-reported**, not documented.
3. **The archive was loaded twice** (section 4). Both succeeded; the reason is not recorded.
4. **The outage exceeded the estimate** (277.79 s against 90 to 240 s inferred) and was roughly ten times the rehearsal's 22 to 28 s.
5. **No production reboot and no production rollback** were performed.
6. **The first official release has still not run on production.** The migration removes the identity-check obstacle (R-10); it does not show
   that the release tool accepts the host. The tool's first M1-to-M2 deployment captures the legacy baseline and tags the image itself.
   The manual tag above does not replace that and invents no provenance.
7. **The OCI backup and the passphrase handling** remain as the checklist recorded them: the backup is operator-reported, and moving the passphrase into a
   password manager was an operator action this report does not mention.
8. **Not independently verified:** the backups. The author verified the archive and the encrypted laptop copy before the window (checklist section 1); nothing in
   this report independently verifies a backup after it.

## 8. What changed in the documentation

This document and the JSON record are new. The plan, checklist and readiness documents were updated to say the migration is done and to keep the limits above in view.
No script, test, workflow or infrastructure file changed.
