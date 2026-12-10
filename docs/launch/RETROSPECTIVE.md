# Retrospective: Project Review Agent (HW3)

Blameless: every cause below is in the plan, the process or the system, not in a person. Evidence is linked; numbers
from launch week are in [TRACTION.md](TRACTION.md) and [its tables](../evidence/launch/traction-tables.md).

## 1. An assumption that held

**Brief assumption 3: a write whose response is lost can be recovered without a duplicate.** Before launch, a replayed
approval returned the recorded result and the Dropbox revision did not change, and a proposal survived a server restart
([m2-approval-safety.md](../evidence/m2-approval-safety.md)). On production, through Dec 8, all 3 proposals were
approved before any write, all 3 were saved and verified by reading the file back, and 0 ended "write not confirmed"
([internal-sensitivity](../evidence/launch/internal-sensitivity/sensitivity-through-dec8-team-included.txt)). These are
team runs, not users (no external user signed in; [TRACTION.md](TRACTION.md)), so the evidence is that the design held on
the deployed system, not yet under outside use.

## 2. An assumption that was wrong, and when we could have seen it

**Planning assumption: the agent would work in production once each part passed its own tests.** It did not. In the
final integration audit on Dec 2, three blockers appeared at once: the agent's internal call failed the API's production
HTTPS origin check (every agent run returned `502`), the agent listed projects from the shared Dropbox account instead
of the user's own, and production workflows required a Trello list id the agent never sent
([HW3-M2-GATEWAY-AUTH.md, section 4](../HW3-M2-GATEWAY-AUTH.md#4-the-agent); PR #111).

**Evidence:** the two strict `xfail` integration tests that reproduced the first blocker, and the end-to-end
production-mode test added with the fix (`tests/test_agent_production_workflow.py`).

**Earliest point we could have noticed:** when production sign-in and per-user providers were merged (Nov 30, #69 and
the user-scoped workflow commit). Each part had unit tests in its own mode (development sign-in, the shared account); no
test ran the agent against the API in production mode until Dec 2. One end-to-end production-mode test written then
would have shown all three blockers two days earlier.

## 3. Something users did that we did not expect

**No external user signed in during launch week** ([TRACTION.md, section 3](TRACTION.md#3-funnel)). We expected
classmates to try the product once the [launch post](https://nyu-cwf8604.slack.com/archives/C0C13TUUZJ5/p1796351407856339) with the workspace invite reached #general (Dec 3, 9:30 PM
ET). None completed sign-in in the three days left. Of 18 Slack sign-in starts, 14 did not complete, almost all during the
team's own deployment and connection hours. Joining a second Slack workspace, signing in, connecting three accounts and
installing a terminal client is a long path before the first result.

The closest evidence of real use is the team's launch smoke test on production
([smoke-test-2026-12-07.md](../evidence/launch/smoke-test-2026-12-07.md)). Two things there were not in our scenarios:

- **The user followed our own page into the wrong folder.** The getting-started page said Dropbox creates a folder under
  Apps; production has full Dropbox access, so the note was placed where the product cannot see it, and both answers
  correctly reported "no notes". A correct agent gave a result that looked wrong.
- **A shell command was typed as a request.** `clear` was sent to the agent, which asked what help was wanted. The CLI
  treats every line as a request.

When outside users did arrive, on Dec 9 ([TRACTION.md, section 9](TRACTION.md#9-after-the-window-the-first-outside-users-dec-9)),
one more thing surprised us: **when the agent failed, the reviewer finished the job through the numbered menu** and
approved a review without the model. We built the menu as a fallback for us, not as a path we expected users to choose.
It is why the expired model key (#163) cost a scenario but not a user.

## 4. One change to how we would plan the work

**Freeze the release branch before publishing, and keep evidence and documentation changes off it.** On Dec 2 the
publication workflow requires the image to come from the exact current tip of `hw3-milestone2`. During the release
window that evening, pull requests kept merging (#137 to #144: documentation, evidence and fixes alike); each merge moved
the tip and made a prepared publication stale, and two publication runs failed for unrelated reasons (a stale partner
pin, then the runner's image store). The release was published and deployed after the deadline, under an extension
([release record](../evidence/release/hw3-m2-release-2026-12-02.md)). Next time: a release branch cut a day before the
deadline, a rehearsal of the full publish-and-deploy path on the lab with that branch, and documentation merged to the
integration branch only after the release is out.

**Postmortem.** This release delay has a blameless postmortem: impact, timeline, contributing
causes and follow-ups with owners ([2026-12-02-release-blocked-at-deadline.md](../postmortems/2026-12-02-release-blocked-at-deadline.md),
by Shini). The planned agent outage drill of Nov 30 has its own
([2026-11-30-agent-outage-drill.md](../postmortems/2026-11-30-agent-outage-drill.md)).

## 5. The informed captain reflects on one major decision

**Decision (captain: Annie): project ambiguity is checked in code before any workflow runs, not left to the prompt.**
On Dec 1 a prompt change made the agent faster but dropped the ambiguity case from 5/5 to 0/5: it ran a review of a project
that did not exist ([evals](../evals/README.md)). Moving the check into code restored 35/35 and later carried over to the
Trello list choice (10/10).

- **What worked:** the guard does not depend on the model's wording, so it held after two later prompt changes.
- **What did not:** every project request now lists the user's projects first, an extra storage call per request, and the
  check knows only folder names, so it cannot tell two similarly named projects apart by content.
- **What I would decide differently, given launch week:** the guard worked: on production, 8 of 9 runs asked
  instead of guessing, and code refused to guess in 7 (team runs). But no outside user reached it, and the smoke test's
  problems were all in setup (the Dropbox folder, the raw Trello list id, a list question shown as `[failed]`). I would
  keep the guard and put the next day of effort into onboarding (fewer steps before the first result), before any further guard.
