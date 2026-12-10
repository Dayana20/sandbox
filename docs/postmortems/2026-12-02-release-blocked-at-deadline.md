# Postmortem: the Milestone 2 release was blocked for six hours, Dec 2–3, 2026

**Type:** real incident, blameless. **Author:** Shini. **Reviewed by:** Annie Jain (Dec 8). **Part of:** the [retrospective](../launch/RETROSPECTIVE.md), section 4. **Status:** six fixes done; three
follow-ups open with owners, applied first to the `hw3-m2-1.2.0` release.

Nothing here assigns blame. Every cause below is in the release process or the system, and each fix is a change to
one of them.

## Summary

On the Milestone 2 deadline (Dec 2, 6:30 PM ET = 23:30 UTC), the integrated release could not be published. The
publication workflow ran for the first time at 22:43 UTC and failed four times in a row, each time on a different,
unrelated problem. After the image was finally published, deploying it failed twice more, once on the lab and once on
production. Six separate blockers were found and fixed one at a time. The release was deployed to production at
05:08 UTC on Dec 3 (12:08 AM ET), about 5.5 hours after the deadline, and published as
[`hw3-m2-1.0.0`](https://github.com/Dayana20/sandbox/releases/tag/hw3-m2-1.0.0) at 05:18 UTC.

Every check that failed, failed safely. No unverified image was deployed, nothing was half-replaced, and the
Milestone 1 service kept answering the whole time.

## User impact

- **Launch week started Dec 2 for every team.** Until 05:08 UTC on Dec 3, users could reach only the Milestone 1
  storage API. Slack sign-in, provider connections and the agent were not available.
- **No data was lost or at risk.** Every failure stopped before anything was replaced. Production `/health` stayed `200`,
  and a database backup had been taken and test-restored before the release started.
- **The launch itself slipped.** The team's attention went to the release that evening, and the
  [launch post](https://nyu-cwf8604.slack.com/archives/C0C13TUUZJ5/p1796351407856339) reached the class's #general channel only on Dec 3 at 9:30 PM ET, a day into the launch window. The launch-week traction report counts **0 external users**
  ([TRACTION.md](../launch/TRACTION.md)). This link is our reading of the timeline, not a
  measured cause.

## Timeline (UTC; ET is UTC−5)

| Time | Event |
| --- | --- |
| Dec 2, 22:43 | First publication run [46987872787](https://github.com/Dayana20/sandbox/actions/runs/46987872787) on `77de890` **fails at mypy**: the publication workflow did not install the CLI client, which #74 had added to CI only |
| 23:00 | #129 merged: the publication workflow installs the CLI before tests and mypy |
| 23:01 | Run [46990710770](https://github.com/Dayana20/sandbox/actions/runs/46990710770) on `ea11edc` **fails at the smoke test**: it still pinned Team 4's Trello `v1.0.0` after #114 moved the reviewed pin to `v1.2.0`. Nothing was pushed |
| 23:15 | #132 merged: the smoke test asserts the `v1.2.0` pin |
| 23:16 | Run [46992994526](https://github.com/Dayana20/sandbox/actions/runs/46992994526) on `094560f` builds, passes its smoke test, gets approval, pushes, then **fails the identity check**: the runner's Docker uses the containerd image store, where the image ID is the manifest digest, not the configuration digest the check compares. No release manifest, so the pushed image is not a release |
| 23:30 | **Deadline (6:30 PM ET).** Release status recorded: no image published; production on Milestone 1 ([release record](../evidence/release/hw3-m2-release-2026-12-02.md)) |
| 23:35 | #134 merged: the runner uses the classic image store |
| Dec 3, 00:21–01:40 | Eight more pull requests merge into the release branch, including the Slack bot (#105, #137) and the Connect page (#138). Each merge moves the branch tip that publication requires |
| 01:57 | Run [47015776035](https://github.com/Dayana20/sandbox/actions/runs/47015776035) on `dcd2ce9` **fails at the Slack bot's smoke test**: `No module named 'rich'`. The bot imports the CLI's formatter, which needs `rich`. That package is a CLI dependency, not a runtime one. The test that listed the bot's imports was written by hand and missed that module |
| 02:25 | #143 merged: the image ships without the bot for now |
| 02:32 | Run [47020554113](https://github.com/Dayana20/sandbox/actions/runs/47020554113) on `cd91645` **succeeds**: the first published image |
| ~02:35–02:57 | **Lab deploy fails** before replacing anything: `the release image could not report its database schema`. The release tool's one-off container asked for the API's fixed network address (added in #111), which the running API already held |
| 03:06 | #144 merged: the schema report runs without the fixed address |
| 03:13 | Run [47026028480](https://github.com/Dayana20/sandbox/actions/runs/47026028480) on `2f658fd` succeeds |
| 04:26 | **Production deploy** [47035316589](https://github.com/Dayana20/sandbox/actions/runs/47035316589) **fails** before replacing anything: `required compatibility file is unreadable`. The tool fingerprints every secret file, and production's Team 5 token file is owned by the container user, mode 0400, which the operator account cannot read. Milestone 1 kept serving |
| 04:39 | #145 merged: the tool asks `sudo -n sha256sum` for the digest of a file it cannot read, without reading the contents |
| 04:47 | Run [47037813369](https://github.com/Dayana20/sandbox/actions/runs/47037813369) on `d639002` succeeds |
| 05:04–05:08 | Production deploy [47039934235](https://github.com/Dayana20/sandbox/actions/runs/47039934235) **succeeds** |
| 05:18 | `hw3-m2-1.0.0` published |

## What went well

- **Everything failed closed.** The identity check refused a correctly pushed but unverifiable image. The deploy tool
  stopped before replacing anything, twice. Production never ran an unverified image and never went down.
- **Each fix was small and tied to its evidence.** Every fix PR names the failed run and quotes its error, changes
  only what that error required, and was approved by a teammate before merging.
- **Recovery did not depend on the author.** A non-author had already rehearsed rolling back a release
  ([evidence](../evidence/recovery/independent-shini-2026-12-02.md)), and the backup was restored and checked before
  the change.

## Contributing causes

| Cause | How it showed up |
| --- | --- |
| **The release path ran for the first time on the deadline evening.** The publication and deployment workflows had not run end to end on this branch before Dec 2, 22:43 | Six blockers were found one per run, serially. Each run takes 5–8 minutes plus an approval, so finding them took six hours |
| **Pull-request CI and the release path checked different things.** CI installed the CLI and publication did not. The Trello pin lived in two places. The bot's dependencies were listed by hand | Three of the six blockers (#129, #132, #143) were changes that passed CI and broke only publication |
| **The release branch kept moving during the freeze.** Publication requires the branch tip, and 21 pull requests merged between 22:00 and 04:47, including two new features | Each merge made a prepared publication stale. The Slack bot merged at 00:21 and caused the fourth failure |
| **The runner and the hosts differ, and so do the lab and production.** The runner used a different image store than the hosts. The fixed address and production's secret-file ownership existed only on the hosts | Three blockers (#134, #144, #145) could not appear in CI. They appeared only on the real runner or host |

## Follow-up actions

| Action | Owner | Due | Status |
| --- | --- | --- | --- |
| The publication workflow installs the CLI before tests and mypy | Yashwanth | Dec 2 | **done** (#129) |
| The runner uses the classic image store, like the hosts | Yashwanth | Dec 2 | **done** (#134) |
| The release tool's schema report does not take the API's fixed address | Yashwanth | Dec 3 | **done** (#144) |
| The deploy tool can fingerprint a secret file owned by the container user | Yashwanth | Dec 3 | **done** (#145) |
| The bot's dependency test follows the real imports instead of a hand-written list; `rich` is pinned and the bot ships again | Laya, Yashwanth | Dec 6 | **done** (#146; deployed in `hw3-m2-1.1.0`) |
| A reviewer of a PR that adds a package or a service also checks the publication workflow and the Compose files | Team | Dec 3 | **done** in practice (see the [PR #74 trace](../evidence/process/pr-74-trace.md)); not yet written into WORKFLOW.md |
| **Freeze the release branch** from publication until deployment: no merges, documentation included. Announce the freeze in the team channel | Shini | `hw3-m2-1.2.0`, Dec 8 | open |
| **Rehearse publish and deploy before the deadline**: for the next release, run the full path on the lab at least a day ahead, on the branch that will ship | Yashwanth | next release | open |
| Keep one copy of each pinned value: the smoke test reads the reviewed partner pins instead of repeating them | Yashwanth | next release | open |

## Lesson

Readiness evidence about the parts (tests, a lab rehearsal of recovery, a capacity run) did not show that the
**release path** worked on the branch we were shipping. A release is ready only after that path has run end to end
on that branch, early enough to fix what it finds.
