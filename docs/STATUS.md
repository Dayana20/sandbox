# Status: Project Review Agent

Public status for launch week (Dec 2–8, 2026). Updated by the team; the measured values come from the files linked in each row, not from memory. Definitions: [OBSERVABILITY.md, section 8](OBSERVABILITY.md#8-slis-slos-and-error-budget).

**Current status (Dec 8):** **live** at https://syncflow.duckdns.org, release [`hw3-m2-1.1.0`](https://github.com/Dayana20/sandbox/releases/tag/hw3-m2-1.1.0) (pre-release, deployed Dec 7, Slack bot on). Launch decision: **ready with restrictions** ([LAUNCH-READINESS.md, section 5](LAUNCH-READINESS.md#5-launch-decision-rubric-107)). Sign-in is limited to one Slack workspace. Next release: `hw3-m2-1.2.0`.

**Read this first:** no one outside the team signed in during launch week ([TRACTION.md](launch/TRACTION.md), sections 2 and 3). The launch-week column therefore shows **the team's own runs on production**: they show that the deployed system works, not how it behaves under real users. A row with no production measurement says so.

## Objectives and observed values

| Level 5 objective | Target | Observed before launch (Nov 30 to Dec 2) | Observed in launch week (production, Dec 3 to 8) | Met? |
| --- | --- | --- | --- | --- |
| Availability of the API and the agent | ≥ 99 % of scheduled probes | not measured locally | The alert checker has probed both services since about Dec 3 ([monitoring check](evidence/launch/monitoring-2026-12-07.md)). Its record (`alerts.jsonl`) is on the VM: **not yet summarized** | **not yet known** |
| Unexpected API failures | < 1 % | 0 of 4,500 ([load test](evidence/observability/load-expected-74bd2ba-20261130T193712Z.md)) | Not yet summarized from production `/metrics` | **not yet known** |
| Ordinary API latency | p95 < 500 ms | 12.3 ms (n = 4,500) | Not yet summarized from production `/metrics` | **not yet known** |
| Agent task completion | p95 < 60 s | 0.73 s with the scripted model (n = 30); real model `gpt-6-luna`: 20.6 s on Dec 1 and 4.1 s on Dec 2 (n = 35 each; [evals](evals/README.md#re-evaluation-after-pr-111-dec-2-2026)) | Not timed. Every recorded team run finished within the CLI session ([smoke test](evidence/launch/smoke-test-2026-12-07.md)) | **not yet known** |
| Correct task completion | ≥ 95 % | 30 / 30 (scripted model); 35 / 35 with the real model on Dec 2, checked on provider and API state | **9 / 9** team runs: 3 review proposals approved, saved and verified by reading back; 6 of 6 readiness questions answered ([TRACTION.md](launch/TRACTION.md), section 2). External users: 0 runs | **met for team runs**; n is small and not users |
| Unapproved writes and cross-user reads | 0 | 0 in 33 checks | **0** of 3 proposals written without an approval; 0 "write not confirmed". Cross-user access not exercised (one account per run) | **met** (writes); cross-user **not exercised** |
| Alert reaches the team and clears | delivered and confirmed | drill: fired 21:23:22, confirmed, cleared 21:24:52 ([postmortem](postmortems/2026-11-30-agent-outage-drill.md)) | The checker runs on the VM for the deployed release ([monitoring check](evidence/launch/monitoring-2026-12-07.md)). Whether anything fired: in `alerts.jsonl`, **not yet summarized** | **not yet known** |

How launch-week values are collected: `python -m scripts.observability.status --window 0 --markdown docs/evidence/observability/status-<date>.md` on the VM, and the alert checker's `alerts.jsonl` for availability and incidents. **Owner of the missing rows: Yashwanth** (VM access); they are filled in from those two files.

## Incidents

| Date | What users saw | Duration | Cause | Postmortem |
| --- | --- | --- | --- | --- |
| Nov 30 (planned drill) | Agent unavailable (simulated, local) | about 2 min | deliberate stop | [link](postmortems/2026-11-30-agent-outage-drill.md) |
| Dec 2–3 (real) | Launch week opened on the Milestone 1 service: no Slack sign-in, provider connections or agent until the release was deployed. Nothing lost; the Milestone 1 API stayed up | about 5.5 h after the 6:30 PM ET deadline (live 12:08 AM ET Dec 3) | Six release blockers found one at a time on the first end-to-end run of the release path | [link](postmortems/2026-12-02-release-blocked-at-deadline.md) |

**Defects found in launch week** (not outages):

| Found | What a user hit | Status |
| --- | --- | --- |
| Dec 8 | In the CLI menu, pressing Enter to "skip" the Trello list always failed on production with `Select a valid Trello list ID.` | Fixed in #151 ([#150](https://github.com/Dayana20/sandbox/issues/150)); live with the next release |
| Dec 7 | The getting-started page said to put notes under **Apps** in Dropbox; the product reads the top level, so a user got "no notes" with no error | Fixed in #147; live with the next release |
| Dec 8 | Fuzzing found inputs that returned a 500 instead of a refusal: two on the Slack bot's public endpoints, before the signature check, and one more after it. No data exposed; nothing accepted that should not be | Fixed in #152 ([fuzzing report](evidence/fuzzing/README.md)); live with the next release |

## Did we meet the objectives, and what would we change

**What we can say.** On production, every team run that reached the product finished correctly: 9 of 9, including 3 reviews saved only after approval and verified by reading back. Nothing was written without approval. The monitoring stack (metrics, release label, alert checker) ran on the deployed release all week.

**What we cannot say.** We do not know availability, latency or error rate under real use: no external user signed in, and the production probe and metrics summaries have not yet been read off the VM. A 9-run sample from the team is a working check, not evidence that the objectives hold for users.

**What we would change.**

1. **Read the objectives daily, not at the end.** The collection command was written down, but no daily summary was committed during the week (`docs/evidence/observability/` has no `status-<date>.md` for Dec 3 to 8), so the summary is being gathered after it. Next time: one teammate runs it each morning and posts the numbers.
2. **The biggest miss was not an objective but the launch.** The release went live 5.5 hours late and the launch post did not go to the class in the window, so the objectives were never tested by real traffic ([postmortem](postmortems/2026-12-02-release-blocked-at-deadline.md)). The release-freeze and rehearsal follow-ups come before any objective tuning.
3. **Add an objective for the start of the funnel.** Every objective here assumes a signed-in user. "Share of sign-in starts that finish" would have shown the empty launch (18 starts, 4 finished, all team; [TRACTION.md](launch/TRACTION.md), section 3) on day one.
