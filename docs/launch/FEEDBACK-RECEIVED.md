# Launch feedback received, and what we decided (rubric 13)

Every issue a reviewing team or user filed gets one row: a visible disposition (**fixed**, **planned** or **declined**),
the teammate who decided (the "informed captain"), and a reason tied to the intended user, a key scenario or an
observation. The same disposition is posted as a comment on the issue before it is closed.

**Status, Dec 9:** an outside reviewer (GitHub user `peoplepeople000`) filed three issues on Dec 9 after trying the
deployed product with the documented steps: [#163](https://github.com/Dayana20/sandbox/issues/163), [#164](https://github.com/Dayana20/sandbox/issues/164) and [#165](https://github.com/Dayana20/sandbox/issues/165). Each has a
disposition below, was answered on the issue and closed, and carries the `launch-feedback` label
([one filter](https://github.com/Dayana20/sandbox/issues?q=label%3Alaunch-feedback)). The label is also on
[#150](https://github.com/Dayana20/sandbox/issues/150), the team's own smoke-test finding, fixed in #151.

## How a decision is made

1. One named teammate owns the issue and reads the evidence: the reporter's steps, the run or workflow record, the brief.
2. They ask for the strongest opposing view (a teammate, the reporter or another user) and record it.
3. They decide, check the decision against the [discovery notes](../PRODUCT-BRIEF.md#3-evidence) and what the most engaged
   users did ([traction](TRACTION.md)), and state the trade-off.
4. Fixes go first to problems that blocked a key scenario (sign-in, connections, S1, S2), then everything else.
5. A fix is rerun with the reporter's own steps; any fix touching a write, a provider connection or user data is rechecked
   against the approval and isolation rules (Part II, section 9). The issue links the pull request and the release.

## Dispositions

| Issue | What the user hit | Decision | Captain | Reason | Pull request and release | Rerun result |
| --- | --- | --- | --- | --- | --- | --- |
| [#163](https://github.com/Dayana20/sandbox/issues/163) | Asking in plain English ("Prepare my Friday review for ATLAS") failed with `HTTP 401 expired_secret_key`; the numbered menu worked | **fixed** | Shini | The agent path is the key scenario and the Demo Day live run. Reproduced on Dec 9 with the same `401`, which comes from the model provider, not the CLI | Configuration only: the model key on the server was replaced. No new image; production stays on `hw3-m2-1.2.0` | Dec 9: the same question rerun on production; the agent asked for the Trello list, then reported notes, issues and meetings |
| [#164](https://github.com/Dayana20/sandbox/issues/164) | After Slack sign-in, the browser showed raw JSON at `/v1/me` instead of the next step | **fixed** | Shini | Sign-in is the first step of every key scenario; a user who cannot find the Connect page stops there | #147, released in `hw3-m2-1.2.0`, deployed Dec 9 at 04:57 UTC | Dec 9, 2:32 PM ET (19:32 UTC), Annie: a fresh Slack sign-in in a private window landed on "Connect your accounts" (`/v1/connections`), not JSON, on `hw3-m2-1.2.0` |
| [#165](https://github.com/Dayana20/sandbox/issues/165) | `/v1/connections` returned `502 Bad Gateway` twice, then showed "All set" about a minute later | **planned** | Shini | Most likely the 1.2.0 deployment restart (the API container started at 04:55:53 UTC); no data or connection was lost. A deployment with no restart gap costs more than it saves for about 10 users; announcing the window is cheap | No code change: production deployments are announced in the team and launch channels beforehand | The reporter's own retry a minute later showed all three connections |

## Decision record: the most consequential call

**The call: [#163](https://github.com/Dayana20/sandbox/issues/163), fix the model key on Demo Day instead of demoing around it.**

- **Request.** A reviewer could not run the advertised plain-English task: the agent answered `401 expired_secret_key`.
- **What the records say.** Preparing a review by asking the agent is the key scenario and the Demo Day live run
  ([DEMO-DAY.md](DEMO-DAY.md)). The numbered menu and the Slack bot's fixed workflow do not use the model and kept working,
  and the reviewer finished a review that way, so no one lost work.
- **Strongest objection (raised by Annie).** Do not touch production on Demo Day: 1.2.0 had just passed its acceptance
  checks (runbook 13.3 and ISO-09), and any change on the server puts that verified state at risk. Demo the numbered menu,
  which needs no model, and show the Dec 7 recording of the agent path
  ([s1-prepare-review-2026-12-07.mp4](../evidence/launch/s1-prepare-review-2026-12-07.mp4)) instead.
- **Decision.** Replace the key, as a configuration change only: no new image, no redeployment, the release unchanged.
- **Trade-off.** A change to production after acceptance, in exchange for the key scenario working live as designed,
  rather than a recording of it. It was limited to the model key, and the reporter's own steps were rerun afterwards.
- **Why it stands.** The rerun passed. The menu remains the fallback if the model provider fails again.
