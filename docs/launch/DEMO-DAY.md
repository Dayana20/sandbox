# Demo Day plan (Dec 9): three minutes

Rubric 15: who and which task in the first 30 seconds; the insight; a live run on the deployed agent with the result
verified; one launch-week observation and the decision it led to; then questions, where every member explains what they
built and how they checked it.

## Before going on stage

- Signed in on the deployed product with all three providers connected; a project `ATLAS` with one note in Dropbox and
  one `[ATLAS]` card in Trello.
- Dropbox open in a browser tab at `projects/ATLAS/reviews/`, empty for today's date (the starting state).
- The CLI open, connected to `https://syncflow.duckdns.org`.
- A screen recording of the same run, to show only if a provider is down (and say so).

## Script

| Time | Who | What is said or shown |
| --- | --- | --- |
| 0:00 to 0:30 | Laya | **Who and what.** A student or small-team lead preparing a weekly project review copies notes, issues and meetings from three tools by hand, and nothing checks the inputs before the meeting. The Project Review Agent prepares that review from their own Dropbox, Trello and Calendar. |
| 0:30 to 0:50 | Dayana | **The insight.** Leads want a document they can check, not one written for them: so the agent proposes and the user approves the exact document before anything is saved. That changes the job from "assemble" to "review". |
| 0:50 to 2:00 | Annie | **Live run.** Show the empty reviews folder (starting state) and say what success looks like. In the CLI: *"Prepare my Friday review for ATLAS."* The agent asks which Trello list; answer. Show the proposed document; approve. Refresh Dropbox: the file is there and the CLI says it was checked by reading it back. |
| 2:00 to 2:35 | Shini | **Launch week.** From the [traction report](TRACTION.md): no external user signed in during launch week, although the launch post with the workspace invite went to #general on Dec 3: joining our workspace, signing in, connecting three accounts and installing the CLI is a long path before the first result. On production, the team's runs gave 3 of 3 proposals approved and verified, and 8 of 9 runs asked instead of guessing. What changed: onboarding comes before any new feature. **Unit economics:** a task costs about $0.0008 in model calls, about $0.01 per user a month; the cost driver is the one shared VM, free today and about $29 a month on a paid shape ([unit economics](../extensions/UNIT-ECONOMICS.md)). |
| 2:35 to 3:00 | Yashwanth | **Next step, from that evidence.** The decision it led to (shipped or planned) and why it comes before any new feature. |

## Questions: who answers what, and the evidence to point to

| Topic | Who | Evidence |
| --- | --- | --- |
| Agent loop, tools, limits, recovery, evaluations, observability | Annie | `docs/AGENT.md`, `docs/evals/README.md`, `docs/SLO-RESULTS.md` |
| Sign-in, provider connections, isolation | Dayana | `docs/HW3-M2-GATEWAY-AUTH.md`, `DESIGN.md` A9 |
| Workflow engine, approvals, database, recovery | Shini | `DESIGN.md`, `docs/evidence/m2-approval-safety.md` |
| CLI, Slack bot, cold run | Laya | `clients/cli/README.md`, `docs/HW3-M2-SLACK-BOT-DEPLOYMENT.md` |
| Deployment, release, capacity, rollback | Yashwanth | `docs/evidence/release/`, `docs/HW3-M2-CAPACITY.md` |

When the honest answer is that we have not measured something, say "we don't know yet" and what would measure it.

## Rehearsal

Present once to someone outside the team, then ask them to state the user, the problem and the evidence. Anything they
cannot state is missing from the three minutes.
