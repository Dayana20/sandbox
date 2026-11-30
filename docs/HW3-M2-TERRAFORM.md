# HW3 Milestone 2: Terraform implementation (Phase 2B)

Branch `yashwanth-hw3-m2-release`. Commands and checklists are in
[infra/terraform/README.md](../infra/terraform/README.md); the audit it builds on
is [HW3-M2-INFRASTRUCTURE-AUDIT.md](HW3-M2-INFRASTRUCTURE-AUDIT.md).

**Status:** written and validated offline. No Terraform command has contacted
OCI. Nothing is imported, applied, created or destroyed.

## Production inventory

Verified by the owner and recorded here without OCIDs. It was not re-checked
from this workstation.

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

**Unknown:** tenancy OCID, security list name and whether it is the VCN default,
VNIC OCID, existing tags, manual backups, whether the network is used only by
this application, remaining Free Tier quotas, rule descriptions.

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
| One disposable E2.1.Micro | Adds 50 GB. Within the free allowance only if the second micro instance and the storage are still unused. **Quota not verified** |
| Other shapes | Billable. Need explicit approval |
| Public IP | No price line or account-wide allowance was found. Unconfirmed |
| Boot volume backups | The documented free allowance is five. A pre-adoption backup uses one |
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

**This workflow has never run on GitHub.**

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
| Security list default or not | Wrong import address | Check in the console |
| Network exclusivity | Managing a shared resource | Owner confirms |
| Tenancy OCID, rule descriptions | Plan fails or shows an update | Console |
| Real API responses | First preview may show differences | Review; fix configuration |
| Quotas | Disposable creation may fail or cost money | Console check |
| Ephemeral public IP | Lost if the instance is ever replaced | Accept, or plan a reserved IP and a domain separately |
| No boot volume backup | No recovery point | Approve a manual backup before adoption |
| Local state on one machine | Loss means re-importing | Encrypted backups |
| No published image | Cloud evidence for Stages 1D and 1E blocked | First publication (Stage 1A) |

## Readiness

- **Phase 2C (production adoption):** the configuration is ready for an import
  **preview**, once an operator profile exists and the unknowns above are filled
  in. Importing needs its own approval.
- **Phase 2D (disposable environment):** ready to plan once quota is checked and
  creation approved. Provisioning and host bootstrap can be exercised on their
  own; deployment and rollback exercises wait for a published image.
