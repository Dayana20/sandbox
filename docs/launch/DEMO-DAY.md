# Demo Day: the product demo video

**Recording:** https://youtu.be/FyTulZUC2hY (about five minutes, one minute per team member). We submitted a recording
instead of presenting live; the TA confirmed that the length may run past three minutes. An earlier three-minute cut,
without Yashwanth, is https://youtu.be/jdWoG4s6LXA.

Rubric 15: the problem and our insight, one key scenario run on the deployed product with its result checked, what we
learned from launch and what we would build next, with each presenter covering the parts they built. Presenters, in
order: Dayana, Shini, Annie, Laya and Yashwanth.

**Recorded on `hw3-m2-1.2.0`**, the release in production at the time. Production has run `hw3-m2-1.2.1` since Dec 15;
its rollback target is 1.2.0. **"About $29 a month" is the server cost on a paid VM.** Production runs on Oracle's
Always Free tier at $0 today ([COST.md](../COST.md)); about 6 users paying $5 would cover a paid VM
([UNIT-ECONOMICS.md](../extensions/UNIT-ECONOMICS.md)).

## What the video shows

| Order | Who | Part | What is shown |
| --- | --- | --- | --- |
| 1 | Dayana | The problem and the insight | A student or small-team lead copies notes, issues and meetings from Dropbox, Trello and Calendar into a weekly review by hand. The agent drafts the review, and nothing is saved until the user approves it. Each user sees only their own data. |
| 2 | Shini | Sign in, connect, and what we learned | Slack sign-in on `https://syncflow.duckdns.org`, then the Connect page with Dropbox, Google Calendar and Trello connected. Launch week ([TRACTION.md](TRACTION.md)): the review worked, but people got stuck in setup, so 1.2.0 made sign-in lead straight to this page and the client install a single command. |
| 3 | Annie | The key scenario through the agent | *"Prepare my Friday review for ATLAS"* in the terminal client: the agent asks which Trello list, shows the proposed document, and saves it only after approval; Dropbox then shows the file. How the agent is limited, evaluated and monitored. |
| 4 | Laya | The Slack bot | `/docagent readiness ATLAS` and `/docagent review ATLAS` for another date, approved with the button; the second review appears in Dropbox. Requests are checked to come from Slack. |
| 5 | Yashwanth | Release, cost and what's next | Releases built from a specific commit, approved by a second person, with automatic rollback. Cost per review and per user. Next: sign in with your own Slack workspace, without joining ours first. |

## Setup used for the recording

- Signed in on the deployed product (`hw3-m2-1.2.0`) with Dropbox, Trello and Google Calendar connected; a project
  `ATLAS` with one note in Dropbox and one `[ATLAS]` card in Trello.
- Dropbox open at `projects/ATLAS/reviews/`, empty for the review date (the starting state).
- The terminal client connected to `https://syncflow.duckdns.org`.

## Questions: who answers what, and the evidence to point to

| Topic | Who | Evidence |
| --- | --- | --- |
| Agent loop, tools, limits, recovery, evaluations, observability | Annie | `docs/AGENT.md`, `docs/evals/README.md`, `docs/SLO-RESULTS.md` |
| Sign-in, provider connections, isolation | Dayana | `docs/HW3-M2-GATEWAY-AUTH.md`, `DESIGN.md` A9 |
| Workflow engine, approvals, database, recovery | Shini | `DESIGN.md`, `docs/evidence/m2-approval-safety.md` |
| CLI, Slack bot, cold run | Laya | `clients/cli/README.md`, `docs/HW3-M2-SLACK-BOT-DEPLOYMENT.md` |
| Deployment, release, capacity, rollback | Yashwanth | `docs/evidence/release/`, `docs/HW3-M2-CAPACITY.md` |

When the honest answer is that we have not measured something, say "we don't know yet" and what would measure it.
