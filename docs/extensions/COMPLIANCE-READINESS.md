# Compliance readiness (extension: Security and access control)

A one-page list of controls in the style of a SOC 2 readiness review, for the production deployment of the Project Review
Agent (`https://syncflow.duckdns.org`, release `hw3-m2-1.1.0`). Reviewed Dec 8, 2026, from the repository and the
production checks recorded in it. Owner: Annie.

**Scope and limits.** This is a self-assessment against SOC 2's common criteria themes (access, change management,
logging, vendors, availability), not an audit and not a certification. Each control is marked **Met** (evidence linked),
**Partly met** (what is missing is named) or **Not met**. Nothing here was changed on production to write it.

## 1. Who can access production data

| Control | Status | Evidence |
| --- | --- | --- |
| Users can see only their own records: every query filters on the signed-in user, and another user's id answers `404` | **Met** | [DESIGN.md, A9, rules 1 to 3](../../DESIGN.md#a9-sign-in-and-threat-model); `tests/security/test_self_review.py` |
| Each workflow uses the signed-in user's own Dropbox, Calendar and Trello connection, never a shared account | **Met** | [LAUNCH-READINESS.md, "Closed since the draft"](../LAUNCH-READINESS.md#5-launch-decision-rubric-107); `test_projects_use_only_the_requesting_users_dropbox` |
| Provider tokens, CSRF tokens and OAuth verifiers are encrypted at rest with a key kept apart from the database; sessions and OAuth state are stored only as hashes | **Met** | [authentication.md](../../authentication.md#what-changed-in-the-database); `app/auth/crypto.py` |
| Least privilege in the database: the API and the agent use separate roles; the agent role can only select, insert and update `agent_runs` | **Met** | `migrations/versions/0004_agent_role_grants.py`; [HW3-M2-DATABASE.md, section 6](../HW3-M2-DATABASE.md#6-environment-contract-names-only-values-are-secrets) |
| Internal ports (API 8000, agent 8001, PostgreSQL) are not reachable from outside; only the HTTPS gateway is public | **Met** | [HW3-M2-OPERATIONAL-READINESS.md, 5.1](../HW3-M2-OPERATIONAL-READINESS.md#51-verified-or-measured) ("Private ports") |
| Operator access to the VM is limited to named people with keys | **Partly met** | SSH is key-only, passwords off. Gaps: SSH is open to `0.0.0.0/0`; root login is allowed with one key; the deploy user has passwordless `sudo docker`, which is equivalent to root ([HW3-M2-INFRASTRUCTURE-AUDIT.md, section 4](../HW3-M2-INFRASTRUCTURE-AUDIT.md#ssh-exposure-security-hardening-follow-up)). A second team member's account (`annie`) was checked on Dec 7 and has no Docker or `sudo` access, so it cannot read the database |
| A periodic review of who holds production access | **Not met** | No access review is recorded. Owners of the tenancy, IAM and provider test accounts are unassigned ([audit, section 10](../HW3-M2-INFRASTRUCTURE-AUDIT.md#10-ownership)) |

## 2. How changes are reviewed and deployed

| Control | Status | Evidence |
| --- | --- | --- |
| Every change to the release branch needs one approving review and passing CI | **Met** | Rulesets "Milestone2" and "Test and Validate" on `hw3-milestone2`, since Dec 1 ([PR #74 trace](../evidence/process/pr-74-trace.md#what-we-changed-or-should)) |
| CI runs tests, lint, type checks, the Docker build and migrations on PostgreSQL | **Met** | [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) |
| Only an image built from the exact tip of the release branch, approved in a protected environment, can be published and deployed by digest | **Met** | `publish-image.yml` (`ghcr-publishing` environment), `deploy-image-oci.yml`; [release engineering](../HW3-M2-RELEASE-ENGINEERING.md#manifest-trust-and-validation-model); the Dec 2 publication was approved by a teammate ([release record](../evidence/release/hw3-m2-release-2026-12-02.md#1-release-identity)) |
| A failed release can be rolled back, and someone other than its author has done it | **Met** | [Independent recovery on the lab](../evidence/recovery/independent-shini-2026-12-02.md) |
| Static security analysis of the code in CI, failing on any finding | **Met** | Semgrep job in `ci.yml` ([SECURITY-SCANNING.md](SECURITY-SCANNING.md)) |
| Secret scanning in CI | **Not met** | Repository evidence was scanned by hand for secrets before commit; no scanner runs in CI |
| Infrastructure changes are reviewed as code | **Partly met** | The production network and VM are in Terraform with a guarded plan ([HW3-M2-TERRAFORM.md](../HW3-M2-TERRAFORM.md)); the long-lived GitHub deploy key and host secrets are managed by hand |

## 3. What is logged, and for how long

| Control | Status | Evidence |
| --- | --- | --- |
| Security-relevant actions are recorded: who did what to which record, with the outcome and request id; no content, titles, paths or tokens | **Met** | `AuditEvent` in `app/db/models.py`; agent traces keep tool name, argument hash, outcome and latency only ([AGENT.md](../AGENT.md)) |
| Logs carry no secrets, file paths, file contents or query strings | **Met** | [DESIGN.md, A9, rule 10](../../DESIGN.md#a9-sign-in-and-threat-model); `test_failure_log_has_no_secrets_or_messages`, `test_trace_has_no_arguments_or_results` |
| Failures are detected and reach a person | **Met** | Alert checker running on production since Dec 3; the drill fired, reached the team channel and cleared ([observability runbook](../runbooks/observability.md)) |
| A defined retention period for each kind of record | **Partly met** | Container logs: 3 files of 10 MB each, then overwritten (`compose.production.yaml`). Database backups: the newest 7 ([HW3-M2-DATABASE.md, section 4](../HW3-M2-DATABASE.md#4-backups-phase-3d)). **No limit:** audit events, agent runs and the alert record are kept until the database or VM is deleted; no deletion schedule exists |
| Scheduled, off-host, encrypted backups with a tested restore | **Partly met** | Backups are encrypted to a key the server cannot decrypt ([HW3-M2-DATABASE.md](../HW3-M2-DATABASE.md#4-backups-phase-3d)). A teammate who did not write the runbook restored one on the lab in 5 s; the switch-over to the restored data did not complete and was fixed, but not yet re-run ([Laya's exercise](../evidence/recovery/independent-db-restore-laya-2026-12-02.md)). No schedule on production is recorded, and copies stay on the same host |

## 4. Which vendors receive user data

| Vendor | What it receives | Why | Evidence and policy |
| --- | --- | --- | --- |
| OpenAI (model `gpt-6-luna`) | The user's request, and the note text, issue titles and meeting details the agent's tools return; never credentials | To plan and phrase the answer | API data is not used for training by default; abuse-monitoring logs are kept up to 30 days ([OpenAI, "Your data"](https://developers.openai.com/api/docs/guides/your-data)). Results are cut to 6,000 characters per tool call ([LAUNCH-READINESS.md, section 2](../LAUNCH-READINESS.md#2-capacity-estimate-across-the-request-path-rubric-102)) |
| Dropbox | Reads the user's notes; writes the approved review document | Storage provider, with the user's own OAuth grant | The user's own account; revoked by disconnecting ([authentication.md](../../authentication.md)) |
| Atlassian Trello (Team 4's implementation) | Reads cards from the list the user chooses | Issue provider | The user's own grant, which expires after one day |
| Google Calendar (Team 5's implementation) | Reads and, after approval, creates review meetings | Calendar provider | The user's own grant |
| Slack | Sign-in identity (workspace and user id); slash commands for the Slack bot | Sign-in and second interface | Sign-in limited to one workspace (`SLACK_ALLOWED_WORKSPACE_IDS`) |
| Oracle Cloud (OCI) | Hosts the VM, database and backups: everything above at rest | Hosting | Always Free tenancy ([COST.md](../COST.md)) |

**Gap:** no data processing agreement is signed with any vendor; all accounts are free or test accounts. A data-flow
notice for users is not published.

## 5. Controls we do not yet meet

1. **SSH open to the internet, root login with a key, and `sudo docker` for the deploy user.** Owner: Yashwanth.
2. **No periodic access review**, and no owner for the tenancy, IAM and provider test accounts.
3. **No secret scanning in CI.** Static security analysis runs ([SECURITY-SCANNING.md](SECURITY-SCANNING.md)); a scanner for committed secrets does not.
4. **No retention limit** for audit events, agent runs and the alert record, and no user-facing deletion of them.
5. **No scheduled, off-host backup** on production.
6. **No vendor agreements** and no published notice of which vendors receive user data.
7. **Container hardening** not configured: read-only root filesystem, dropped capabilities, `no-new-privileges`
   ([operational readiness, 5.1](../HW3-M2-OPERATIONAL-READINESS.md#51-verified-or-measured)).

**What this establishes:** the product's own code enforces user isolation, encrypted credentials, reviewed changes and
logs without content, with tests or recorded checks for each. **What it does not:** that the host and its operators meet
the same bar; items 1, 2 and 5 are the largest risks, and none of them is closed by this document.
