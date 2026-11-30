# HW3 Milestone 2: infrastructure audit and Terraform plan (Phase 2A)

Audit date: 2026-11-30. Branch: `yashwanth-hw3-m2-release` at `acfe838`.

Nothing was created, changed, imported or destroyed. No SSH session and no OCI
API call was made. The only contact with production was a handful of
unauthenticated requests to its public address.

## How to read the evidence tags

| Tag | Meaning |
| --- | --- |
| **[live]** | Observed from outside on 2026-11-30 |
| **[repo]** | Read from files in this repository. Shows intent or a recorded observation, not today's state |
| **[source]** | From a vendor page or file read on 2026-11-30 ([sources](#sources)) |
| **[assumed]** | Inference or general product knowledge that was not checked |
| **[unknown]** | Not retrievable from this workstation |

## Summary

1. **Time-sensitive:** the production TLS certificate expires **2026-12-05
   08:19 UTC** and is valid for only 160 hours. **[live]** By Certbot's
   half-lifetime rule it should be renewed from about 2026-12-02 00:20 UTC
   **[source]**. No automatic renewal of it has been observed. Check it on
   December 2.
2. The cloud side of production (VM, network, firewall, IP) is entirely
   hand-made, with no Infrastructure as Code. **[repo]**
3. No inventory of it could be taken: OCI CLI and Terraform are not installed
   here and there is no OCI profile. The [console list](#information-needed-from-the-oci-console)
   and [host script](#appendix-read-only-host-inventory-script) close the gap.
4. A new VM cannot yet be rebuilt from the repository alone: certificate
   issuance, Certbot installation and the deploy user setup are not recorded
   as runnable steps.
5. Recommended next step: build Terraform against a disposable environment
   first, and take production only as far as a reviewed import plan.

## 1. Current architecture

```text
Consumer ── HTTPS 443 ──> OCI security rules ──> VM firewall ──> Nginx (TLS, Basic login)
                                                                    │ 127.0.0.1:8000
                                                                    v
                                                        API container (uid 10001)
                                                                    │
                                             Dropbox · Google Calendar (Team 5) · Trello (Team 4)

GitHub Actions ── SSH 22 ──> VM: git fast-forward + docker compose build   (Milestone 1, operational)
GitHub Actions ── SSH 22 ──> VM: pull image by digest, rollback            (Milestone 2, not yet used)
```

## 2. Repository audit

| Area | Version-controlled | Configured by hand | Missing |
| --- | --- | --- | --- |
| VM, VCN, subnet, rules, public IP | Nothing | All of it, in the OCI console | Any definition of these resources |
| Host packages | `apt-get` lines for Git, Docker, Compose, Nginx in `docs/DEPLOYMENT.md` | Installation itself | Automated bootstrap; version pins |
| VM firewall | Example `iptables` commands | Rules and persistence | Declared rule set |
| Deploy user, SSH, sudo | A one-line requirement | User, keys, sudoers | Runnable setup |
| Nginx | `infra/nginx/document-storage.conf` (IP hard-coded) | Install, `.htpasswd` | Templating for another address |
| Certificate | `infra/certbot/` cron file and reload hook | Certbot install, issuance | The issuance command, deliberately not recorded |
| Application | `Dockerfile`, `compose.yaml`, `compose.production.yaml` | `.env`, `secrets/` | Log rotation, image cleanup |
| Deployment | `deploy-oci.yml`, `deploy-image-oci.yml`, `publish-image.yml`, `scripts/deploy_release.py` | GitHub environments and secrets, GHCR access | |
| Cost | `docs/COST.md` covers the cost of one upload (time, memory, Dropbox calls) | | Any infrastructure cost record |
| Ownership | Task owners in `DESIGN.md` section 9 | | Owner of tenancy, VM, address, certificate, bill |
| Teardown | Manual steps in `docs/DEPLOYMENT.md` | | A check that nothing billable remains |
| Operations | Deploy, rollback, logs and diagnosis in `docs/DEPLOYMENT.md` | | Backup/restore, rebuild, monitoring, escalation |

Discrepancies found:

- `docs/DEPLOYMENT.md` and `DESIGN.md` say the gateway revision is not deployed,
  and `docs/HW3-M1-EVIDENCE.md` section 5d is `PENDING`. The live service now
  behaves as that revision. **[live]** A local tag
  `deploy-oci-hw3-secure-20261128-222048` points at `483e58c`. Which commit is
  running cannot be seen from outside. **[unknown]**
- The Phase 2A brief says Stages 1A–1E are implemented. This branch contains
  1A–1C; its release document describes 1D and 1E as future work. Other
  worktrees were not inspected.
- The local ref `origin/hw3-milestone2` is `483e58c`, and there is no remote ref
  for this branch, so the Milestone 2 release tooling does not appear to be
  pushed. (Refs were not re-fetched.)

## 3. Infrastructure inventory

### Cloud resources

| Item | Value | Evidence |
| --- | --- | --- |
| Public IPv4 | `129.80.227.209` | [repo], answers [live] |
| Region | `us-ashburn-1` (the address is in Oracle's published `129.80.0.0/16` range for it) | [source] |
| Home region of the tenancy | | [unknown] |
| Instance name | `document-storage-api` | [repo] |
| Shape | `VM.Standard.E2.1.Micro`, 1 GB | [repo] |
| Operating system | Ubuntu 24.04 | [repo]; the server reports Ubuntu [live] |
| Availability domain, compartment, source image | | [unknown] |
| Boot volume size, performance, block volumes | | [unknown] |
| VCN and subnet CIDRs, route table, internet gateway | | [unknown] |
| Security lists, network security groups | `DESIGN.md` records that on Nov 28 only TCP 22, 80, 443 were allowed | [repo]; current rules [unknown] |
| Public IP type (reserved or ephemeral), private IP | | [unknown] |
| Tags, backup policy, IAM, other resources in the tenancy | | [unknown] |
| Application-owned versus shared resources | Cannot be separated without the inventory | [unknown] |

### Public behaviour, 2026-11-30 16:39 UTC [live]

| Check | Result |
| --- | --- |
| `GET /` and `GET /health` over HTTPS | 200 |
| `HEAD /health/provider` without login | 401, realm `Document Storage API` |
| `http://…/health` | 301 to HTTPS |
| Port 8000 | Connection timed out from this network |
| Server header | `nginx/1.24.0 (Ubuntu)` |
| TLS | 1.3 negotiated, chain verifies |
| Certificate | Let's Encrypt (issuer `YE2`), SAN is the IP address, 2026-11-28 16:19 to 2026-12-05 08:19 UTC |

Port 22 was not probed.

### Host

Nothing below was verified today. There is a `known_hosts` entry for the VM on
this workstation, but no SSH configuration naming a user or key, so no login was
attempted.

| Item | Repository says | Today |
| --- | --- | --- |
| CPU, RAM | Shape above | [unknown] |
| Swap, disk size and use | Not recorded | [unknown] |
| Docker, Compose | `docker.io`, `docker-compose-v2` from apt | Versions [unknown] |
| Application container | `document-storage-api`, `127.0.0.1:8000`, 650 MB, 128 processes | [unknown] |
| Nginx | `sites-available/document-storage.conf` | Running 1.24.0 [live]; file match [unknown] |
| Certbot | `/opt/certbot/bin/certbot` 5.10.0, cron 01:17, 09:17, 17:17 | [unknown] |
| Firewall | iptables with `netfilter-persistent` | [unknown] |
| SSH daemon settings | Not recorded | [unknown] |
| Deployment directory | `~/sandbox` (git checkout) | [unknown] |
| Secrets | `~/sandbox/.env` 600; `secrets/` root 0711, token 10001 0400; `/etc/nginx/.htpasswd` root:www-data 0640; `/etc/letsencrypt/` | [unknown] |
| Release state (Milestone 2) | `~/sandbox/.release-state`, bundles in `~/.document-storage-m2/` | Not expected to exist yet [assumed] |
| Logs | Docker json logs without rotation, `/var/log/nginx/`, `/var/log/letsencrypt/` | [unknown] |
| Services | Docker, Nginx, cron, SSH | [unknown] |
| Restart and recovery | `restart: unless-stopped`; manual diagnosis and rollback | Reboot behaviour [unknown] |

### Information needed from the OCI Console

Record names and values. Keep OCIDs in a private note or an untracked
`terraform.tfvars`, not in this document.

1. **Tenancy:** home region; account type (Free Tier, trial or Pay As You Go);
   who the administrators are; whether others use this tenancy.
2. **Compartment** holding the VM, and everything else in it.
3. **Compute → Instance:** OCID, availability and fault domain, shape, OCPUs,
   memory, image name and OCID, launch date, tags, whether legacy (v1) instance
   metadata is enabled, in-transit encryption, preemptible or not.
4. **Boot volume:** OCID, size, VPUs/GB, backup policy, existing backups, KMS key.
5. **Block volumes** attached or present in the compartment.
6. **VNIC:** private IP, subnet, NSGs, skip source/destination check.
7. **Public IP:** reserved or ephemeral. This decides whether the address can
   survive instance replacement.
8. **VCN:** name, CIDRs, DNS label; whether anything else uses it.
9. **Subnet:** CIDR, regional or AD-specific, public or private, route table,
   security lists, DHCP options.
10. **Route tables, internet/NAT/service gateways:** every rule, and whether each
    table is the VCN default.
11. **Security lists and NSGs:** every ingress and egress rule with source,
    protocol, ports and stateless flag; whether each list is the VCN default.
12. **Limits, Quotas and Usage:** E2.1.Micro and A1 availability, block storage
    used, VCN count, public IPs.
13. **Billing → Cost Analysis:** actual cost for the last full month by service,
    any budgets or alerts, trial expiry date.
14. **Identity:** policies that apply to the compartment (read only).

Menu **Governance → Tenancy Explorer** helps list everything in a compartment.
[assumed]

## 4. Security and reliability gaps

### Security

| Gap | Evidence |
| --- | --- |
| The API has no caller authentication; one Basic-auth gate gives every login full access, with no rate limit | [repo] |
| SSH is documented as open to `0.0.0.0/0` | [repo]; actual rule [unknown] |
| The deploy user needs passwordless `sudo docker`, which amounts to root | [repo]; actual sudoers [unknown] |
| GitHub holds a long-lived deploy key | [repo] |
| Credentials are plain files on one disk with no documented rotation or backup | [repo] |
| Containers may reach the instance metadata service; legacy v1 endpoints may be on | [assumed] |
| No documented OS patching | [repo] |
| The server header discloses the Nginx version | [live] |

### Reliability

| Gap | Evidence |
| --- | --- |
| 160-hour certificate, renewal by one cron line, no expiry alert | [live], [repo] |
| No monitoring, metrics or alerting | [repo] |
| One VM, one container, no failover | [repo] |
| No known backup of `.env`, token, `.htpasswd`, certificates or release state | [repo]; volume backups [unknown] |
| Release state lives inside the git checkout, so `git clean -fdx` or VM loss removes the rollback record | [repo] |
| No Docker log rotation and no image cleanup, so the disk can fill | [repo] |
| The operational workflow builds on a 1 GB VM that is also serving | [repo] |
| If the public IP is ephemeral, replacing the VM loses the address, certificate, `OCI_HOST` and every published URL | [assumed] |
| Oracle may reclaim idle Always Free instances: over 7 days, 95th-percentile CPU under 20% and network under 20% (memory applies to A1 only) | [source]; whether this tenancy is exposed [unknown] |
| The Milestone 1 workflow ignores Milestone 2 release state and can bypass it | [repo] |
| Milestone 2 blocks deployment after any runtime or Compose change, with no re-baseline operation | [repo] |

## 5. Terraform ownership model

| Resource | Class | Notes |
| --- | --- | --- |
| Compute instance | **Import and manage** | Protected, see section 7 |
| VCN, subnet, internet gateway, route table, security list, NSG | **Import and manage** if used only by this application; otherwise **data source** | Decide after the inventory |
| Reserved public IP, if one exists | **Import and manage** | Protected |
| Ephemeral public IP | **Outside** | Part of the instance's VNIC |
| Boot volume | Managed through the instance; not a separate resource | Never let a plan touch it |
| Backup policy assignment | **Import** if present; adding one later is a separate approved change | |
| Compartment, availability domain | **Data source** | |
| Tenancy, IAM users, groups, policies, API keys | **Outside** | Shared and security-sensitive |
| State bucket | **Outside** the stacks that use it; created once by hand | Needs approval |
| Nginx, Certbot, Docker, firewall rules on the host | **Outside** for production; bootstrap script for new VMs only | |
| `.env`, tokens, `.htpasswd`, TLS keys, release state | **Outside**, always | Never in Terraform variables or `user_data` |
| GitHub environments and secrets, GHCR, provider accounts | **Outside** | |
| Disposable VCN, subnet, rules, instance | **Created only for disposable environments** | Destroyed after use |

### Import mapping

Nothing is imported yet. IDs come from the console inventory.

| OCI object | Proposed address in `envs/production` | Import ID |
| --- | --- | --- |
| VCN | `oci_core_vcn.this` | VCN OCID [assumed] |
| Internet gateway | `oci_core_internet_gateway.this` | OCID [assumed] |
| Route table | `oci_core_route_table.public`, or `oci_core_default_route_table.this` if it is the VCN default | OCID [assumed] |
| Security list | `oci_core_security_list.public`, or `oci_core_default_security_list.this` | OCID [assumed] |
| NSG and rules | `oci_core_network_security_group.this`, `…_security_rule.this["name"]` | Check the provider docs for the rule ID format |
| Subnet | `oci_core_subnet.public` | OCID [assumed] |
| Reserved public IP | `oci_core_public_ip.this` | OCID [assumed] |
| Instance | `oci_core_instance.api` | Instance OCID [source] |
| Backup assignment | `oci_core_volume_backup_policy_assignment.boot` | OCID [assumed] |

## 6. Proposed Terraform architecture

```text
infra/
├── nginx/  certbot/              existing files, unchanged
└── terraform/
    ├── README.md                 setup, plan review, teardown, ownership
    ├── modules/
    │   ├── network/              VCN, gateway, route table, security rules, subnet
    │   └── compute/              one instance, SSH key, cloud-init
    ├── bootstrap/
    │   └── cloud-init.yaml.tftpl packages, directories, firewall, Nginx, cron, hook
    ├── envs/
    │   ├── production/           explicit resources, import blocks, lifecycle protection
    │   │   ├── versions.tf  backend.tf  providers.tf  main.tf  imports.tf
    │   │   ├── variables.tf  outputs.tf  terraform.tfvars.example
    │   └── disposable/           calls modules/network and modules/compute
    │       ├── versions.tf  backend.tf  providers.tf  main.tf
    │       └── variables.tf  outputs.tf  terraform.tfvars.example
    └── scripts/check_plan.py     rejects unsafe production plans
```

`infra/**` already forces LF line endings and is excluded from the Docker
context.

### Design decision: production does not call the modules

`lifecycle` settings accept only literal values **[source]**, so one module
cannot protect production and still allow disposable teardown. Production is
also hand-made, and bending a generic module to match it exactly adds
complexity.

- **Chosen:** production declares its resources directly with literal
  protections; disposable and any later environment use the modules.
- **Cost:** two descriptions of the same shape that can drift. The disposable
  environment is what proves the setup is reproducible.
- **Alternative:** modules everywhere with protection only from the plan check.
  Less duplication, weaker protection.

### Versions

| Component | Constraint | Current release [source] |
| --- | --- | --- |
| Terraform | `required_version = "~> 1.17.0"` | 1.17.2 (2026-11-11) |
| `oracle/oci` provider | `version = "~> 9.15"` | 9.15.0 (2026-11-25) |

Commit `.terraform.lock.hcl`. Upgrade the provider only with a reviewed
no-change plan.

### Variables, outputs, sizing

- **Variables:** `region`, `compartment_ocid`, `environment`, `owner`,
  `vcn_cidr`, `subnet_cidr`, `ssh_allowed_cidrs`, `ssh_public_keys`, `shape`,
  `ocpus`, `memory_gbs`, `boot_volume_gbs`, `image_ocid`, `expires_on`
  (disposable only).
- **Outputs:** instance ID, public and private IP, subnet ID, SSH command.
- **Production sizing:** exactly what exists. No resizing during adoption.
- **Disposable sizing:** E2.1.Micro if the tenancy still has one free,
  otherwise a small x86 flex shape.

### Tagging

Use free-form tags: `project=document-storage`, `environment`, `owner`,
`managed_by=terraform`, `expires_on`. Defined tags need tenancy-level setup and
are not worth it here. Adding tags to production is a change, so it happens
after adoption as its own approved plan.

### State and sensitive values

- Native `oci` backend in a private Object Storage bucket with versioning; it
  needs `bucket` and `namespace` and supports locking. **[source]** One state
  key per environment. Optionally a customer-managed key.
- State and saved plans are sensitive: they hold OCIDs, addresses and instance
  metadata. Never commit them.
- Add to `.gitignore`: `*.tfstate*`, `*.tfplan`, `.terraform/`, `*.tfvars`
  (keeping `*.tfvars.example`).
- Authentication uses the operator's own OCI profile or session token. No keys
  in the repository. Terraform does not run in CI during Phase 2B.
- Application secrets are delivered to the host by hand, as today.

### Room for the database and agent services

These are constraints to settle before sizing anything:

- 1 GB with a 650 MB API limit is very unlikely to hold a database and an agent
  as well. **[assumed]**
- The free Ampere shape is ARM64, while the release tooling accepts only
  `linux/amd64`. **[repo]** Using it needs multi-architecture publishing and a
  validator change.
- A database needs a persistent volume, backups and a restore drill. Prefer a
  separate block volume, protected from destroy, over the boot volume.
- The authentication branch (`origin/hw3-authencation`) adds SQLAlchemy, Fernet
  encryption keys, a session secret and OAuth redirect URIs. **[repo]** Its
  dependencies are in `requirements.txt` but not `requirements-runtime.txt`, so
  Stage 1F must reconcile them.
- Google does not accept a raw IP address as a web redirect URI host
  (localhost excepted). **[source]**, from a summary of a truncated page. Real
  user sign-in therefore likely needs a **domain name**, which also changes the
  Nginx and certificate setup.
- Keep the database and agent ports private. Only 80 and 443 (and restricted 22)
  should be reachable.

## 7. Production adoption plan

Importing and applying are **not authorized** in this phase.

### Preparation

1. Complete both inventories and agree who owns each resource.
2. With approval, take a manual boot volume backup, and save the host
   configuration and secrets to an encrypted location outside the repository.
3. Create the state bucket with versioning (approval needed).
4. Freeze console changes and deployments for the adoption window.

### Matching and sequencing

Add `import` blocks one group at a time, in this order, and review each plan:
VCN → gateway and route table → security rules → subnet → public IP → instance →
backup assignment. Draft resources with
`terraform plan -generate-config-out=…`, then edit them by hand and compare each
attribute with the console. Fix the **configuration** until it matches; never
change the cloud to match the configuration.

### Protections on the production instance

```hcl
lifecycle {
  prevent_destroy = true
  ignore_changes  = [source_details, metadata]
}
```

These matter for specific reasons:

- The provider treats a changed `source_details.source_id` on a Linux image as
  **updatable**: it replaces the boot volume in place. **[source]** The plan
  would say "update", `prevent_destroy` would not stop it, and `.env`, the
  certificate and release state would be lost.
- `shape` and `state` are also updatable and would interrupt service. **[source]**
- `metadata` holds SSH keys and `user_data`. The provider marks it updatable
  **[source]**; the OCI API may reject changes to those two keys **[assumed]**.
- `prevent_destroy` does **not** apply once the resource block is removed from
  the configuration; Terraform then destroys the object. **[source]** Use a
  `removed` block with `destroy = false`, or `terraform state rm`.
- Default security lists and route tables are adopted by a different resource
  type. Whether first management replaces existing rules was not established
  from the pages read. Verify this in the disposable environment before writing
  the production block.

### Plan review and acceptance

A production plan is acceptable only if it reads
`N to import, 0 to add, 0 to change, 0 to destroy`.

`check_plan.py` reads `terraform show -json` for the saved plan and fails unless
every `resource_changes[].change.actions` is `["no-op"]`. This rejects create,
update, delete, replace and forget, including in-place updates. A second person
reviews the plan text. Apply only the reviewed saved plan, after explicit
approval.

### State backup and recovery

Bucket versioning stays on. Run `terraform state pull` to an encrypted local
copy before every state-changing command. A bad import is undone with
`terraform state rm`, which leaves the cloud object alone. After adoption, a
fresh `terraform plan` must report no changes, and the public checks in section 3
must give the same results as before.

## 8. Disposable environment strategy

| Concern | Approach |
| --- | --- |
| Isolation | Own compartment if an administrator can provide one; otherwise strict tags. Own VCN with a non-overlapping CIDR, own state key, own SSH keys |
| Credentials | None from production. `CALENDAR_IMPL=fake`, `TRACKER_IMPL=fake`, synthetic Dropbox values for deployment exercises |
| Storage routes | The application has no in-memory storage outside tests, so exercising them needs a **separate** Dropbox test app |
| Registry | Separate read-only GHCR token |
| TLS | Self-signed with an explicit CA bundle for exercises. A trusted IP certificate waits until issuance is validated and documented |
| Access | SSH limited to named CIDRs; one key per teammate; removed afterwards |
| GitHub | The Milestone 2 workflow is bound to the production environment and paths. Drive disposable deployments from an operator machine until a separate environment is designed |
| Lifetime | `expires_on` tag; destroy the same day by default |

| Exercise | What it needs |
| --- | --- |
| Deployment and rollback | A published digest, or the local demo path adapted for a remote registry |
| Failure drills | Stop the container, fill the disk, break Nginx, use an expired certificate, block the registry |
| Teammate-led investigation | A planted fault and read access to logs, without production data |
| Database backup and recovery | Synthetic data; restore into a second environment. Waits for the database |
| Load testing | Only against fakes or a test account, never production or other teams' services. E2.1.Micro internet bandwidth is capped at 50 Mbps [source] |

**Teardown is complete** when `terraform destroy` succeeds, the state is empty, a
console search by the `environment` tag finds no instance, volume, backup, public
IP or VCN, and the test credentials are revoked.

## 9. Cost inventory

**Verified actual spend: none.** No billing data was available. All figures
below are list prices or estimates in USD.

### Free allowances [source]

| Resource | Allowance (home region only) |
| --- | --- |
| E2.1.Micro | Up to two instances, 1/8 OCPU burstable, 1 GB |
| Ampere A1 | Documentation: 1,500 OCPU-hours and 9,000 GB-hours a month (2 OCPU, 12 GB). The price list still shows 3,000 and 18,000. **Plan on the lower figure** |
| Boot plus block volume | 200 GB total |
| Volume backups | 5 in total |
| Outbound transfer | 10 TB a month |
| VCNs | 2 for unpaid Free Tier tenancies |
| Object Storage | 20 GB combined when Free Tier only; paid or trial accounts have different allowances |

### List prices beyond them [source]

| Item | Price |
| --- | --- |
| Block or boot volume | 0.0255 per GB-month plus 0.0017 per performance unit per GB-month (0.0425 at 10 units) |
| Outbound transfer, North America | 0.0085 per GB over 10 TB |
| E4 flex | 0.025 per OCPU-hour, 0.0015 per GB-hour |
| E5 flex | 0.030 per OCPU-hour, 0.002 per GB-hour |
| Ampere A1 | 0.01 per OCPU-hour, 0.0015 per GB-hour |
| Object Storage | 0.0255 per GB-month beyond the first 10 GB |

### Drivers

| Driver | Status |
| --- | --- |
| Production compute | Free **if** the shape is as recorded and in the home region. Both unverified |
| Boot volume | Size unknown. Within 200 GB if it is the only volume |
| Public IP | No public-IP line was found in the price list data, and the free-tier page states no account-wide allowance. **Unknown** |
| Network transfer, backups | Usage unknown |
| Terraform state | Estimated negligible |
| Database volume (future) | Estimate: 50 GB is about 2.13 a month if it falls outside the free 200 GB |
| Larger x86 VM (future) | Estimate at 730 hours: E4 1 OCPU/4 GB about 22.63; 1 OCPU/8 GB about 27.01, before storage |
| Disposable environment | Free on a spare E2.1.Micro. On E4 1 OCPU/8 GB: about 0.30 per 8 hours, 0.89 per day, 27 if forgotten for a month |
| GitHub Actions and GHCR | Depends on repository visibility and plan. Unknown |
| Dropbox, Google, Trello | Test accounts; limits not reviewed |
| LLM usage for the agent | Not designed yet. Unknown, and possibly the largest item |

Set a budget alert before creating anything (an approved change).

## 10. Ownership

These are proposals for the team to confirm. The repository records only that
Yashwanth handles the VM and deploy tag, and Annie the Compose file and
documentation (`DESIGN.md` section 9). The other assignments are suggestions.

| Asset | Proposed owner | Backup owner |
| --- | --- | --- |
| Tenancy, billing, IAM | **Unassigned** | **Unassigned** |
| Production VM, network, address | Yashwanth | **Unassigned** |
| Certificate renewal | Yashwanth | **Unassigned** |
| Gateway logins | Yashwanth | **Unassigned** |
| Compose and operations documents | Annie | **Unassigned** |
| Terraform state and plan approval | Yashwanth writes; a second person approves | **Unassigned** |
| Disposable environments | Whoever creates one, including its teardown | |
| Provider test accounts and tokens | **Unassigned** | **Unassigned** |

## 11. Phase 2B

### Decisions needed first

1. Whose tenancy is this, what type of account, and is it shared?
2. May a separate compartment and a state bucket be created?
3. Is the public IP reserved? If not, how much risk to the address is acceptable?
4. Stay on x86, or take on ARM64 publishing for the free Ampere shape?
5. Will there be a domain name?
6. Who approves plans?

### Scope

1. Fill in sections 3 and 10 from the console and host script.
2. Write the modules, bootstrap, both environments and `check_plan.py`, with tests.
3. Validate offline (`fmt`, `validate`).
4. With authorization, create, exercise and destroy a disposable environment.
5. Produce a production import **plan** and review it. Importing needs a separate
   approval.

Out of scope: database, agent, authentication, workflow changes, production
resizing.

### Acceptance criteria

- [ ] Both inventories recorded; every resource has an ownership class and owner.
- [ ] `terraform fmt -check` and `validate` pass for both environments.
- [ ] Lock file committed; no state, plan, `tfvars`, OCID or secret in Git, with
      a test that fails if one appears.
- [ ] Disposable environment built from nothing with no console edits; health and
      gateway checks pass; one deployment and one rollback exercised.
- [ ] A second plan on it shows no changes.
- [ ] Destroy leaves nothing tagged for that environment; duration and cost recorded.
- [ ] A second teammate can repeat it from `infra/terraform/README.md`.
- [ ] `check_plan.py` fails on sample plans containing create, in-place update,
      delete, replace and forget.
- [ ] Production plan shows imports only, reviewed by a second person.
- [ ] Production public checks unchanged; no production apply, import or destroy
      without explicit approval.

## Appendix: read-only host inventory script

Run it yourself, then review the output before sharing it. It reads names,
versions, permissions and counts. It does not print values from `.env`,
tokens, password hashes, keys or container environments. Replace `<user>`:

```sh
ssh <user>@129.80.227.209 'bash -s' < host-inventory.sh > host-inventory.txt
```

```bash
# host-inventory.sh: read-only
say() { printf '\n== %s\n' "$*"; }
imds() { curl -s -m 3 -H 'Authorization: Bearer Oracle' "http://169.254.169.254/opc/v2/instance/$1"; echo; }

say os; grep PRETTY_NAME /etc/os-release; uname -rm; uptime -p; timedatectl show -p Timezone
say resources; nproc; free -h; swapon --show; df -h /; lsblk -o NAME,SIZE,TYPE,MOUNTPOINT
say oci-metadata; for f in canonicalRegionName availabilityDomain shape shapeConfig/ocpus shapeConfig/memoryInGBs; do printf '%s: ' "$f"; imds "$f"; done
printf 'legacy v1 metadata HTTP status: '; curl -s -m 3 -o /dev/null -w '%{http_code}\n' http://169.254.169.254/opc/v1/instance/shape
say versions; python3 --version; git --version; nginx -v 2>&1; sudo -n docker version --format '{{.Server.Version}}'; sudo -n docker compose version
printf 'compose supports --no-env-resolution (count): '; sudo -n docker compose config --help | grep -c no-env-resolution
say containers; sudo -n docker ps -a --format '{{.Names}} | {{.Image}} | {{.Status}} | {{.Ports}}'
sudo -n docker inspect -f 'restart={{.HostConfig.RestartPolicy.Name}} memory={{.HostConfig.Memory}} user={{.Config.User}} log={{.HostConfig.LogConfig.Type}} project={{index .Config.Labels "com.docker.compose.project"}}' document-storage-api
sudo -n docker system df; sudo -n docker images --format '{{.Repository}}:{{.Tag}} {{.Size}}'
say listeners; sudo -n ss -ltnp
say firewall; sudo -n iptables -S INPUT; ls -l /etc/iptables/ 2>/dev/null
say ssh; sudo -n sshd -T | grep -E '^(port|permitrootlogin|passwordauthentication|pubkeyauthentication|kbdinteractiveauthentication) '
printf 'authorized key lines: '; grep -c . ~/.ssh/authorized_keys
say sudo; sudo -n -l
say services; systemctl list-units --type=service --state=running --no-legend | awk '{print $1}'
systemctl list-timers --no-legend | awk '{print $(NF-1), $NF}'; systemctl is-enabled docker nginx cron unattended-upgrades
say checkout; git -C ~/sandbox rev-parse HEAD; git -C ~/sandbox branch --show-current
printf 'changed tracked files: '; git -C ~/sandbox status --porcelain --untracked-files=no | wc -l
ls -ld ~/sandbox/.release-state ~/.document-storage-m2 2>/dev/null
say secret-permissions
sudo -n find "$HOME/sandbox/.env" "$HOME/sandbox/secrets" /etc/nginx/.htpasswd -maxdepth 1 -printf '%M %U:%G %p\n'
printf 'gateway login count: '; sudo -n grep -c . /etc/nginx/.htpasswd
say env-names; grep -oE '^(export )?[A-Za-z_][A-Za-z0-9_]*=' ~/sandbox/.env | tr -d '='
printf 'lines with an inline comment: '; grep -cE '^[A-Za-z_][A-Za-z0-9_]*=.*[[:space:]]#' ~/sandbox/.env
printf 'lines containing a dollar sign: '; grep -cE '^[A-Za-z_][A-Za-z0-9_]*=.*[$]' ~/sandbox/.env
say installed-config-checksums
sha256sum /etc/nginx/sites-available/document-storage.conf /etc/cron.d/docstore-certbot /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh
ls -l /etc/nginx/sites-enabled/
say certificate; sudo -n openssl x509 -in /etc/letsencrypt/live/docstore-ip/fullchain.pem -noout -issuer -dates
sudo -n /opt/certbot/bin/certbot --version; ls -l /etc/cron.d/*certbot*; sudo -n tail -n 15 /var/log/letsencrypt/letsencrypt.log
say logs; sudo -n du -sh /var/log/nginx /var/log/letsencrypt /var/lib/docker/containers; ls /etc/logrotate.d/
```

Compare the three checksums with `sha256sum` of the files under `infra/` at the
deployed commit (LF line endings).

## Sources

Read on 2026-11-30.

- Oracle Always Free resources: <https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm>
- Oracle public IP ranges (updated 2026-11-26): <https://docs.oracle.com/en-us/iaas/tools/public_ip_ranges.json>
- Oracle price list data (updated 2026-11-02): <https://apexapps.oracle.com/pls/apex/cetools/api/v1/products/?currencyCode=USD>
- Terraform releases: <https://github.com/hashicorp/terraform/releases/latest>
- OCI provider releases: <https://github.com/oracle/terraform-provider-oci/releases/latest>
- `oci` backend: <https://developer.hashicorp.com/terraform/language/backend/oci>
- Lifecycle rules: <https://developer.hashicorp.com/terraform/language/meta-arguments/lifecycle>
- `oci_core_instance`: <https://github.com/oracle/terraform-provider-oci/blob/master/website/docs/r/core_instance.html.markdown>
- Certbot renewal rule: <https://eff-certbot.readthedocs.io/en/stable/using.html>
- Let's Encrypt profiles: <https://letsencrypt.org/docs/profiles/>
- Google redirect URI rules: <https://developers.google.com/identity/protocols/oauth2/web-server>
