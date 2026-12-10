# Demo Day: the product demo video

**Recording:** https://youtu.be/jdWoG4s6LXA (three minutes). We submitted a recording instead of presenting live.

Rubric 15: the problem and our insight, one key scenario run on the deployed product with its result checked, what we
learned from launch and what we would build next, with each presenter covering the parts they built. Presenters: Laya,
Dayana, Annie and Shini. Yashwanth (deployment, release and capacity) was not available for the recording; the TA
confirmed that this is fine. His work is listed under questions below.

## What the video shows

| Time | Part | What is shown |
| --- | --- | --- |
| 0:00 to 0:38 | Who and the problem | A student or small-team lead who prepares a weekly project review copies notes, issues and meetings from three tools by hand. |
| 0:38 to 0:55 | The insight (Annie) | Leads want a document they can check, not an AI that acts for them: the agent proposes and the user approves before anything is saved. |
| 0:55 to 1:25 | Sign in and connect (Annie) | Slack sign-in on `https://syncflow.duckdns.org`, then the Connect page with Dropbox, Google Calendar and Trello connected. |
| 1:25 to 1:42 | Install and open the app (Annie) | The one-command install from the release, then sign-in from the terminal client. |
| 1:42 onward | The key scenario, live (Shini) | *"Prepare my Friday review for ATLAS"* on the deployed agent: it asks which Trello list, shows the proposed document, and saves it only after approval; Dropbox then shows the file, checked by reading it back. |
| Close | Launch week and next | What launch week showed ([TRACTION.md](TRACTION.md)): the first outside users came on Dec 9 and every problem they hit was before the first result, so onboarding comes before new features. |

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
