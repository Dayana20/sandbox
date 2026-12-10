# Optional extensions

The extensions the team claims from the HW3 Extra Credit list. Each links its implementation, its demonstration and
its checks, as the rubric asks. Every one keeps the Milestone 2 guarantees: user isolation and confirmation before any
write.

| Extension (points) | Owner | Implementation | Demonstration | Checks |
| --- | --- | --- | --- | --- |
| A second interface: the Slack bot (+5) | Laya | `clients/slack` ([README](../../clients/slack/README.md)), deployed in `hw3-m2-1.1.0` ([deployment](../HW3-M2-SLACK-BOT-DEPLOYMENT.md)) | The same readiness workflow from Slack and from the CLI on production, same result ([evidence](../evidence/launch/second-interface-2026-12-08.md)) | `clients/slack/tests/test_bot.py` (Slack to bot to the real API and agent, with requests signed like Slack's), run in CI |
| Blameless postmortem (+5) | Shini | [PR #152](https://github.com/Dayana20/sandbox/pull/152): the Milestone 2 release blocked at the deadline, Dec 2 to 3 | Linked in [the retrospective, section 4](../launch/RETROSPECTIVE.md#4-one-change-to-how-we-would-plan-the-work) | The timeline's runs and merges match the repository's history (21 pull requests merged during the freeze) |
| Compliance readiness (+5) | Annie | [COMPLIANCE-READINESS.md](COMPLIANCE-READINESS.md) | Each control linked to its evidence; unmet controls in section 5 | The tests and recorded checks each control links to |
| Unit economics (+5) | Annie | [UNIT-ECONOMICS.md](UNIT-ECONOMICS.md) | Cost per task and per user a month, and the cost driver, in [UNIT-ECONOMICS.md](UNIT-ECONOMICS.md) | Token counts from the production query ([internal-sensitivity](../evidence/launch/internal-sensitivity/)); prices from the cost inventory |
| Security scanning in CI (+5) | Annie | Job `security-scan` in [`ci.yml`](../../.github/workflows/ci.yml); [SECURITY-SCANNING.md](SECURITY-SCANNING.md) | 29 first findings: 6 fixed, 23 accepted with a reason; both scans pass | `tests/test_security_scan_workflow.py`; the job itself fails on any new finding |
| Signed requests between clients and the API (+5) | Annie (code: Laya) | `app/auth/slack_bot.py`, `clients/slack`; [SIGNED-REQUESTS.md](SIGNED-REQUESTS.md) | Valid, missing, stale, replayed (also after a restart) and altered requests, each with its result ([test run](../evidence/security/signed-requests-tests-2026-12-08.md)) | `tests/auth/test_slack_bot_token.py`, `tests/test_slack_bot_peer_restriction.py`, `clients/slack/tests/test_bot.py`, in CI |
| Fuzzing (+5) | Shini | `tests/fuzz/test_fuzz_untrusted_inputs.py` (Hypothesis; why not Atheris is in the report) | [Fuzzing report](../evidence/fuzzing/README.md): targets, run budget, coverage, the inputs that returned a 500 and their fixes | The fuzz tests and the minimal failing inputs kept as regression tests, in CI |
| Status page (+5) | Shini, Annie | [STATUS.md](../STATUS.md) | Each objective with its target, the production value and whether it was met; launch-week incidents | Values from [the Dec 8 production reading](../evidence/observability/status-2026-12-08.md) and [TRACTION.md](../launch/TRACTION.md) |
