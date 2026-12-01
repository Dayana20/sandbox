# HW3 Milestone 2: Terraform implementation and production adoption (Phases 2B, 2C)

Branch `yashwanth-hw3-m2-release`. Commands and checklists are in
[infra/terraform/README.md](../infra/terraform/README.md); the audit it builds on
is [HW3-M2-INFRASTRUCTURE-AUDIT.md](HW3-M2-INFRASTRUCTURE-AUDIT.md).

**Status: Phase 2C is technically completed (2026-12-01).** Six existing
resources were [imported into Terraform state](#production-adoption-phase-2c6)
with nothing added, changed or destroyed. The operator
confirmed the [reviewer's approval](#review-record); a formal sign-off was not
recorded on the pull request. Some [follow-ups](#operational-follow-ups) are
open. Procedures are in the
[adoption runbook](HW3-M2-ADOPTION-RUNBOOK.md).

The sections for Phases 2C.4 and 2C.5 and for the rehearsal record what was true
when they were done, before the import.

## Production inventory

Verified by the owner and recorded here without OCIDs. The network, instance and
boot volume rows were re-checked on 2026-11-30, except where the limitations
below say otherwise. The host, application and certificate rows were not.

| Area | Value |
| --- | --- |
| Region, placement | `us-ashburn-1`, availability domain 2, fault domain 1, root compartment |
| Instance | `document-storage-api`, `VM.Standard.E2.1.Micro` (1 OCPU, 2 logical CPUs, 1 GB), on-demand, not resizable |
| Image | Canonical Ubuntu 24.04 (2026.10.27 build); Ubuntu 24.04.5 LTS |
| Boot settings | Paravirtualized, UEFI, in-transit encryption on; Secure Boot, Measured Boot, TPM off; IMDSv2 only |
| Boot volume | 50 GB, Balanced (10 VPUs/GB), Oracle-managed key, no backup policy, no replication |
| Network | VCN `document-storage-vcn` `10.0.0.0/16`; public regional subnet `document-storage-public` `10.0.1.0/24`; gateway `document-storage-igw`; default route table `0.0.0.0/0` to the gateway |
| Rules | Stateful ingress TCP 22, 80, 443 and ICMP 3/4 from anywhere, ICMP 3 from the VCN; all egress. No NSG, NAT or service gateway, DRG or peering |
| Addresses | Public `129.80.227.209`, **ephemeral**; the private address is kept in the ignored local files |
| Host | 952 MiB RAM, 2 GiB swap, about 40 GiB free; Docker 29.9.3; Compose 5.7.1; Nginx 1.24.0 |
| Application | Compose project `sandbox`, service `api`, `127.0.0.1:8000`, `/home/ubuntu/sandbox` at `483e58c` |
| Certificate | Expires 2026-12-05 08:19:29 UTC; renewal hook present; **automatic renewal not yet verified** |

Free allowances left after Phase 2D are in the
[disposable runbook](HW3-M2-DISPOSABLE-RUNBOOK.md#limits-cost-and-retention).

## Live inventory reconciliation (Phase 2C.4)

Done on 2026-11-30 from the operator's Windows workstation, with Terraform
1.17.2 and `oracle/oci` 9.15.0. All 24 OCI queries were `get`, `list` or search
calls and all succeeded. Terraform authentication with the passphrase-protected
key passed, using one region lookup in a separate folder, not the production
configuration. Identifiers and raw responses stay outside the repository.

| Check | Result |
| --- | --- |
| The six import IDs against the live resources | All match |
| Links between them: default route table and security list, subnet associations, gateway route, VNIC, boot volume | All match |
| Declared values: names, CIDRs, DNS labels, placement, shape, image, boot volume size, IMDS setting, both addresses | No differences |
| Firewall rules | Five ingress and one egress, as declared. None has a description |
| Security list | It is the VCN's default list |
| Tags | No free-form tags on the resources read; only Oracle's own creation and system tags |
| Boot volume backups | None |

**Network use.** One VCN and one instance were found. The VCN has one subnet,
route table, security list and internet gateway; no NAT, service or peering
gateway, DRG attachment or network security group. The only private IP in the
subnet is the API instance's. The compartment list returned no child
compartments. The owner confirmed on 2026-11-30 that the VCN, subnet, gateway,
default route table and default security list are used only by this project.

**Limitations**

- A point-in-time check. Later changes are not covered; the preview reads again.
- Queries covered the root compartment in `us-ashburn-1`. The tenancy search
  returns only the resource types OCI indexes.
- It compared saved API responses with the configuration. It is not a Terraform
  plan and cannot show what the provider will propose.
- Two values depend on provider behaviour read from its source: the instance
  response has no boot volume size (the provider reads it from the volume), and
  the VCN ICMP rule has no code (the provider's default).
- The public IP's lifetime (ephemeral) was not re-checked; the queries did not
  return it.
- Nothing on the host was inspected.

## Adoption preview (Phase 2C.5)

The operator made the plan on 2026-11-30 at 22:53 UTC with Terraform 1.17.2 and
the real `oracle/oci` 9.15.0. The saved plan and its log were then reviewed
without making another plan. Both stay outside the repository.

Plan SHA-256:
`b1cee9f5da5baf95f80b5b0114f4820f65a56c75c16ce5eb233cc933f2673cc6`

| Check | Result |
| --- | --- |
| Summary | `6 to import, 0 to add, 0 to change, 0 to destroy` |
| Resources | The six intended addresses; each `no-op` with an import, before equal to after, nothing unknown, no replacement |
| Identities | Each matches `imports.tf` and the live inventory |
| Safety checker with `--allow-import` | `ACCEPTED`, exit 0 |
| Safety checker without it | Exit 1, only for the six pending imports |
| Drift, deferred changes, actions | None |
| Warnings and errors in the log | None |
| Configuration checks, including the three instance postconditions | Passed |
| Outputs | Five new values (instance, VCN and subnet IDs, both addresses), written to state only |
| VM, boot volume, VNIC, addresses | No change proposed; boot volume, subnet and both addresses match the inventory |
| Inside the plan | Configuration and lock file equal the repository's; `prevent_destroy` on all seven resource blocks; one `ignore_changes`, the source image; no key or passphrase setting |

**One observation.** The imported values show
`assign_private_dns_record = false` on the instance, where the offline rehearsal
description says the provider leaves it unset. The configuration declares no
VNIC block, so nothing is proposed. Writing `true` there remains a hazard.

**Tooling.** The operator scripts are in `infra/terraform/scripts/adoption/`,
tested offline by `tests/test_adoption_scripts.py`. Their `review` and
`preflight` checks were run against this saved plan on 2026-11-30: the review
passed, and the configuration, lock file and variables still equal those inside
the plan, so the plan was not invalidated. The preflight stops, as intended,
until a new inventory is collected. The import path was then
[rehearsed offline](#offline-adoption-rehearsal) and later
[run against production](#production-adoption-phase-2c6).

**What this does not show.** The plan describes OCI at the moment it was made.
It manages no VNIC or boot volume resource of its own; they are covered as
attributes of the instance. It says nothing about the host.

## Offline adoption rehearsal

**A rehearsal against a fake API, not production.** The production run is recorded
[separately](#production-adoption-phase-2c6).

Done on 2026-11-30 on the operator's Windows machine: real Terraform 1.17.2 and
`oracle/oci` 9.15.0, the committed adoption scripts, byte-for-byte copies of the
production `*.tf` files and lock file, and the repository's fake OCI API.
Identifiers, key, backend and home folder were synthetic and temporary. To run
it again (about 25 minutes):

```powershell
$env:ADOPTION_REHEARSAL = '1'; python -m pytest tests/test_adoption_rehearsal.py -v
```

**Isolation.** Neither the real `oci` nor the real `terraform` was on `PATH` by
name. `TF_HOME_OVERRIDE` pointed the provider at a synthetic `~/.oci`. A local
proxy recorded and refused anything not redirected: a positive control with an
unresolvable name was recorded, and no scenario recorded a request. The fake API
received only `GET`. The production inputs, plan and local store were
fingerprinted before and after the main run and were identical.

**Result:** 27 of 27 scenarios passed after the fix below.

| Measured | Result |
| --- | --- |
| Preview | `6 to import, 0 to add, 0 to change, 0 to destroy`; checker exit 0; no state written |
| Preflight before the import | 37 checks passed |
| Import through `apply-adoption.ps1` | `6 imported, 0 added, 0 changed, 0 destroyed`, state verified, `IMPORT VERIFIED`, about 26 s |
| API requests made by `terraform apply` itself | None |
| State backup | Equal to the state (lineage, serial, six resources, five outputs); a state rebuilt from it planned no change |
| Fresh plan without the import blocks | Exit 0 with `-detailed-exitcode`: no changes |
| Wrong hash, plan over the age limit, other backend, old inventory | Refused; no state |
| Drift before the inventory (rule, tag, new subnet) | Refused by preflight; no state |
| Drift **after** the inventory (rule, tag) | Preflight cannot see it: the import ran, and the verification plan rejected it. For the rule, that plan proposed an `update` of the security list |
| Nonexistent or other resource identities | No acceptable plan |
| Wrong passphrase at preview, inventory and apply | Stopped; no state |
| Wrong passphrase given to `terraform apply` directly | Exit 1, **and a state with all six resources was written** |
| Failed apply through the script | Stopped; six resources in state; state backed up; undo and re-adoption worked |
| Process tree killed before the apply | Nothing written; the same plan ran afterwards |
| Process tree killed after the apply | Six resources in state, no backup; a second run refused; undo and re-adoption worked |
| Authentication lost after the apply | State intact; finished with the runbook's commands |
| State backup refused by file permissions | Script stopped; finished with the runbook's commands |
| Plan replaced while waiting for confirmation | Refused |

**Fixed as a result**

- A failed `terraform plan` left an `adopt.tfplan` behind, which blocked the next
  preview. It is now removed.
- A plan the checker rejected was still reported with a SHA-256. It is now set
  aside under another name, no hash is shown, and the script fails.
- `TF_HOME_OVERRIDE`, `TF_REATTACH_PROVIDERS` and the OCI CLI's credential
  variables were not refused. They are now.
- The runbook had no steps for a failed state backup or a verification plan that
  cannot run. Both now have commands, which the rehearsal executes as written.

**Limitations**

- The fake API returns what this repository wrote. It does not check request
  signatures or apply query filters, and real OCI may answer differently.
- `oci` was a stand-in that converts the fake's answers to the CLI's shape.
- Prompts were answered by a replaced `Read-Host`. Real typing was not tested.
- Terraform was started through a `.cmd` launcher, not `terraform.exe` directly.
- Interruption means killing the process tree before or after the apply, not
  Ctrl+C and not in the middle of a state write.
- Terraform failing to save state (`errored.tfstate`) was not produced; only a
  stand-in test covers it.
- Expiry was exercised by lowering the age limit to 0, not by an aged plan.
- Only the default security list variant. Isolation relies on the endpoint
  override and the proxy, not a firewall. Windows only; skipped in CI.
- The VM host check and host backup are not part of this rehearsal.
- `tests/test_terraform_offline_plan.py` was not rerun: its provider block names
  no profile, so the provider keeps the real `~/.oci/config` as a fallback. Its
  configuration is unchanged.

## Production adoption (Phase 2C.6)

The owner ran the backups, checks and import against real OCI and the real VM on
2026-11-30 and 2026-12-01. The saved files were inspected afterwards without
calling OCI, connecting to the VM or planning again. Times are UTC.

| Time | Step |
| --- | --- |
| 11-30 22:53 | Preview plan made (Phase 2C.5) |
| 12-01 01:13 to 01:15 | Pre-import health and host checks |
| 12-01 01:16 | Encrypted host backup |
| 12-01 01:24 | Boot volume backup created |
| 12-01 03:40 | [Review comment](#review-record) on pull request #68 |
| 12-01 04:58 to 05:03 | Fresh OCI inventory |
| 12-01 05:07 to 05:08 | Import of the saved plan, then state backup |
| 12-01 05:10 to 05:11 | Post-import host and health checks |

### Confirmed from saved evidence

| Result | Evidence |
| --- | --- |
| `6 imported, 0 added, 0 changed, 0 destroyed` | The apply log |
| The plan applied is the one previewed | The archived plan has SHA-256 `b1cee9f5da5baf95f80b5b0114f4820f65a56c75c16ce5eb233cc933f2673cc6` |
| State holds the six intended resources | Serial 1. The IDs in the apply log, the state and the applied `imports.tf` are the same six. State verification against the applied plan was run again: 0 failures |
| The applied plan holds no infrastructure change | The checker with `--allow-import`, run again: `ACCEPTED` |
| State backup | Same lineage, serial and content as the state. Only the order of the six check results differs |
| Boot volume backup | `docstore-pre-terraform-adoption-20261130`: manual, full, `AVAILABLE`, 8 GB stored for the 50 GB volume, no expiry |
| Host backup | `host-20261130T201602.tar.gz.gpg`, 28,873 bytes, symmetric AES-256 header, SHA-256 `82c2c7e28eb302635978e2a4b99260114f896f6f00256d49b96187f9f190cca5` |
| Public checks unchanged | The saved pre and post files were identical: 11 status results and the certificate end date. The operator's check of 12-01 06:56 UTC later overwrote `post.txt`, again identical to `pre.txt` |
| VM and application unchanged | Pre and post host checks agree on boot time, deployed commit, local changes, container image, start time and restart count, the `127.0.0.1:8000` listener, local health, Nginx, services and certificate. Only memory use differs |
| Live resources just before the import | The saved inventory was compared with the applied plan again: 21 checks, 0 failures. It covers the six resources, both IP addresses, the boot volume and network use |

### Reported by the operator, not saved to a file

| Result | What the files do show |
| --- | --- |
| The fresh plan after the import showed no changes, the strict checker accepted it, and the script ended with `IMPORT VERIFIED` | The script does not log these steps. `imports.tf` and the plan were moved, which happens only after state verification passes, and no rejected `verify.tfplan` remains. A plan that failed to run would also leave none |
| The host backup decrypted and listed 99 entries | The script gives the file its final name only after it decrypts and every required entry is listed. The count is not saved, and the file was not decrypted again |
| The twelfth public check, `/health/provider` with a login, returned 200 | `health-check.ps1` does not save the logged-in result |

A [logged no-change plan](HW3-M2-ADOPTION-RUNBOOK.md#7-after-the-import) would
turn the first row into saved evidence. It has not been run.

The post-import host check does not read IP addresses from OCI. That they are
unchanged rests on the public checks answering at the same address and on the
operator's report.

### Rehearsal and production compared

| | Offline rehearsal | Production |
| --- | --- | --- |
| API | Fake, in this repository | Real OCI, `us-ashburn-1` |
| Resources and credentials | Synthetic | The live deployment and the owner's key |
| Runs | 27 scenarios, including failures and recovery | One import, which succeeded |
| Recovery and undo steps | Executed | Not needed, so not exercised |
| Backups and host checks | Not part of it | Done, as above |

### Review record

**Reviewer approval was confirmed by the operator.** On 2026-12-01, after the
import, the operator stated that Dayana20's review was understood as approval
before the adoption, and that the SSH concern was addressed before proceeding.

**The formal sign-off was not recorded on the pull request.** The runbook asks for
name, date, plan SHA-256 and approve or reject. What
[pull request #68](https://github.com/Dayana20/sandbox/pull/68) holds, as read on
2026-12-01:

- [Review by Dayana20](https://github.com/Dayana20/sandbox/pull/68#pullrequestreview-6124730449),
  2026-12-01 03:40:06 UTC, on commit `9d23c6f`, state **`COMMENTED`**, not
  `APPROVED`: "Hey the plan looks consistent with importing the existing
  resources, but can you confirm why SSH is open to all IPs? It looks like this
  setup currently allows SSH on port 22 from anywhere."
- [Reply by Yashu2903](https://github.com/Dayana20/sandbox/pull/68#issuecomment-7300357511),
  04:04:47 UTC: the rule is existing, used for administration and SSH-based
  deployment; adoption preserves it unchanged; tightening it is a separate task
  after adoption.

The comment does not name the plan hash. The SSH concern was addressed by that
reply: the rule itself was not changed, and its
[hardening](HW3-M2-INFRASTRUCTURE-AUDIT.md#ssh-exposure-security-hardening-follow-up)
is still open. The owner ran the import about one hour after the reply.

## Operational follow-ups

| Item | State on 2026-12-01 | Action |
| --- | --- | --- |
| **TLS renewal not verified** | Served certificate ends 2026-12-05 08:19:29 UTC. Cron file present and cron active. No renewal observed yet | Renewal is due from about 12-02 00:20 UTC. Check the served date and the Certbot log from 12-02; if the date has not moved on 12-03, fix it ([DEPLOYMENT.md](DEPLOYMENT.md#certificate-renewal)) |
| **Notification subscription `PENDING`** (topic `document-storage-alerts`) | Still pending in the inventory of 12-01 about 05:00 UTC. An unconfirmed subscription receives nothing | Owner confirms it from the confirmation message, or recreates it, then checks for `ACTIVE`. What publishes to the topic was never checked, so do not rely on it for certificate expiry |
| [SSH open to the internet](HW3-M2-INFRASTRUCTURE-AUDIT.md#ssh-exposure-security-hardening-follow-up) | Unchanged by design; raised in review | Separate hardening task |
| Verification output not saved | See above | Run the [logged no-change plan](HW3-M2-ADOPTION-RUNBOOK.md#7-after-the-import) |
| State and backups on one machine | No second copy is evidenced | Copy the state backup and host backup to an encrypted removable drive |
| Backup cost | Not checked after creation | Check Cost Analysis |
| CI on the adoption code | Pull request #68 has merge conflicts and no check has run on it | Resolve the conflicts and let CI run before merging |

The notification topic and subscription are not managed by Terraform.

## Architecture and ownership

```text
envs/production  ── explicit resources, adoption only ──> existing VCN, gateway,
                    (prevent_destroy, postconditions)     route table, security list,
                                                          subnet, instance
envs/disposable  ──> modules/network ──> own VCN, gateway, routes, rules, subnet
                 └─> modules/compute ──> one amd64 instance + bootstrap/cloud-init
Host contents (Nginx, certificates, .env, containers, release state): never Terraform.
```

| Class | Resources |
| --- | --- |
| Managed after import | Instance (with boot volume and VNIC), VCN, gateway, default route table, security list, subnet |
| Inputs only | Compartment, availability domain, fault domain, source image |
| Checked, never declared | Private IP, ephemeral public IP |
| Outside Terraform | IAM, tenancy, credentials, everything on the host, GitHub, GHCR, provider accounts |
| Created for disposable use | Their own network and instance |

Production does not call the modules. Lifecycle settings must be literal, so one
module cannot protect production and still allow teardown, and fitting a generic
module to hand-made resources would add risk. The cost is two descriptions that
can drift.

### Variables

| Environment | Variables |
| --- | --- |
| Production | `region`, `oci_config_profile`, `oci_auth`, `compartment_ocid`, `network_ownership_confirmed`, `security_list_is_vcn_default`, `availability_domain`, `fault_domain`, `source_image_ocid`, `expected_public_ip`, `expected_private_ip`, `ingress_rule_descriptions`, `egress_rule_description` |
| Disposable | `region`, profile and auth, `compartment_ocid`, `availability_domain`, `cost_and_quota_reviewed`, `environment_name`, `owner`, `purpose`, `expires_on`, `shape`, `ocpus`, `memory_gbs`, `image_ocid`, `boot_volume_gbs`, `swap_size_gbs`, `vcn_cidr`, `subnet_cidr`, `ssh_source_cidr`, `gateway_source_cidr`, `ssh_authorized_keys` |

CIDRs, names, shape and boot volume size are literals in production because they
describe what exists.

## Production safety

Reproduced offline: the VM replacement in the first row, the plan failure on an
image mismatch, the rejection of a skipped import, the tag case and the removed
block. The other provider behaviour is read from its source or documentation,
not reproduced.

| Hazard | Where it comes from | Control |
| --- | --- | --- |
| Writing `assign_private_dns_record = true` (a true fact about the VM) **replaces the instance** | After import the provider leaves it unset, and it forces replacement | No `create_vnic_details` block; `prevent_destroy`; checker |
| A changed image ID replaces the boot volume **in place** | `source_id` is updatable, so `prevent_destroy` does not stop it | `ignore_changes` on that one attribute, plus a postcondition that fails the plan on any mismatch |
| Moving or removing the ephemeral public IP | Changing `assign_public_ip` | The VNIC is not declared; postconditions check both addresses |
| A changed SSH key or `user_data` replaces the instance | Provider source | `metadata` is not declared |
| "Creating" a default route table or security list overwrites live rules | These resources adopt, then update (provider source) | Import first; checker rejects any create |
| Destroying them clears all rules | Provider source | `prevent_destroy`; never remove their blocks |
| Undeclared tags being removed | | Not declared; a plan with hand-set, default and system tags showed no change |
| Deleting a `resource` block plans a destroy | `prevent_destroy` goes with the block | Checker rejects the delete; review; use `terraform state rm` instead |

There is no broad `ignore_changes`.

### No-change acceptance criteria

1. Import preview: `6 to import, 0 to add, 0 to change, 0 to destroy`, accepted by
   `check_plan.py --allow-import`, reviewed by a second person.
2. After import: `check_plan.py` accepts a fresh plan with no flag.
3. State backed up; public checks unchanged.

A difference is fixed in configuration or variables, never by changing the
resource and never by hiding it.

## State protection

**Production, checked 2026-12-01.** State and its copies are in
`~/.docstore/terraform/production/`, outside the repository and OneDrive:
`production.tfstate`, the backup, the applied plan and `imports.tf`, and the
preview and apply logs. Access is limited to the owner's account and `SYSTEM`,
and Windows reports BitLocker on for that drive. No state, plan or `imports.tf`
file is tracked or appears in any commit, and none is in the working tree; the
ignored `.terraform/` folder holds only the pointer to the backend. The state
holds identifiers, addresses and the SSH public key, and no private key or
passphrase.

Separate local state per environment at an encrypted path given at `init`,
backed up around every write. State, plans, real variable files, local
inventory and keys are ignored by Git anywhere in the repository, `imports.tf`
under `infra/terraform`, and tests fail if such a file becomes committable.
Ignore rules match names only, so a plan saved under an unusual name, or
`git add -f`, would get past them. Local state has no shared locking, so one
named operator runs Terraform. A remote OCI Object Storage backend was
considered and deferred: it needs a new bucket.

## Disposable environments

Own VCN (default `10.50.0.0/16`, never production's range), security list,
instance and state. SSH is restricted to a CIDR of /16 or narrower; 80 and 443
default to the same source; nothing else is open, so the API, a database and an
agent stay private. Names carry `dsa-<environment>`; free-form tags record
project, environment, owner, purpose, expiry and `managed_by`. Shapes are
limited to amd64. Creation requires `cost_and_quota_reviewed = true`. Destroy
removes the boot volume (`preserve_boot_volume = false`); the teardown checklist
verifies it.

The application has no in-memory storage outside tests, so storage routes need a
separate Dropbox test app. Health, deployment and rollback exercises do not.

## Host bootstrap

cloud-init on Ubuntu 24.04 installs Docker 29.9.3 and Compose 5.7.1 from Docker's
repository (pinned, with Docker's signing key in the repository), Nginx,
Certbot 5.10.0 in `/opt/certbot`, log rotation for containers, 2 GB swap, the
deployment directories with their permissions, and firewall rules for 80 and
443. It reuses the repository's Nginx configuration, renewal hook and cron file.

It obtains no certificate, logs in nowhere, clones nothing, deploys nothing and
holds no secret. Remaining steps (TLS, gateway password, runtime file, enabling
the gateway, registry token, deployment) are in the README.

**Why not Ubuntu's Docker packages:** Ubuntu's `docker-compose-v2` 2.40.3 accepts
`config --no-env-resolution` but still writes runtime values into the output.
Compose 5.4.0 and 5.7.1 do not. The release tooling reads that output in memory
and does not store it, but the release document's statement that runtime values
are not rendered holds only for newer Compose. Production runs 5.7.1.

**Known limits:** package versions other than Docker's are not pinned;
`netfilter-persistent save` also stores Docker's own chains; containers can
reach the instance metadata service; PyPI dependencies of Certbot are not
hash-locked.

## Cost and capacity

**Reported expenditure to date: $0** (owner). No billing data was seen.

| Item | Status |
| --- | --- |
| Production | One E2.1.Micro and a 50 GB boot volume |
| One disposable E2.1.Micro | **Created 2026-12-01**, 50 GB. A live check found a free micro instance and storage first. Both free micro instances are now in use. Retained until 2026-12-08 |
| Other shapes | Billable. Need explicit approval |
| Public IP | No price line or account-wide allowance was found. Unconfirmed |
| Boot volume backups | The documented free allowance is five. The pre-adoption backup uses one (8 GB stored). Cost Analysis not rechecked |
| Network egress | Documented 10 TB a month free |
| State | Local, no OCI cost |
| Outside allowances | Block storage about 0.0425 USD per GB-month at Balanced |

Allowances and prices are as recorded on 2026-11-30 in the audit. Not every new
resource is free. Oracle may also reclaim idle Always Free instances.

Capacity: 952 MiB of RAM leaves no realistic room for a database and an agent
beside the API. That sizing decision is still open, and the free Ampere shape is
ARM while the release pipeline is amd64.

Before creating: approval, quota check, cost review. After destroying: empty
state, console search, Cost Analysis the next day.

## Integration with the immutable release pipeline

- Terraform stops at the host. It does not deploy, and production adoption
  changes nothing on the VM, so the operational Milestone 1 workflow and the
  Milestone 2 release state are unaffected.
- Bootstrap creates the paths `run_digest_deployment.sh` expects:
  `~/sandbox/.env` (supplied by the operator), `~/sandbox/secrets`,
  `~/sandbox/.release-state` and `~/.document-storage-m2`. Compose 5.7.1 renders
  `compose.production.yaml` in the form the release validator accepts.
- `deploy-image-oci.yml` is bound to the production environment and secrets, so
  it cannot target a disposable host. Use the host script directly there.
- The host script needs a manifest from a successful GHCR publication. **None has
  happened** (the pending part of Stage 1A), so the cloud evidence for Stages 1D
  and 1E waits for it. See
  [the stage status](HW3-M2-INFRASTRUCTURE-AUDIT.md#12-stage-1-status).
- The workflow's public checks require a trusted certificate. With a self-signed
  one, check with `--cacert` and call `finalize` by hand.

## CI

`.github/workflows/terraform.yml` runs for infrastructure changes on
`hw3-milestone2`: format, init without backend, validate, mock tests, checker and
policy tests, the offline adoption rehearsal, cloud-init validation and
ShellCheck. Terraform is a version- and hash-pinned download and actions are
pinned by commit. It has no credential and no plan, apply, import or destroy
step. Existing workflows are unchanged. The checker and policy tests also run in
the normal application CI.

**This workflow has never run on GitHub.** Pull request #68 would trigger it,
but its merge conflicts mean no check has run.

## Validation results

Terraform 1.17.2 (HashiCorp signature and checksum verified), `oracle/oci` 9.15.0.

| Check | Result |
| --- | --- |
| `terraform fmt -check -recursive` | Passed |
| `init`, `validate`, production and disposable | Both: `Success! The configuration is valid.` |
| `terraform test` with mock provider | Production 4 passed; disposable 6 passed |
| Offline adoption rehearsal, no network | 11 passed: both security list variants plan as no change after real `terraform import`; the import-block preview and its state-only apply are clean; real plans that create, update, delete or replace, drift alone, and `-target` or `-refresh-only` plans are all refused; the provider sent only `GET` |
| Plan checker and policy tests | 91 passed |
| cloud-init schema | `Valid schema`; 13.5 KB of the 32 KB metadata limit after compression |
| Bootstrap scripts in an Ubuntu 24.04 container | Passed with `systemctl` and Certbot stubbed and swap off: directories, permissions, firewall order, repeat run, gateway script refusals and a real `nginx -t` (earlier run; scripts unchanged since) |
| Pinned packages | Docker 29.9.3 and Compose 5.7.1 installed from Docker's repository; Certbot 5.10.0 installed (earlier run) |
| Full application suite, Linux, Nginx required, no network | 1219 passed, 12 skipped, none failed |
| The 12 skips, matched by test name | 11 rehearsal tests, passed in the rehearsal run; 1 Docker build-context test, passed on the host daemon with `REQUIRE_DOCKER_CONTEXT_TESTS=1`. All 1231 tests passed at least once |
| Ruff, full mypy | Ruff clean; mypy clean on 121 files (Windows and Linux) |
| actionlint, ShellCheck | All five workflows; bootstrap, render, release wrapper and Certbot hook scripts passed |
| Release engineering | No application, release script, Compose, Dockerfile, existing workflow or existing test file differs from `acfe838` |

**What the rehearsal does and does not show.** The real provider imports and
plans against a fake API written from the inventory and the provider source. It
shows how the configuration and provider behave for those responses. It cannot
show that OCI returns the same fields. Only the real import preview can.

Not tested: any real OCI call, a real instance booting with this cloud-init,
swap creation, certificate issuance, a real teardown.

## Remaining unknowns and risks

| Item | Consequence | Next step |
| --- | --- | --- |
| Certificate renewal unverified | Expiry on 2026-12-05 | Check the served expiry from 2026-12-02 |
| SSH open to `0.0.0.0/0` | Exposed to password and key attacks, depending on unchecked SSH settings | Hardening follow-up |
| Disposable environment past its date | Possible cost and an unattended host | Destroy by 2026-12-08 |
| Ephemeral public IP | Lost if the instance is ever replaced | Accept, or plan a reserved IP and a domain separately |
| One manual boot volume backup, no schedule, restore never tried | The recovery point ages | Decide on a schedule and test a restore |
| Local state on one machine | Loss means re-importing | A second encrypted copy |
| No published image | Cloud evidence for Stages 1D and 1E blocked | First publication (Stage 1A) |

## Readiness

- **Phase 2C (production adoption):** **technically completed** on 2026-12-01
  ([results](#production-adoption-phase-2c6)). Reviewer approval was
  [confirmed by the operator](#review-record), without a formal sign-off on the
  pull request. Terraform now tracks the six resources, so any
  production change to them is a reviewed configuration change.
- **Phase 2D (disposable environment):** **complete** on 2026-12-01. `dsa-m2-lab`
  is provisioned through Terraform, verified and running, with no application on
  it ([record](HW3-M2-DISPOSABLE-RUNBOOK.md#live-record-2026-12-01),
  [evidence](evidence/phase2d-disposable-environment.json)). Destroy it by
  2026-12-08. Deployment and rollback exercises wait for a published image.
