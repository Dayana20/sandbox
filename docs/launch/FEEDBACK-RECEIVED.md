# Launch feedback received, and what we decided (rubric 13)

Every issue a reviewing team or user filed gets one row: a visible disposition (**fixed**, **planned** or **declined**),
the teammate who decided (the "informed captain"), and a reason tied to the intended user, a key scenario or an
observation. The same disposition is posted as a comment on the issue before it is closed.

**Status, Dec 16:** every fix below is live on production (`hw3-m2-1.2.1`, deployed Dec 15). An outside reviewer (GitHub user `peoplepeople000`) filed three issues on Dec 9 after trying the
deployed product with the documented steps: [#163](https://github.com/Dayana20/sandbox/issues/163), [#164](https://github.com/Dayana20/sandbox/issues/164) and [#165](https://github.com/Dayana20/sandbox/issues/165). Team 6 (Faiz) filed
[#169](https://github.com/Dayana20/sandbox/issues/169) the same evening with three problems and eight smaller points; each
point has its own row. Each issue has a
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
| [#169](https://github.com/Dayana20/sandbox/issues/169) (1) | Signed out, the CLI welcome screen said the agent was down; "Check the services" said it was up | **fixed** | Annie | The first screen every new user sees; it sent them looking for a fault that was not there. Same 401 rule as "Check the services" | #170, released in `hw3-m2-1.2.1`, deployed Dec 15 at 02:54 UTC | CLI test: a gateway answering `401` shows "Everything's awake and ready" |
| [#169](https://github.com/Dayana20/sandbox/issues/169) (2) | Signed out, commands said "Run /login <name> first", which is the local dev sign-in | **fixed** | Annie | Sign-in is the first step of every key scenario. On the real server the hint now names Slack sign-in (`/login` or menu 1); the local stack keeps the name form | #170, released in `hw3-m2-1.2.1`, deployed Dec 15 at 02:54 UTC | CLI test: signed out on a real server, `/readiness` points to Slack sign-in |
| [#169](https://github.com/Dayana20/sandbox/issues/169) (3) | The "Try it" address opened raw JSON | **fixed** | Annie | A new user had nothing to click. Browsers go to the Connect page, which starts Slack sign-in; uptime checks and API clients still get JSON | #170, released in `hw3-m2-1.2.1`, deployed Dec 15 at 02:54 UTC | API tests: `Accept: text/html` gets `303` to `/v1/connections`; JSON otherwise |
| [#169](https://github.com/Dayana20/sandbox/issues/169) (4) | The launch post says approving schedules the meeting; it is scheduled only when a time is given | **fixed** (wording), **planned** (agent asks for a time) | Annie | The post promised more than the product does. Correcting the post is immediate; having the agent ask for a time changes the approval flow and needs its own review | #170, released in `hw3-m2-1.2.1`, deployed Dec 15 at 02:54 UTC for the wording | Launch post and getting-started page say a meeting is scheduled only with a start and end time |
| [#169](https://github.com/Dayana20/sandbox/issues/169) (5) | Google Calendar grants expire after 7 days while the Google app is in testing; `/privacy` asks for the gateway login | **fixed** (notice), **planned** (publish the app) | Annie | Users from launch week lose Calendar on Dec 10 to 16. Saying so where they reconnect is cheap; publishing needs a public privacy page and Google's review | #170, released in `hw3-m2-1.2.1`, deployed Dec 15 at 02:54 UTC for the notice | Connect page test: the page states the seven-day limit |
| [#169](https://github.com/Dayana20/sandbox/issues/169) (6) | `documentagent: command not found` after `uv tool install` on macOS | **fixed** | Annie | Install is step 4 of the guide; a user who stops here never reaches the key scenario | #170, released in `hw3-m2-1.2.1`, deployed Dec 15 at 02:54 UTC | The Connect page and getting-started step 4 give `uv tool update-shell` |
| [#169](https://github.com/Dayana20/sandbox/issues/169) (7) | The posted launch message lists Python 3.14 and git; the release wheel needs only `uv` | **fixed** | Annie | Outdated since 1.2.0; the posted message is not edited, the repository copy records the correction | #170, released in `hw3-m2-1.2.1`, deployed Dec 15 at 02:54 UTC | LAUNCH-POST.md notes the change |
| [#169](https://github.com/Dayana20/sandbox/issues/169) (8) | The Releases page marks `hw3-m2-1.0.0` as Latest | **fixed** | Annie | A user following the Releases page would install the old client | No code change: `hw3-m2-1.2.0` marked Latest on GitHub, then `hw3-m2-1.2.1` when it was released | The Releases page shows the newest release (`hw3-m2-1.2.1`) as Latest |
| [#169](https://github.com/Dayana20/sandbox/issues/169) (9) | `documentagent files` words sign-in differently; `/help` still lists `/meeting` | **fixed** | Annie | Both use the Milestone 1 routes production stopped serving in #157. On the real server they now say so, and `/help` and the menu leave them out | #170, released in `hw3-m2-1.2.1`, deployed Dec 15 at 02:54 UTC | CLI test: `/files` and `/meeting` stop with a clear message; `/help` omits them |
| [#169](https://github.com/Dayana20/sandbox/issues/169) (10) | Trello access lasts one day (`"expiration": "1day"`); Trello also offers `30days` | **declined** | Annie | A one-day token limits what a leaked token can do with a user's boards. Reconnecting is one click and the Connect page and guide say so; reviews are weekly, so most sessions reconnect once | No change | Not applicable |
| [#169](https://github.com/Dayana20/sandbox/issues/169) (11) | nginx shows its version; `/docs` is titled "Document Storage Service 0.1.0" | **fixed** | Annie | The version helps an attacker and the title confuses users. Both are one-line changes | #170, released in `hw3-m2-1.2.1`, deployed Dec 15 at 02:54 UTC; the nginx change was installed on the gateway on Dec 15 at 03:49 UTC | API test suite passes with the new title; nginx config test passes |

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
