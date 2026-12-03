# Product brief: Project Review Agent

**Team 1, Document Storage (Dropbox).** Dayana Alejandro, Shini Agarwal, Annie Jain, Laya Mangalagiri, Yashwanth Kasanneni.
**Status:** submitted with Milestone 2, Dec 2, 2026; launch decision: ready with restrictions ([LAUNCH-READINESS.md](LAUNCH-READINESS.md)). The evidence in sections 1 and 3 is our own team's experience; nothing in it is invented or estimated.
**Related:** design [DESIGN.md](../DESIGN.md), agent [AGENT.md](AGENT.md), evaluations [evals/README.md](evals/README.md), readiness [LAUNCH-READINESS.md](LAUNCH-READINESS.md), tracker [Milestone 2 project board](https://github.com/users/Dayana20/projects/3) (milestone "HW3 M2: Build and Ship").

**Format.** A one-pager in the style of a product requirements document: goals, user, scenarios, scope and metrics stated explicitly. We chose it because the product's value depends on a few strict requirements interacting (one job, three providers, nothing saved without approval), and a list of explicit requirements is easier to test against than a press release.

## 1. Problem

Every week a student project lead has to answer two questions before the team's review: *what is the state of the project?* and *what is still missing for the review?* The answer is spread over three places. Meeting notes live in Dropbox, the open work is in Trello, and the review meeting is in Google Calendar.

A concrete case, from our own course project. For HW3 our team of five met once at the start, agreed how to split the work, and then each of us worked on our own part. Day to day, the project's state lived in three places: our WhatsApp group (internal discussion), Slack (other teams) and the GitHub project board (tasks and pull requests). Nobody could see in one place what was finished and what was still missing. On Dec 1, Annie asked in the group chat for "someone please keep track of our progress, whats remaining and whats done", and two of us then assembled checklists by hand from pull requests and chat messages. The board was not kept up to date with that work, and because we were rarely online at the same time, reviews and approvals waited for hours. We did not measure the time this took. The current way fails in the same three places each time: the lead copies by hand from three tools, nothing checks that the inputs are complete before the meeting, and the result is a document nobody can trace back to its sources.

What the agent changes is not the interface but the order of work: the lead asks one question and gets back a complete, sourced review pack *as a proposal*. The lead's job becomes checking and approving one document instead of assembling it.

## 2. User

**For:** the person who prepares a recurring project review for a small team, typically a student project lead or teaching assistant who runs a weekly review for a team of 3–6 people. Shared goal: arrive at the review with an accurate summary and nothing missing. Shared behaviour: keeps notes in Dropbox, tracks work as Trello cards, and books the review in Google Calendar.

**Not for:** teams that already run reviews inside a full project-management suite (their tool already does this); anyone wanting a general assistant for files, calendar and issues (the agent does one job); teams that do not use these three tools; and anyone who wants the agent to save or schedule things without checking first (we never write without approval, see Guardrails).

## 3. Evidence

**Team discussion.** The five of us met around Nov 24, 2026, before writing the design proposal, to agree on the problem, our preferences and how to split the work. We did not take notes of individual answers at that meeting, so the evidence below comes from afterwards. Our discussion happened in a private WhatsApp group, which we do not link.

- *What someone told us.* Shini, on Dec 2, in her own words: "Before a team review I start with our notes and docs, then open the task board and the calendar to see what's done and when we're meeting. The slow part is collecting everything from different places and copying it into one summary. Once I presented a task based on old information: the notes said one thing, but the board had already changed, so what I said in the meeting was out of date."
- *What we observed.* The project's state was spread over the WhatsApp group, Slack and the GitHub board. On Dec 1 Annie asked the group for someone to track "whats remaining and whats done", and two members compiled checklists by hand. Reviews and approvals often waited because we were online at different times.
- *What we are assuming.* That other student teams prepare reviews in the same way, from several tools, by hand.

**Outside conversations.** We talked with the two partner teams whose services we use (Team 4, issue tracker; Team 5, calendar) on Slack and in meetings, but about integration issues: their contracts cannot list calendar events or tell which project an issue belongs to, which is why the agent reads only meetings it scheduled and issues whose title names the project. 

**Is this only our team's problem?** We do not know yet. The problem is confirmed for our team and *assumed* for other student teams. Launch week (section 6) is how we will find out.

## 4. Key scenarios

**S1. Prepare a review (all three verticals).** The lead writes "Prepare my Friday review for ATLAS" in the CLI. The agent reads the project's notes from Dropbox, its open issues from Trello (Team 4's implementation) and the review meetings this service scheduled in Google Calendar (Team 5's implementation), and builds a review document. It shows what it found and proposes saving the document to `/projects/ATLAS/reviews/<date>.md`, optionally with the next review meeting. Nothing is saved yet. The lead reads the proposal and approves it in the CLI; the API writes the document, reads it back to verify, and reports the result. Rejecting leaves everything as it was.

**S2. Check readiness (read only).** Earlier in the week the lead asks "What is missing for my ATLAS review?". The agent runs the same three reads and answers what is missing (no notes yet, no meeting booked) and which reads failed, if any. Nothing is written.

**S3. Clarify an unclear request.** The lead writes "Prepare my review for Friday" without naming a project, or names a project ambiguously ("orion" when ORION-API and ORION-WEB exist). The agent asks which project, and only the user's answer decides what runs. The user can also cancel a run while it works.

## 5. Scope

**Must (first version):** S1, S2 and S3 through the CLI; the agent service with its tools; approval of the exact proposal before any write; per-user sign-in with Slack and the user's own provider connections; deployment at https://syncflow.duckdns.org.

**Should:** the Slack interface as a second client; scheduling the review meeting as part of S1; showing progress while the agent works (a run takes about 4–20 s with the real model).

**Won't, and why:**
- **Saving or scheduling without approval.** The core guardrail: a review the lead did not check is worse than no review.
- **Editing or closing Trello cards.** The agent summarises the work; changing it is a different, riskier job, and an injected instruction in a card could otherwise cause damage.
- **Reading meetings booked outside this service.** The shared calendar contract cannot list events, so only meetings this service scheduled are seen. We say so in the answer instead of pretending.
- **Running unattended in the background.** Valuable (the handout's background-agent direction), but it needs a worker and a queue we could not build and test in this milestone; kept as an extension.
- **General chat or other tasks.** Out of scope by design (section 2).

## 6. Success metrics and guardrails

| Scenario | Outcome we measure in launch week | Guardrail the agent must never break |
| --- | --- | --- |
| S1 | Share of prepare requests that end in an **approved** proposal (`docstore_proposal_decisions_total` and agent run outcomes) | No write without the user's approval of that exact proposal |
| S2 | Share of readiness questions answered without a failed run, and time to answer | Changes nothing in any provider |
| S3 | Share of ambiguous requests where the agent asked instead of guessing | Never acts on a project the user did not choose |
| All | Correct-task rate from the evaluations (35/35 in the final round, [evals](evals/README.md#results)) | No user can see or act on another user's data |

## 7. Assumptions and risks (most damaging first)

1. **Users want to approve the document rather than have it saved for them.** If wrong, the approval step is friction and S1's approval rate will be low. *Not tested yet;* launch week measures it (approve vs reject vs abandon).
2. **The model chooses the right tool and project when left to the prompt.** *Tested (Dec 1):* a prompt change made the agent faster and stopped unneeded lookups, but on the ambiguity case it went from 5/5 to 0/5, running a review of a project that did not exist. **Decision:** project ambiguity is now checked in code before any workflow runs (35/35 after the change). The model chooses; the code enforces ([evals/README.md](evals/README.md)).
3. **A write whose response is lost can be recovered without a duplicate.** *Tested (Nov 30) against the real API, PostgreSQL and Dropbox:* a replayed approval returned the recorded result and the Dropbox revision was unchanged; the server was killed and restarted with a proposal still waiting ([m2-approval-safety.md](evidence/m2-approval-safety.md)). **Decision:** keep reconcile-before-retry; no blind retries.
4. **One small VM can serve the launch cohort.** *Tested (Dec 1) on the disposable VM with PostgreSQL and the agent, but with controlled providers and a scripted model:* the declared launch load passed with about 2 times of margin on ordinary requests; the limits are CPU and large uploads, not memory ([HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md)). **Decision:** launch restricted to about 10 people at once and files of 10 MiB or less. Real-provider and real-model load is measured in launch week.
5. **The real model answers fast enough.** *Tested:* p95 about 20 s against a 5 s target. Known limitation; mitigation is progress shown in the client.

## 8. Open questions

| Question | Owner | Date |
| --- | --- | --- |
| Do new users connect all three providers before their first review, or stop at the browser-console step? | Laya (getting-started feedback) | Dec 6 |
| Do users approve, edit or reject proposals, and why? | Annie (metrics), Laya (feedback in the CLI) | Dec 6 |

**Answered since the first draft.** Can workflows use each user's own Dropbox? Yes: every workflow uses the signed-in user's own Dropbox, and Calendar and Trello go through Team 5's and Team 4's implementations with that user's own connection (#87, #114). Does Google accept the DuckDNS redirect? Yes: the callbacks are registered for both the production and lab addresses. How does the Slack bot act for a user safely? The API, not the bot, checks Slack's signature, the request's age and replays, and only then acts for the linked user (#105, an extra-credit client not part of this launch).
