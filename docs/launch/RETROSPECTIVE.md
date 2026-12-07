# Retrospective: Project Review Agent (HW3)

Blameless: every cause below is in the plan, the process or the system, not in a person. Evidence is linked; numbers
from launch week are in [TRACTION.md](TRACTION.md) and [its tables](../evidence/launch/traction-tables.md).

## 1. An assumption that held

**Brief assumption 3: a write whose response is lost can be recovered without a duplicate.** Before launch, a replayed
approval returned the recorded result and the Dropbox revision did not change, and a proposal survived a server restart
([m2-approval-safety.md](../evidence/m2-approval-safety.md)). During launch week every approved proposal is checked in the
traction tables ("S1 proposals and decisions"): saved and verified versus write not confirmed. A count of zero writes
without an approval record is the evidence that the reconcile-before-retry design held under real use.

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

From the launch-week records: the step where people stopped most often, and anything they did that the scenarios did not
plan for (for example asking before connecting a provider, or using the CLI menu instead of the agent). Linked to the
issue or session note that records it.

## 4. One change to how we would plan the work

**Freeze the release branch before publishing, and keep evidence and documentation changes off it.** On Dec 2 the
publication workflow requires the image to come from the exact current tip of `hw3-milestone2`. During the release
window that evening, pull requests kept merging (#137 to #144: documentation, evidence and fixes alike); each merge moved
the tip and made a prepared publication stale, and two publication runs failed for unrelated reasons (a stale partner
pin, then the runner's image store). The release was published and deployed after the deadline, under an extension
([release record](../evidence/release/hw3-m2-release-2026-12-02.md)). Next time: a release branch cut a day before the
deadline, a rehearsal of the full publish-and-deploy path on the lab with that branch, and documentation merged to the
integration branch only after the release is out.

## 5. The informed captain reflects on one major decision

**Decision (captain: Annie): project ambiguity is checked in code before any workflow runs, not left to the prompt.**
On Dec 1 a prompt change made the agent faster but dropped the ambiguity case from 5/5 to 0/5: it ran a review of a project
that did not exist ([evals](../evals/README.md)). Moving the check into code restored 35/35 and later carried over to the
Trello list choice (10/10).

- **What worked:** the guard does not depend on the model's wording, so it held after two later prompt changes.
- **What did not:** every project request now lists the user's projects first, an extra storage call per request, and the
  check knows only folder names, so it cannot tell two similarly named projects apart by content.
- **What I would decide differently, given launch week:** to be written with the S3 counts in the traction tables: if
  users rarely hit the ambiguity guard but often hit setup errors, the next effort belongs in onboarding, not in more
  guards.
