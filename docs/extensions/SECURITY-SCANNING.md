# Security scanning in CI (extension: Security and access control)

Static security checks run on every pull request and push to `hw3-milestone2`, in the CI job **Security scan
(Semgrep)** ([`.github/workflows/ci.yml`](../../.github/workflows/ci.yml), job `security-scan`). Added Dec 8, 2026.
Owner: Annie.

**Scope and limits.** Semgrep 1.185.0 with the `security` rules for Python and for GitHub Actions from
[semgrep/semgrep-rules](https://github.com/semgrep/semgrep-rules), pinned to commit `a5ad171` (Nov 10, 2026), so a new
upstream rule cannot fail an unrelated pull request. It reads the code; it does not run it, and it finds only patterns
its rules describe. Semgrep is a tool supplied by Semgrep, Inc.; what the team built is the job, the choice of rules and
scopes, the fixes and the test below.

## 1. What runs

| Step | Code | Rules | Fails the job on |
| --- | --- | --- | --- |
| Scan the product code and workflows | `app`, `services`, `clients`, `migrations`, `main.py`, `.github` | every Python and GitHub Actions security rule | any finding |
| Scan the operator scripts | `scripts`, `infra` | the same Python rules, except the four in section 3 | any other finding |

`tests/test_security_scan_workflow.py` fails if the job stops pinning Semgrep or its rules, stops failing on a finding,
drops one of those folders, or adds an exclusion to the product scan, and if any workflow uses an action that is not
pinned to a full commit. Against the previous `ci.yml` all three tests fail.

## 2. Findings and what we did

First scan, Dec 8, on `hw3-milestone2` at `d21c39a`, every folder, the pinned rules: **29 findings, in 7 places in the
product and 22 in the operator scripts.** After the changes below, both CI steps pass with no finding.

| Finding | Where | Decision |
| --- | --- | --- |
| `github-actions-mutable-action-tag` (6) | `ci.yml`: `actions/checkout@v7`, `actions/setup-python@v7`, `actions/upload-artifact@v4` | **Fixed.** Pinned to full commits, the same ones the release workflows already use. A moved tag can no longer change what CI runs |
| `python-logger-credential-disclosure` (1) | `services/agent/loop.py`, the `agent_run` log line | **Accepted, false positive.** The line logs a token *count* (`tokens=%s` is input plus output tokens), never a token. Marked `nosemgrep` with the reason on the line above |

## 3. Findings accepted in the operator scripts (22)

These scripts are run by an operator on their own machine or the VM, with arguments and addresses the operator gives;
none is reachable from a user's request. Every call passes an argument list (there is no `shell=True` in `scripts` or
`infra`), so a value cannot be read as a shell command.

| Rule (count) | Where | Why it is accepted |
| --- | --- | --- |
| `dangerous-subprocess-use-audit` (13) | `deploy_release.py`, `recovery/snapshot.py`, `rehearsal_manifest.py`, `demos/approval_safety.py`, `infra/terraform/scripts` | Runs programs chosen in the script (`terraform`, `oci`, `ssh`, `ssh-keygen`, `curl`, `docker`, and Python for the project's own checker and demo server) with argument lists, no shell |
| `dynamic-urllib-use-detected` (7) | `deploy_release.py`, `rehearsal_manifest.py`, `demo_rollback.py`, `demo_digest_deployment.py`, `demos/approval_safety.py` | The URL is the deployment's own health check, a local registry on `127.0.0.1`, or a registry host given by the operator; never user input |
| `insecure-urlopen` (1) | `demos/approval_safety.py` | Plain HTTP to a server the demo itself starts on `127.0.0.1` |
| `httpsconnection-detected` (1) | `infra/terraform/scripts/disposable/pinned_tls.py` | Uses a verified TLS context pinned to the lab's certificate, which is the reason the module exists |

The audit rules are skipped only for `scripts` and `infra`; a subprocess or dynamic URL added to the product code still
fails the product scan.

## 4. What this does and does not establish

- **Does:** every change to the release branch is checked against a fixed set of security rules, and the workflows can
  no longer pull a moved action tag.
- **Does not:** check dependencies for known vulnerabilities, find secrets (see the compliance page's unmet controls),
  or prove the code is secure: a rule set finds only what it describes. Semgrep reports two partial-parsing warnings in
  `deploy-image-oci.yml` (a long embedded shell script), so that file is only partly checked by the GitHub Actions
  rules.
