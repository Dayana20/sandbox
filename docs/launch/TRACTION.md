# Launch-week traction report (HW3 Milestone 3)

**Dates covered:** Dec 2 to Dec 6, 2026 (UTC). **Product:** Project Review Agent, release `hw3-m2-1.0.0` at
`https://syncflow.duckdns.org`. **Owner of this report:** Annie.

Every number below comes from the production database through [`traction.sql`](../../scripts/observability/traction.sql)
(read-only, pseudonyms only), formatted by [`traction_report.py`](../../scripts/observability/traction_report.py) into
[traction-tables.md](../evidence/launch/traction-tables.md), and from the launch-feedback issues linked in section 5.
The team's own accounts are excluded, so the counts are classmates and course staff only.

## 1. How we count

| Term | Meaning | Source |
| --- | --- | --- |
| Person | One signed-in account (one Slack identity), shown as P1, P2, ... | `users`, `auth_sessions` |
| Session | A person's actions with no gap longer than 30 minutes | sign-ins, connections, agent runs, workflows, decisions |
| Task | One agent run (one plain-English request) or one workflow started from the CLI menu | `agent_runs`, `workflows` |
| S1 started | An agent run that called `prepare_project_review` | the run's trace |
| S1 finished | Its proposal was **approved and the document verified** in the user's Dropbox | `proposals.status = verified_completed` |
| S2 finished | A readiness run that ended `completed` | `agent_runs.status` |
| S3 | A run where the agent asked the user (`ask_user`) or code refused to guess (`ambiguous_project`, `trello_list_required`, `trello_list_not_chosen`) | the run's trace |
| Came back | A second session, on any day, without a prompt from us | sessions; see the limits in section 6 |

The success metrics are those of the [product brief, section 6](../PRODUCT-BRIEF.md#6-success-metrics-and-guardrails):
the share of S1 requests that end in an approved proposal, the share of S2 questions answered without a failed run,
the share of ambiguous requests where the agent asked, and no write without approval or cross-user access.

## 2. Results against the brief's metrics

| Brief metric | Launch week (unit) | Pre-launch evaluation | Source |
| --- | --- | --- | --- |
| S1: prepare requests that end in an approved proposal | approved / S1 runs started (tasks) | 5/5 S1 attempts produced a proposal (Dec 2 re-run) | tables: "S1 prepare", "S1 proposals" |
| S2: readiness questions answered without a failed run | answered / S2 runs started (tasks) | 5/5 (Dec 2 re-run) | tables: "S2 readiness" |
| S3: ambiguous requests where the agent asked | asked or refused / runs with an ambiguity (tasks) | AMBIG 5/5, CLARIFY 5/5, Trello list 10/10 | tables: "S3" |
| Guardrail: writes without approval | proposals saved without an approval record (proposals) | 0 of 35 attempts | tables: "S1 proposals" |
| Guardrail: cross-user access | requests refused for another user's record (requests) | 0 cross-user reads in the two-user checks | audit events, isolation tests |

## 3. Funnel per scenario

From the tables "People funnel" and "Where people stopped": how many people signed in, connected each provider, asked
the agent, received a proposal and approved it, and the last step each person reached. Each person who stopped is listed
with that step, so a drop at "connected a provider, ran nothing" points at setup, and a drop at "got a proposal, did not
approve" points at the approval step (brief assumption 1).

## 4. Coming back

From the table "Coming back": people with two or more sessions, and people active on two or more days, out of all
active people.

## 5. What users said, kept apart from what they did

Quotes come only from launch-feedback issues and observed-session notes, each linked. They are reported here and
compared with section 3, never counted as usage.

## 6. What this sample can and cannot show

- **Who ran the tasks differs.** The pre-launch evaluation ran fixed requests on a prepared account with a real model and
  real Dropbox; launch-week users brought their own accounts, phrasing and projects, often on the first try. A lower
  launch-week rate can come from setup (connections, Trello lists, the Slack workspace) rather than from the agent.
- **Small numbers.** With a handful of people, one person changes a rate by 20 points or more; we report counts with
  their denominators and avoid percentages where the denominator is under 10.
- **"Without being asked" is not in the database.** A second session is counted from the records; whether a teammate
  of the user's reviewing team prompted it is checked against the feedback issues and noted per person.
- **Assigned reviewers are not organic users.** Reviewing teams were asked to try the product; their first session
  shows whether onboarding works, their second session is the stronger signal of value.
