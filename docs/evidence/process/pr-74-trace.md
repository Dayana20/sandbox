# Tracing one PR through our process: #74, the CLI client

**Traced by:** Shini, who did not write #74 (Laya did). Dec 2, 2026. Tracker issue #85 (rubric 11.4).
**Compared against:** [docs/WORKFLOW.md](../../WORKFLOW.md), "From branch to merge".
**Sources:** the GitHub PR, its commits and checks, the issues, the repository rulesets, and the publication runs. Times are Eastern.

## The PR

[#74 "HW3 M2: CLI client (Level 2)"](https://github.com/Dayana20/sandbox/pull/74) by Laya: the `documentagent` terminal client
(`clients/cli/`), 21 files, about 2,700 lines, 72 tests, 4 commits. Opened Dec 1 at 2:38 PM, merged by Annie at 5:41 PM.

## Step by step

| Step | What the process says | What happened | Result |
| --- | --- | --- | --- |
| 1. Issue | Link the issue the PR answers | No issue linked; the PR did not use the template's "Related Issues" section. Issue #93 for the CLI was created on Dec 1 at 9:14 PM, after the merge, and closed 33 seconds later | Missed |
| 2. Branch | `<name>/<topic>` off the current base | `laya/hw3-cli-m2` off `hw3-milestone2` | Followed |
| 3. Build | Code, tests and docs in one PR | Client, 72 tests run against the real API and agent in-process (only providers are fakes), README with usage; Laya also added a CI job for `clients/cli` in the same PR | Followed |
| 4. Open PR | Base branch, template filled in, AI use stated | Base `hw3-milestone2` (correct for HW3; WORKFLOW.md still says `milestone-3`). Clear summary, but the template was not used and AI use was not stated | Partly |
| 5. Review | An assigned non-author pulls, runs the checks and approves | **No review on GitHub**, no comments. Nothing required one yet: the rule needing one approval on `hw3-milestone2` was added at 10:23 PM, five hours after the merge | Missed |
| 6. CI | Green before merge | "Test and Validate" passed on the last commit (4:57 PM) | Followed |
| 7. Merge | By someone other than the author | Merged by Annie | Followed |
| 8. Verification by a non-author | (Level 2) | Shini's cold run of the CLI (#84) found problems; Laya fixed them in #112 with the evidence in the CLI README | Followed, after merge |
| 9. Release and deploy | Published by digest, deployed, GitHub Release | Not yet. The first publication run (`46987872787`) **failed at mypy because the CLI was not installed in the publication workflow**: #74 added it to CI only. Fixed by #129. Later runs failed on an unrelated image-identity check. Production still runs Milestone 1 | Not reached |

## What worked

- The CLI came with its tests and its own CI job, so later PRs could not break it unnoticed.
- The author did not merge her own PR.
- A non-author used the CLI cold and the problems found were fixed and recorded (#84, #112).

## What did not

1. **Merged with no review.** The branch had no rule requiring one yet.
2. **No issue linked**; the issue was opened afterwards to fit the tracker. The tracker then said nothing about the work while it was in progress.
3. **AI use not stated**, which WORKFLOW.md and AGENTS.md ask for.
4. **The release path was not checked.** A new package installed in CI but not in `publish-image.yml` blocked the first release attempt a day later, at the deadline.
5. **WORKFLOW.md is out of date**: it still names `milestone-3` and `mypy app`, while HW3 uses `hw3-milestone2` and CI runs `mypy .`.

## What we changed, or should

| Gap | Change | Status |
| --- | --- | --- |
| No required review | Ruleset "Milestone2": one approving review on `hw3-milestone2`; ruleset "Test and Validate": CI must pass | **Done** Dec 1, 10:23 PM. The later CLI and Slack PRs checked were each approved by a non-author (#104, #112 by Yashwanth; #105, #138 by Shini) |
| Release path untested by PRs | `publish-image.yml` installs the CLI before tests and mypy (#129); the publication test checks the step by name | **Done** |
| No issue, no AI line | Add "AI used: yes/no" to the PR template, and ask reviewers to check that an issue is linked | To do |
| WORKFLOW.md out of date | Name the `hw3-*` branches and `mypy .` | To do |
| A new package or service | When a PR adds one, the reviewer also checks the publication workflow and the Compose files | To do (add to WORKFLOW.md, step 5) |
