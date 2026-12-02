# HW3 Milestone 2: critical-path command sheet

**Local-only preparation, 2026-12-02.** This sheet was written without accessing either VM, reading production secrets,
publishing an image or dispatching a deployment. It is the short execution order for the
[final runbook](HW3-M2-FINAL-EXECUTION-RUNBOOK.md), not a replacement for its failure procedures. Run the linked block when a
step says **runbook**; do not improvise a shorter host command.

## Stop rules

- Run only from the shell named by the runbook. Replace every `<placeholder>` before pressing Enter. Never paste a token,
  cookie, password, private address or raw log into the repository or team chat.
- Use only the two dedicated test users `U1` and `U2`, with separate Dropbox, Trello and Google test accounts. Never approve a
  write outside `/projects/<TESTKEY>/`. Any cross-user read, unapproved write or usable revoked credential is an automatic
  no-go and security stop.
- Keep the API on loopback. Do not open port 8000, use `terraform apply` on the lab, downgrade the database, delete a volume,
  prune Docker, or run the development Compose project on a release host.
- Publication needs a different teammate's `ghcr-publishing` approval. Production needs a different teammate's
  `oci-m2-digest-deployment` approval. Never bypass either protected environment.
- The frozen `hw3-milestone2` tip must equal `RELEASE_SHA` at publication and deployment. If it moves, discard that release
  candidate and publish the new tip; never force-push a tag or deploy the stale manifest.
- A deployment has automatic rollback and must remain pending until outside checks pass. A `rebaseline` has **no automatic
  rollback**: save both environment files first; if it fails, restore them and repeat the same rebaseline with the same
  compatibility id. Never delete `reservation.json`.

## 1. Operator variables and freeze

Run from Git Bash in a clean clone. These commands are read-only until the explicitly marked dispatch steps.

```bash
export GH_REPO=Dayana20/sandbox
export IMAGE_REPO=ghcr.io/dayana20/sandbox
export LAB_DOMAIN=syncflow-m2-lab-61202.duckdns.org
export PROD_DOMAIN=syncflow.duckdns.org

git fetch origin --prune
export RELEASE_SHA=$(git rev-parse origin/hw3-milestone2)
test "$(gh api repos/$GH_REPO/git/ref/heads/hw3-milestone2 --jq .object.sha)" = "$RELEASE_SHA"
test -z "$(git status --porcelain --untracked-files=no)"
gh run list --branch hw3-milestone2 --commit "$RELEASE_SHA" --json workflowName,event,conclusion \
  --jq '.[]|"\(.workflowName) \(.event) \(.conclusion)"'
```

Pass: the local and GitHub tips match, tracked files are clean, and the CI push run is successful. Announce the freeze. Hold
any otherwise-ready PR until after the GitHub Release. This is the release identity used in every later comparison.

## 2. Close access and infrastructure prerequisites

Complete these in order before publication. They are gates, not setup suggestions.

1. **G1:** run [5.5](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#55-closing-the-exercise). Confirm the independent performer's sessions
   ended, the key and temporary ingress rules are gone, deployed-host verification passes, and production still answers 20/20.
2. Run [8.1](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#81-lab-access-after-the-address-change-b-18), then restore the lab's staged
   credentials exactly as [8.3](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#83-restore-the-staged-lab-credentials-b-17-only-after-55)
   says. Do not display their values.
3. On both hosts run the read-only subnet and route checks in
   [8.4](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#84-subnet-conflicts-and-gateway-addresses-read-only-both-vms). Stop on any
   overlap with `10.254.254.0/29`.
4. Complete [8.5 through 8.8](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#85-production-read-only-checks): production read-only checks,
   backup key and off-host location, both domains' provider callbacks, and an `AVAILABLE` boot-volume backup.

Record only pass/fail, counts and approved evidence fields. A failure stops the sequence.

## 3. Publish the frozen image (dispatch)

This is the first command that changes external state. A teammate must approve `ghcr-publishing` after checking the head SHA
and green prerequisite jobs.

```bash
gh workflow run publish-image.yml --ref hw3-milestone2 -f release_sha="$RELEASE_SHA"
gh run list --workflow publish-image.yml --branch hw3-milestone2 --limit 3 \
  --json databaseId,headSha,status --jq '.[]|"\(.databaseId) \(.headSha) \(.status)"'
export PUBLISH_RUN_ID=<run whose headSha equals RELEASE_SHA>
gh run watch "$PUBLISH_RUN_ID"
```

Then run [9.3](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#93-manifest-and-registry-identity) exactly. Pass only if all five manifest
checks are `True`, the workflow is `workflow_dispatch`/`success` on `hw3-milestone2` at `RELEASE_SHA`, and the read identity can
pull the package. This freezes `PUBLISH_RUN_ID`, the manifest, `image_reference` and `image_id`.

## 4. Lab: deploy the published image and retain rollback

Run [10.1 through 10.8](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#10-lab-deployment-of-the-published-digest) in order. The irreducible
sequence is:

1. Record the current release and compatibility id; refuse an unresolved reservation; make the database and configuration
   backups.
2. Install gateway stage A if needed and prove it does not expose a `/v1` route from the old image.
3. Check out exactly `RELEASE_SHA`; validate staged names, roles, password matches, origin, disabled provider flags, fake model,
   and exact forwarded-address allow lists. Rebaseline `rec-s1-deploy-b` once. If this fails, restore the saved files and old
   checkout, then repeat with the same old compatibility id.
4. Pull the published digest, prove its Docker image id equals the manifest, save it, run the smoke test, and register the
   passed receipt in the rehearsal bundle.
5. Back up and migrate the existing database forward to `0010`. Never downgrade it.
6. `deploy --rehearsal`; require `host_verified_pending_external_checks`. A readiness failure must restore
   `rec-s1-deploy-b` automatically.
7. From the laptop run the TLS-validating gateway checks. Only after they pass, run `finalize` with
   `--external-checks-source operator_manual`. For an interruption, run `recover` with the same deployment id; do not delete
   the reservation.
8. Prove `401, 403, 403, 401` for gateway trust, all six local health/readiness requests are `200`, and the known-good commit
   and image id equal the manifest (**G2**).

## 5. Lab: mandatory live validation

Use the exact rows in the [validation matrix](HW3-M2-FINAL-VALIDATION-MATRIX.md). Put the date, `RELEASE_SHA`, `image_id` and
`pass`/`fail` in every result; a test or script existing is not a pass.

1. **G3 — authentication:** `AUTH-01,03,04,05,06,08,10,11,12` with real Slack browser sign-in, cookie attributes, CSRF,
   CLI PKCE, revocation, restart persistence, gateway/API separation and logout.
2. Providers, one at a time: Dropbox, Trello, Calendar. Before each provider, save `.env`, enable only its
   `PRODUCTION_USER_<P>_OAUTH` flag, and rebaseline using the current known-good compatibility id. Run `PROV-00` and the
   provider's gate rows. Restore the saved file and rebaseline with the same id if any rebaseline fails.
3. **G4 — agent and ownership:** `AGT-01,08`, `ISO-07`, `OBS-01,02`. Require a signed-in gateway run, valid Trello-list choice,
   approval before writing, a document only in `U1`'s Dropbox, one request id in both services, and manifest identity.
4. **G5 — isolation:** `ISO-01..05` with both users. Each sees only their own connections, workflows, proposals and agent
   runs. Run `PROV-08` too: a missing personal connection must fail, never fall back to the shared account.
5. Run `OBS-05` on the lab: agent pause refuses a run; write pause refuses approval before a write but still permits reject;
   after resume the proposal writes exactly once.
6. **G10:** if every gate passed, the team signs the launch decision in
   [LAUNCH-READINESS section 5](LAUNCH-READINESS.md#5-launch-decision-rubric-107). Any security stop is `not ready`, without
   exception.

## 6. Prepare production without weakening M1

Run [12.1 through 12.9](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#12-production-preparation) exactly during the announced window.
The required results are:

- M1 identity, loopback binding and 20/20 external checks remain correct; disk has at least 3 GiB free; memory and swap are
  safe; both certificates cover the window.
- Staged files are mode 600, required names exist, role/password booleans are true, the model and all provider flags are still
  fake/off. Shared and per-user Dropbox/Trello keys compare `same` (**G6**) without printing values.
- Save M1 env, Nginx, secret checksums and commit; the boot-volume backup is `AVAILABLE` (**G7**). Keep the legacy rollback
  image and old containerd store.
- Recreate M1 successfully with the fail-closed first-deployment file; install `db.env` and `agent.env`; check out exactly
  `RELEASE_SHA`; pull the manifest digest and prove its image id; initialize/migrate PostgreSQL to `0010`; verify grants,
  internal database network and no host port 5432.
- Install gateway stage A; require `nginx -t`, 20/20, authenticated provider health `200`, and `/v1/projects` still `404` from
  M1. Configure the corrected backup command, but do not remove M1 or its saved inputs.

Failure before production deployment: use the restore block in [12.5](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#125-preserve-the-m1-inputs),
then require 20/20 and provider health again.

## 7. Production deployment (dispatch) and approval

Recheck the freeze, signed G10 decision, `AVAILABLE` backup, certificate, no reservation, M1 fail-closed configuration, database
`0010` and gateway stage A. A teammate must approve `oci-m2-digest-deployment` only when both inputs match the recorded release.

```bash
test "$(gh api repos/$GH_REPO/git/ref/heads/hw3-milestone2 --jq .object.sha)" = "$RELEASE_SHA"
gh workflow run deploy-image-oci.yml --ref hw3-milestone2 \
  -f release_sha="$RELEASE_SHA" -f publication_run_id="$PUBLISH_RUN_ID"
gh run list --workflow deploy-image-oci.yml --limit 3 --json databaseId,headSha,status \
  --jq '.[]|"\(.databaseId) \(.headSha) \(.status)"'
export DEPLOY_RUN_ID=<run whose inputs and headSha match the release>
gh run watch "$DEPLOY_RUN_ID"
```

Pass: the workflow records `host_verified_pending_external_checks`, runs protected outside checks, then records `succeeded`.
On a red run, require `rollback_succeeded` and M1 outside checks. For `manual_recovery_required` or `unconfirmed`, stop and use
the same deployment id with the runbook's `recover` procedure; never finalize, re-dispatch or delete the reservation first.

## 8. Production activation and restricted launch

1. Run [13.3](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#133-verify): six local requests `200`, API metrics and known-good equal the
   manifest, three healthy containers, both rollback tags, 20/20 outside checks and shared provider health `200`.
2. Run [13.4](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#134-trust-discover-rebaseline-once-prove): save both env files, discover the
   production gateway, add only that gateway plus fixed agent address `10.254.254.3`, rebaseline once, then prove
   `401, 403, 403, 401` and all gateway checks (**G8**). On failure restore both files and repeat with the same compatibility id.
3. Enable Dropbox, Trello and Calendar one at a time. Save, rebaseline, and validate each before proceeding. Never enable the
   real model without the owner's key and spending-limit authorization.
4. With `U1` and `U2`, run every matrix gate row whose environment includes Prod. Require the correct personal providers,
   `404` for the other user's resources, approval before writes and the document only in the caller's Dropbox (**G9**).
5. Observe 15 minutes with no 5xx and memory inside limits; restrict launch to at most 10 simultaneous test users and files no
   larger than 10 MiB.

Pause new agent work immediately on an alert, stuck run, spending limit, swap above 1 GiB or memory below 200 MiB for five
minutes. Roll back on any security stop, readiness failure, failed outside check, more than 5% 5xx for five minutes, or more
than 1% 5xx for a day. Application rollback, database restore and Docker-store rollback are different procedures; use
[runbook section 15](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#15-rollback-three-different-things) for the matching failure only.

## 9. Mandatory operational evidence before submission

Deployment success does not complete Milestone 2. Before submission:

1. A non-author performs the off-host database restore and records RPO/RTO using
   [5.6](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#56-separate-requirement-non-author-database-restore-off-host-copy-rpo-and-rto).
2. Capture post-release VM measurements and the status view (`OBS-03,07`), run the alert drill on the lab with delivery and
   clearing confirmed by a non-author (`OBS-04`), record model latency/cost when authorized (`OBS-08`), and keep the lab stop-
   switch result (`OBS-05`). Exact commands and evidence destinations are in
   [section 14](HW3-M2-FINAL-EXECUTION-RUNBOOK.md#14-observability-and-launch-evidence-annies-handoff).
3. Run the first production backup, copy it off-host and record its checksum. Confirm the merged prompt/tool evaluation and
   product brief, then complete the launch recommendation and staff onboarding items in the
   [final checklist](HW3-M2-FINAL-RELEASE-CHECKLIST.md).
4. Create the GitHub Release only after the production evidence is complete, then lift the freeze. Evidence PRs merge after
   the release; the optional Slack bot remains out of this release.

The evidence files contain only release ids, image ids, counts, timings, verdicts and sanitized screenshots. They never contain
addresses, credentials, cookies, user ids, provider data, raw logs or file contents.
