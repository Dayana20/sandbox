# Status: Project Review Agent

Public status for launch week (Dec 2–8, 2026). Updated by the team; the measured values come from the files linked in each row, not from memory. Definitions: [OBSERVABILITY.md, section 8](OBSERVABILITY.md#8-slis-slos-and-error-budget).

**Current status (Dec 16):** **live** at https://syncflow.duckdns.org, release [`hw3-m2-1.2.1`](https://github.com/Dayana20/sandbox/releases/tag/hw3-m2-1.2.1) (deployed Dec 15 at 02:54 UTC, no rollback; Slack bot on). Rollback target: [`hw3-m2-1.2.0`](https://github.com/Dayana20/sandbox/releases/tag/hw3-m2-1.2.0) (deployed Dec 9). Launch decision: **ready with restrictions** ([LAUNCH-READINESS.md, section 5](LAUNCH-READINESS.md#5-launch-decision-rubric-107)). Sign-in is limited to one Slack workspace.

**Known issue (Dec 16):** requests in plain English fail with `401 expired_secret_key`: the model key expired again. Everything else works, including preparing, approving and saving a review from the terminal client's numbered menu or the Slack bot. The key is being replaced as a configuration change (planned Dec 17); see Incidents.

**Read this first:** no one outside the team signed in during launch week ([TRACTION.md](launch/TRACTION.md), sections 2 and 3); the first outside user signed in on Dec 9 (section 9). The launch-week column therefore shows **the team's own runs on production**: they show that the deployed system works, not how it behaves under real users. A row with no production measurement says so.

## Objectives and observed values

| Level 5 objective | Target | Observed before launch (Nov 30 to Dec 2) | Observed in launch week (production, Dec 3 to 8) | Met? |
| --- | --- | --- | --- | --- |
| Availability of the API and the agent | ≥ 99 % of scheduled probes | not measured locally | Since the last restart (Dec 8, 00:35 to 21:23 UTC): **8,919 health requests, 0 answered with an error**; both services and the agent's readiness UP ([status, Dec 8](evidence/observability/status-2026-12-08.md)). Whole week, from the alert checker: **16,882 probes** every 30 s from Dec 3, 05:16 UTC to Dec 9, 02:10 UTC (largest gap 38 s); API up in **99.96 %** (6 down), agent up in **99.96 %** (6 down); 9 probes had either down, each cleared within about a minute ([checker journal](evidence/observability/alerts-checker-journal-2026-12-03-to-08.log)). Before Dec 3, 05:16 UTC: not monitored | **met** (99.96 % against 99 %) from Dec 3, 05:16 UTC; before that unknown |
| Unexpected API failures | < 1 % | 0 of 4,500 ([load test](evidence/observability/load-expected-74bd2ba-20261130T193712Z.md)) | **0 of 308** non-health requests (285 ordinary, 23 provider) returned a 5xx, Dec 8, 00:35 to 21:23 UTC ([status, Dec 8](evidence/observability/status-2026-12-08.md)) | **met** (0.0 %) for that window |
| Ordinary API latency | p95 < 500 ms | 12.3 ms (n = 4,500) | p50 22 ms, **p95 1,479 ms**, p99 2,429 ms (n = 285, estimated from histogram buckets), Dec 8, 00:35 to 21:23 UTC ([status, Dec 8](evidence/observability/status-2026-12-08.md)). Not yet broken down by route | **not met** |
| Agent task completion | p95 < 60 s | 0.73 s with the scripted model (n = 30); real model `gpt-6-luna`: 20.6 s on Dec 1 and 4.1 s on Dec 2 (n = 35 each; [evals](evals/README.md#re-evaluation-after-pr-111-dec-2-2026)) | Runs that completed: p50 4.6 s, **p95 9.4 s** (n = 5); runs that stopped to ask or to wait for approval: p95 4.9 s (n = 8); 0 failed, stopped or interrupted. Model: 25 calls, 0 failed, p95 2.5 s. Dec 8, 00:35 to 21:23 UTC ([status, Dec 8](evidence/observability/status-2026-12-08.md)) | **met** for that window; n is small and all team runs |
| Correct task completion | ≥ 95 % | 30 / 30 (scripted model); 35 / 35 with the real model on Dec 2, checked on provider and API state | **9 / 9** team runs: 3 review proposals approved, saved and verified by reading back; 6 of 6 readiness questions answered ([TRACTION.md](launch/TRACTION.md), section 2). External users: 0 runs | **met for team runs**; n is small and not users |
| Unapproved writes and cross-user reads | 0 | 0 in 33 checks | **0** of 3 proposals written without an approval; 0 "write not confirmed". Cross-user access not exercised (one account per run) | **met** (writes); cross-user **not exercised** |
| Alert reaches the team and clears | delivered and confirmed | drill: fired 21:23:22, confirmed, cleared 21:24:52 ([postmortem](postmortems/2026-11-30-agent-outage-drill.md)) | The checker ran all 6 rules every 30 s from Dec 3, 05:16 UTC to Dec 9, 02:10 UTC ([monitoring check](evidence/launch/monitoring-2026-12-07.md), [checker journal](evidence/observability/alerts-checker-journal-2026-12-03-to-08.log)). **Nothing fired**: the 9 short drops stayed below the firing threshold, so no `alerts.jsonl` was written | **met** (drill); no real alert to deliver |

How launch-week values are collected: `python -m scripts.observability.status --window 0 --markdown docs/evidence/observability/status-<date>.md` on the VM, and the alert checker's `alerts.jsonl` for availability and incidents. The status view counts since each process started, so one reading covers only the time since the last restart (here Dec 8, from 00:35 UTC). Availability and alerts come from the checker's journal (`journalctl -u docstore-alerts`), exported by Yashwanth on Dec 8 and scanned for credentials; `alerts.jsonl` is written only when an alert fires or clears, and it was never created.

## Incidents

| Date | What users saw | Duration | Cause | Postmortem |
| --- | --- | --- | --- | --- |
| Nov 30 (planned drill) | Agent unavailable (simulated, local) | about 2 min | deliberate stop | [link](postmortems/2026-11-30-agent-outage-drill.md) |
| Dec 2–3 (real) | Launch week opened on the Milestone 1 service: no Slack sign-in, provider connections or agent until the release was deployed. Nothing lost; the Milestone 1 API stayed up | about 5.5 h after the 6:30 PM ET deadline (live 12:08 AM ET Dec 3) | Six release blockers found one at a time on the first end-to-end run of the release path | [link](postmortems/2026-12-02-release-blocked-at-deadline.md) |
| Dec 9 (real) | Requests in plain English to the agent failed with `401 expired_secret_key`. Sign-in, connections, the numbered menu and the Slack bot's fixed workflow kept working | Started after Dec 8, 15:30 UTC (last successful agent run) and by Dec 9, 04:39 UTC (first failed run, an outside user's); last failure 14:13 UTC, first successful run again 14:30 UTC. 8 runs failed: 5 by the outside user, 3 by the team ([final traction run](evidence/launch/final-2026-12-15/traction-notes.md)) | The model provider key on the server expired; replaced as a configuration change, no redeployment | none; [#163](https://github.com/Dayana20/sandbox/issues/163) |
| Dec 9 (real) | The Connect page answered `502 Bad Gateway` twice, then showed all three connections | about 1 min, during the 1.2.0 deployment | The API container restarting (it started again at 04:55:53 UTC); no data or connection lost | none; [#165](https://github.com/Dayana20/sandbox/issues/165): deployments are now announced beforehand |
| Dec 16 (real, open) | Requests in plain English fail with `401 expired_secret_key`, as on Dec 9. Sign-in, connections, the numbered menu and the Slack bot's fixed workflow work (a readiness check finished on 1.2.1 at 20:45 UTC) | Started after the team's last successful agent run on Dec 15; first seen Dec 16, 20:45 UTC; open | The model provider key expired again. Replacement planned Dec 17 as a configuration change, with its expiry date recorded so it lasts through grading | none; same cause as [#163](https://github.com/Dayana20/sandbox/issues/163) |

**Defects found in launch week** (not outages):

| Found | What a user hit | Status |
| --- | --- | --- |
| Dec 8 | In the CLI menu, pressing Enter to "skip" the Trello list always failed on production with `Select a valid Trello list ID.` | Fixed in #151 ([#150](https://github.com/Dayana20/sandbox/issues/150)); live since 1.2.0 (Dec 9) |
| Dec 7 | The getting-started page said to put notes under **Apps** in Dropbox; the product reads the top level, so a user got "no notes" with no error | Fixed in #147; live since 1.2.0 (Dec 9) |
| Dec 8 | Fuzzing found inputs that returned a 500 instead of a refusal: two on the Slack bot's public endpoints, before the signature check, and one more after it. No data exposed; nothing accepted that should not be | Fixed in #152 ([fuzzing report](evidence/fuzzing/README.md)); live since 1.2.0 (Dec 9) |
| Dec 9 | Signed out, the terminal client said the agent was down and pointed to the dev sign-in; the home page showed raw JSON ([#169](https://github.com/Dayana20/sandbox/issues/169)) | Fixed in #170; live since 1.2.1 (Dec 15) |

## Did we meet the objectives, and what would we change

**What we can say.** On production, every team run that reached the product finished correctly: 9 of 9, including 3 reviews saved only after approval and verified by reading back. Nothing was written without approval. The monitoring stack (metrics, release label, alert checker) ran on the deployed release all week.

**What the metrics show (Dec 8, 00:35 to 21:23 UTC).** Over the week the API and the agent were each up in 99.96 % of 16,882 probes, and no alert fired. On Dec 8, no request failed with a 5xx (0 of 308, and 0 of 8,919 health checks), and agent runs met their time objective (p95 9.4 s against 60 s). **Ordinary API latency did not meet its objective**: p95 1,479 ms against 500 ms, on 285 requests, all from the team's own use; which routes are slow has not been investigated yet.

**What we cannot say.** We do not know these values under real use: no external user signed in, the metrics readings cover one day since the last restart, and nothing was monitored before Dec 3, 05:16 UTC. A team sample is a working check, not evidence that the objectives hold for users.

**What we would change.**

1. **Read the objectives daily, not at the end.** The collection command was written down, but no daily summary was committed during the week (`docs/evidence/observability/` has no `status-<date>.md` for Dec 3 to 8), so the summary is being gathered after it. Next time: one teammate runs it each morning and posts the numbers.
2. **The biggest miss was not an objective but the launch.** The release went live 5.5 hours late and the launch post reached the class a day later (Dec 3, 9:30 PM ET); no one outside the team signed in, so the objectives were never tested by real traffic ([postmortem](postmortems/2026-12-02-release-blocked-at-deadline.md)). The release-freeze and rehearsal follow-ups come before any objective tuning.
3. **Add an objective for the start of the funnel.** Every objective here assumes a signed-in user. "Share of sign-in starts that finish" would have shown the empty launch (18 starts, 4 finished, all team; [TRACTION.md](launch/TRACTION.md), section 3) on day one.
