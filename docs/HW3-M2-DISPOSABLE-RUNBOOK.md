# Disposable environment runbook (Phase 2D): provision, verify, destroy

**Status: Phase 2D complete, 2026-12-01.** `dsa-m2-lab` is provisioned,
verified and running ([record](#live-record-2026-12-01)). **Destroy it by
2026-12-08.** No application is deployed on it.

A disposable environment is a second VM with its own network and Terraform state,
for deployment, rollback, database recovery and failure exercises. It holds no
production data, state or application credentials.

## Live record, 2026-12-01

Sanitized evidence:
[`phase2d-disposable-environment.json`](evidence/phase2d-disposable-environment.json).
Addresses, identifiers, state and logs stay in `~/.docstore/disposable/m2-lab/`.

| Step | Result |
| --- | --- |
| First `plan` | Stopped in the capacity checks: the OCI CLI wrote `cp1252` and a processor name holds a trademark sign. Fixed; the tooling asks for UTF-8 |
| Capacity, just before creating | Passed. Others used 1 micro instance, 50 GB and 1 VCN; 1 free micro instance and 150 GB of free storage were available. Recorded cost for the 30 days before: 0 |
| `apply` (operator) | `6 added, 0 changed, 0 destroyed`, from guard-accepted plan `fa0241c3…`, about 06:48 UTC |
| State and OCI checks | Passed: own identity, `RUNNING`, shape, 50 GB, only the expected inbound rules; production `RUNNING` with unchanged rules |
| Host and outside checks | All passed except production `/health`, a [defect in the check](#the-production-health-check-defect) |
| Rerun after the fix, 07:00 UTC | State, host and outside checks passed, including production `/health` (200, `status: ok`). Nothing was provisioned again |

The OCI checks were not repeated in the rerun; they need the key passphrase. Their
06:50 result stands.

**Host as measured, idle:** Ubuntu 24.04 `x86_64`, Docker 29.9.3, Compose 5.7.1,
Certbot 5.10.0, 952 MiB memory with 664 MiB available, 2 GiB swap, 48 GiB root
disk with 43 GiB free. SSH refuses passwords; root login is by key only. Port 111
listens on the host; the security list does not open it. Nothing answers on 80,
443 or 8000.

### The production health check defect

Not transient: it failed on every attempt with `certificate has expired`, while
`curl.exe` accepted the same certificate. Python's verifier on Windows also
trusts the intermediate certificate store. On this machine that store holds an
`ISRG Root X2` certificate that expired on 2025-09-15, and Python chose it over
the valid one the server sends. The same strict verification succeeds with only
that certificate left out. Python 3.10 and 3.14 behave alike.

The check now uses the system `curl`, which verifies certificate and host name
with Windows, as `health-check.ps1` does, and requires `status: ok`. Verification
was not relaxed, and the certificate store was not changed.

## The supported commands

[`infra/terraform/scripts/disposable/disposable.ps1`](../infra/terraform/scripts/disposable/disposable.ps1),
from the repository root in your own PowerShell window. Do not create or destroy
this environment with hand-typed `terraform` commands: the checks below live in
the script.

```powershell
$d = '.\infra\terraform\scripts\disposable\disposable.ps1'

# 1. Capacity checks and a saved plan. Creates nothing.
powershell -NoProfile -ExecutionPolicy Bypass -File $d -Action plan

# 2. Only after approval: create exactly that plan, then verify it.
powershell -NoProfile -ExecutionPolicy Bypass -File $d -Action apply -ApprovedSha256 <hash>

# Repeat the verification at any time.
powershell -NoProfile -ExecutionPolicy Bypass -File $d -Action verify

# Teardown, in two steps.
powershell -NoProfile -ExecutionPolicy Bypass -File $d -Action destroy-plan
powershell -NoProfile -ExecutionPolicy Bypass -File $d -Action destroy -ApprovedSha256 <hash>
```

Each asks for the OCI API key passphrase once. `apply` and `destroy` also ask you
to type `CREATE <name>` or `DESTROY <name>`. Options: `-Name` (default `m2-lab`),
`-Days` (retention, default 7), `-Owner` (default your Git user name),
`-SourceIp` (default: asked from `checkip.amazonaws.com`).

## What is created

| | |
| --- | --- |
| Resources | VCN, internet gateway, route table, security list, subnet, instance with its boot volume and public IP |
| Instance | `VM.Standard.E2.1.Micro`, AMD64, 1 GB, Ubuntu 24.04 (production's image), 50 GB, 2 GB swap |
| Network | `10.50.0.0/16`, subnet `10.50.1.0/24`, separate from production's `10.0.0.0/16` |
| Inbound | 22, 80, 443 from your one address only; ICMP type 3 code 4. Nothing else |
| Software | Docker 29.9.3, Compose 5.7.1, Nginx, Certbot 5.10.0, release directories |
| Not included | Application, `.env`, tokens, certificate, gateway password, database |

**Size.** It is the smallest AMD64 shape and the free one. The images are AMD64,
so the free ARM shape is not usable. Measured elsewhere: API about 92 MiB idle,
PostgreSQL 18 MiB, agent 63 MiB (on a Mac). The container limits add up to more
than 1 GB, so large uploads during a restore could run out of memory.

## Limits, cost and retention

Oracle's [Always Free page](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
(read 2026-12-01): two `E2.1.Micro` instances, in one availability domain only;
200 GB of boot and block storage; 10 TB of outbound traffic a month.

| Resource | Now used | Left |
| --- | --- | --- |
| Free micro instances | 2 of 2 (production and this one) | **None.** A third environment would not be free |
| Free boot and block storage | 100 of 200 GB | 100 GB, but no free micro to use it |
| Volume backups | 1 of 5 (production's) | 4 |
| Memory on this host | 952 MiB | The stack's container limits add up to more |

**Expected cost: none** for compute and storage within those allowances. Not
confirmed: the page states no price for public IPv4 addresses, and the recorded
cost of 0 covers the 30 days **before** the environment existed. **Check Cost
Analysis on 2026-12-02.**

**Retention: until 2026-12-08.** The date is a tag and a promise, not automatic
deletion. Oracle may also reclaim a micro instance that stays idle for 7 days. If
the exercises need longer, decide and record a new date.

## How production is kept out

| Control | Where |
| --- | --- |
| Each environment has its own folder in `~/.docstore/disposable/<name>/`: state, Terraform data, plans, SSH key, logs. Names containing `prod` and folders overlapping production's are refused | `disposable_checks.py` |
| The working directory may hold only the five committed `.tf` files: no `imports.tf`, extra resource or variable file | `disposable_checks.py` |
| Terraform must be initialized on this environment's state file | gate |
| The state may hold only this environment's six addresses, with its compartment, names and tags, and the recorded lineage | gate |
| A plan may only create (or only delete) those six, with the prepared shape, image, key and firewall rules | `check_disposable_plan.py --expect` |
| Any production identifier in a plan or state is a rejection. They come from the applied `imports.tf` and saved inventory; production's state is never opened | gate |
| Only a saved plan with the approved SHA-256, under 24 hours old, is applied, once | script |
| Every OCI CLI call is a get, list or cost query | `disposable_checks.py` |

**The hazard this addresses:** with a state shaped like production's, a plan of
this configuration proposed deleting all six production resources, and
`prevent_destroy` did not stop it.

**Limits of the isolation.** The same OCI account and API key manage production
and this environment, in the same compartment: nothing in IAM prevents a mistake
made outside the script. The disposable SSH key has no passphrase; it opens only
this host, from one address, and never works on production.

## Verification after `apply`

Run by the script and recorded in `checks.json`:

| Step | Checks |
| --- | --- |
| State | Six resources, own identity, a public address that is not production's |
| OCI (read-only) | Instance `RUNNING`, shape, 50 GB volume, only the expected inbound rules; production instance `RUNNING` and its firewall rules unchanged |
| Host, over SSH | cloud-init done, versions, Docker runs a container, services, Nginx configuration, swap, memory, disk, firewall, directories, no `.env`, SSH passwords off |
| Outside | SSH answers; 80, 443 and 8000 do not; production `/health` is 200 with `status: ok` over verified TLS |

The SSH host key is accepted on first use.

`evidence.json` is a summary without identifiers, addresses or keys. It is the
only file meant for the repository.

## Preparing the application deployment later

Not done by provisioning. When there is a release to deploy:

- `~/sandbox` already holds `secrets/` and `.release-state/`, so `git clone` into
  it fails; use `git init` there and fetch.
- Add synthetic `.env` and `db.env` values (`CALENDAR_IMPL=fake`,
  `TRACKER_IMPL=fake`), never production's.
- TLS and the gateway: [Finish the host](../infra/terraform/README.md#finish-the-host-by-hand).
  The agent's port 8001 stays on loopback; there is no gateway route for it yet.
- Docker needs `sudo`, as on production.
- Digest deployment and rollback also need a published image, which does not exist.
- If your address changes, SSH stops working: the plan guard accepts creation and
  teardown only, so destroy and create again, or review a rule change separately.

## Teardown

**Due by 2026-12-08.** Not yet run against OCI; it is tested offline only.

1. Save anything the exercises produced that is still on the host.
2. `-Action destroy-plan`. It must list six `delete` actions and nothing else.
   Note the SHA-256.
3. `-Action destroy -ApprovedSha256 <hash>`, then type `DESTROY m2-lab`.
4. Require `TEARDOWN VERIFIED`: empty state, no instance, volume, backup or VCN
   named `dsa-m2-lab`, production as before.
5. Delete `~/.docstore/disposable/m2-lab/` and check Cost Analysis the next day.

Teardown does not need your address to be unchanged: it uses OCI, not SSH.

## If something goes wrong

| What you see | Action |
| --- | --- |
| `No free capacity` | A judged result. Read the `FAIL` lines and `capacity.json`. Do not move to a paid shape without a decision |
| `The capacity and cost check COULD NOT RUN` | Not a capacity result. The `ERROR` line names the failing command; `capacity.json` records it. `limit-names.json` lists the limit names seen |
| `The plan was REJECTED` | Apply nothing; keep the set-aside plan in `logs/` |
| `terraform apply failed` | Some resources may exist. Run `plan` again (it may only add the missing ones), or `destroy-plan` and `destroy` |
| `errored.tfstate` | Keep it; copy it to the environment folder and do not retry before it is understood |
| `Verification FAILED` | The environment exists. Fix the cause and run `verify` |

Logs, plans and state hold identifiers and your IP address. Keep them out of the
repository.

## Tested offline

With Terraform 1.17.2, `oracle/oci` 9.15.0 and synthetic credentials: the mock
tests (6) and `fmt`/`validate`; real provider plans from empty and from
production-shaped state; and `disposable.ps1` end to end with stand-ins for the
OCI CLI, SSH and `terraform apply`
(`tests/test_terraform_disposable_workflow.py`, Windows,
`TERRAFORM_OFFLINE_PLAN=1`). The live run has since covered creation and
verification. Teardown has only been run offline.
