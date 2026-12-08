# Launch feedback received, and what we decided (rubric 13)

Every issue a reviewing team or user filed gets one row: a visible disposition (**fixed**, **planned** or **declined**),
the teammate who decided (the "informed captain"), and a reason tied to the intended user, a key scenario or an
observation. The same disposition is posted as a comment on the issue before it is closed.

**Status, Dec 7:** no launch-feedback issue has been filed in our repository yet (checked: every issue so far is the
team's own). Next: create the `launch-feedback` label so reviewers' issues can be found with
[one filter](https://github.com/Dayana20/sandbox/issues?q=label%3Alaunch-feedback), label any issue a reviewer opens
without it, and ask the reviewing teams whether they reported anywhere else.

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

## Decision record: the most consequential call

For the decision that changed core behaviour the most (or the most consequential decline): the request, what the
discovery notes and the most engaged users' records say, the strongest objection and who raised it, the decision, the
trade-off, and why it stands.
