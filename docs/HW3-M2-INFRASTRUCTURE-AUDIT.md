# HW3 Milestone 2: infrastructure audit (Phase 2A, updated through Phase 2C)

Audit date: 2026-11-30. Branch: `yashwanth-hw3-m2-release`.

Nothing in OCI or on the VM was created, changed, imported or destroyed. No SSH
session and no OCI API call was made from this workstation. In Phase 2A the only
contact with production was a handful of unauthenticated requests to its public
address. In Phase 2B the owner supplied a verified inventory, which replaces the
earlier unknowns; the Terraform that came out of it is described in
[HW3-M2-TERRAFORM.md](HW3-M2-TERRAFORM.md).

**Update, 2026-12-01:** Phase 2C is technically completed. Six resources are in
Terraform state, with nothing added, changed or destroyed
([results and limits](HW3-M2-TERRAFORM.md#production-adoption-phase-2c6)). The
paragraph above describes the audit itself, not the later adoption.

## How to read the evidence tags

| Tag | Meaning |
| --- | --- |
| **[owner]** | Verified and supplied by the owner on 2026-11-30; not re-checked from this workstation |
| **[live]** | Observed from outside on 2026-11-30 |
| **[repo]** | Read from files in this repository. Shows intent or a recorded observation, not today's state |
| **[source]** | From a vendor page or file read on 2026-11-30 ([sources](#sources)) |
| **[assumed]** | Inference or general product knowledge that was not checked |
| **[unknown]** | Not yet retrieved |

## Summary

1. **Time-sensitive:** the production TLS certificate expires **2026-12-05
   08:19 UTC** and is valid for only 160 hours. **[live] [owner]** By Certbot's
   half-lifetime rule it should be renewed from about 2026-12-02 00:20 UTC
   **[source]**. **Automatic renewal is still unverified.** Check it on
   December 2.
2. Production was made by hand. Its network and instance were adopted into
   Terraform state on 2026-12-01; the host is not managed by Terraform. **[repo]**
3. The public IP is **ephemeral**: it is lost if the instance is replaced.
   **[owner]**
4. The boot volume has **no backup policy**. **[owner]** One manual full backup
   was made before the adoption.
5. Expenditure to date is reported as **$0**, on a Free Tier account. **[owner]**
6. A new host can now be bootstrapped from the repository, but TLS issuance,
   secrets and the first deployment are still manual and not yet exercised.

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

This table is the Phase 2A baseline, before the Terraform was written.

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
  and `docs/HW3-M1-EVIDENCE.md` section 5d is `PENDING`. It is deployed: the VM
  is at `483e58c` **[owner]** and the public service behaves as that revision
  **[live]**. Those documents have not been updated.
- Stages 1A to 1C are implemented on this branch. 1D and 1E are covered only in
  part, by local tests and demonstrations (see
  [section 12](#12-stage-1-status)).
- This branch has no remote counterpart, so the Milestone 2 release tooling on it
  is not pushed.
- **Upstream has been inspected.** `cf35e09` on `hw3-milestone2` adds local
  authentication (PR #59) and the workflow API and database models (PR #61). The
  branch has since moved to `da834a0`, which adds the agent service (PR #62) and
  observability (PR #63); that was inspected too. The repository table above
  predates these merges. Results are in
  [HW3-M2-INTEGRATION.md](HW3-M2-INTEGRATION.md).

## 3. Infrastructure inventory

OCIDs are deliberately not recorded here. They are kept in ignored local files.

### Compute and storage [owner]

| Item | Value |
| --- | --- |
| Instance | `document-storage-api`, on-demand |
| Placement | `us-ashburn-1`, availability domain 2, fault domain 1, root compartment |
| Shape | `VM.Standard.E2.1.Micro`: 1 OCPU, 2 logical CPUs, 1 GB, `linux/amd64`; cannot be resized |
| Operating system | Ubuntu 24.04.5 LTS from image `Canonical-Ubuntu-24.04-2026.10.27-0` |
| Launch | Paravirtualized, UEFI_64, in-transit encryption on; Secure Boot, Measured Boot, TPM off |
| Instance metadata | Version 2 only |
| Boot volume | 50 GB, Balanced (10 VPUs/GB, 3000 IOPS, 24 MB/s), Oracle-managed key |
| Boot volume protection | No scheduled backup policy, no cross-region replication, no volume group, auto-tuning off |

### Network [owner]

| Item | Value |
| --- | --- |
| VCN | `document-storage-vcn`, `10.0.0.0/16`, DNS label `docstorage`, no confirmed IPv6 |
| Subnet | `document-storage-public`, `10.0.1.0/24`, regional, public, DNS label `documentstorage`, default DHCP options |
| Internet gateway | `document-storage-igw`, available |
| Route table | The VCN default table: `0.0.0.0/0` to the gateway |
| Ingress (stateful) | TCP 22, 80, 443 from `0.0.0.0/0`; ICMP type 3 code 4 from `0.0.0.0/0`; ICMP type 3 from `10.0.0.0/16` |
| Egress (stateful) | Everything to `0.0.0.0/0` |
| Absent | NSGs, NAT gateway, service gateway, DRG, local peering |
| VNIC | `document-storage-api`, private address recorded locally, private DNS on, hostname `document-storage-api` |
| Public IP | `129.80.227.209`, **ephemeral** (also answers [live]) |

### Host [owner]

| Item | Value |
| --- | --- |
| Memory and disk | 952 MiB usable RAM, 2 GiB swap, about 40 GiB free on root |
| Software | Docker 29.9.3, Compose 5.7.1 (supports `config --no-env-resolution --format json`), Nginx 1.24.0 |
| Application | Compose project `sandbox`, service `api`, container `document-storage-api`, `127.0.0.1:8000` |
| Deployment directory | `/home/ubuntu/sandbox` at `483e58c`; Docker data in `/var/lib/docker` |
| Firewall | IPv4 allows SSH, HTTP, HTTPS; rejects other unsolicited input |
| Services | Cron and NTP active; `sudo docker ps` works without a password |
| Certificate | Renewal hook present; expires 2026-12-05 08:19:29 UTC |

### Public behaviour, 2026-11-30 16:39 UTC [live]

| Check | Result |
| --- | --- |
| `GET /` and `GET /health` over HTTPS | 200 |
| `HEAD /health/provider` without login | 401, realm `Document Storage API` |
| `http://…/health` | 301 to HTTPS |
| Port 8000 | Connection timed out from this network |
| Server header | `nginx/1.24.0 (Ubuntu)` |
| TLS | 1.3 negotiated, chain verifies |
| Certificate | Let's Encrypt (issuer `YE2`), SAN is the IP address, from 2026-11-28 16:19 UTC |

### Still unknown

- Tenancy OCID (the root compartment's ID).
- Security list display name, and whether it is the VCN default list.
- VNIC OCID; existing resource tags; manual boot volume backups. (These, the
  tenancy OCID, the security list and network use were
  [established in Phase 2C](HW3-M2-TERRAFORM.md#live-inventory-reconciliation-phase-2c4).)
- Whether the network resources are used only by this application.
- Remaining Free Tier quotas and what else is in the tenancy.
- Descriptions on the existing rules.
- Cron file contents, SSH daemon settings, secret file permissions and log sizes
  on the host. The [script below](#appendix-read-only-host-inventory-script)
  reads them.

## 4. Security and reliability gaps

### Security

| Gap | Evidence |
| --- | --- |
| The API has no caller authentication; one Basic-auth gate gives every login full access, with no rate limit | [repo] |
| SSH is open to `0.0.0.0/0` ([follow-up](#ssh-exposure-security-hardening-follow-up)) | [owner]; OCI inventory 2026-12-01 |
| The deploy user needs passwordless `sudo docker`, which amounts to root | [repo]; actual sudoers [unknown] |
| GitHub holds a long-lived deploy key | [repo] |
| Credentials are plain files on one disk with no documented rotation or backup | [repo] |
| Containers may reach the instance metadata service (version 2 only, so a header is needed) | [assumed] |
| No documented OS patching | [repo] |
| The server header discloses the Nginx version | [live] |

### Reliability

| Gap | Evidence |
| --- | --- |
| 160-hour certificate, renewal by one cron line, no expiry alert | [live], [repo] |
| No monitoring, metrics or alerting | [repo] |
| One VM, one container, no failover | [repo] |
| No scheduled backup. One manual boot volume backup and one encrypted copy of the host's secrets and gateway files exist from 2026-12-01; neither restore has been tried | [owner], [repo]; [adoption record](HW3-M2-TERRAFORM.md#production-adoption-phase-2c6) |
| Release state lives inside the git checkout, so `git clean -fdx` or VM loss removes the rollback record | [repo] |
| No Docker log rotation and no image cleanup, so the disk can fill | [repo] |
| The operational workflow builds on a 1 GB VM that is also serving | [repo] |
| The public IP is ephemeral: replacing the VM loses the address, certificate, `OCI_HOST` and every published URL | [owner] |
| Oracle may reclaim idle Always Free instances: over 7 days, 95th-percentile CPU under 20% and network under 20% (memory applies to A1 only) | [source]; whether this tenancy is exposed [unknown] |
| The Milestone 1 workflow ignores Milestone 2 release state and can bypass it | [repo] |
| Milestone 2 blocks deployment after any runtime or Compose change, with no re-baseline operation | [repo] |

### SSH exposure: security hardening follow-up

**Open.** Raised by Dayana20 in
[review of pull request #68](https://github.com/Dayana20/sandbox/pull/68#pullrequestreview-6124730449).
Yashu2903
[replied](https://github.com/Dayana20/sandbox/pull/68#issuecomment-7300357511)
that it will be handled separately after adoption. The adoption kept the rule as
it was.

- **Seen:** the security list allows TCP 22 from `0.0.0.0/0`.
- **Not checked:** whether the SSH daemon refuses passwords and root login, which
  keys are authorized, and whether failed logins are limited.
- **Constraint:** both deployment workflows connect over SSH from GitHub-hosted
  runners, whose addresses are not fixed. Limiting the source range without
  changing how deployment reaches the VM would break deployment.
- **First step, no change:** read the SSH settings with the
  [host inventory script](#appendix-read-only-host-inventory-script) and review
  the authorized keys.
- **Options to decide between:** a self-hosted runner, a bastion or VPN, or a
  rule the workflow opens only while it deploys. None is evaluated.
- **Before changing the rule:** confirm a second way into the VM. The security
  list is now in Terraform, so make the change as a reviewed configuration change,
  not in the console. The plan checker refuses every change, so the review has to
  cover that plan explicitly.

## 5. to 7. Terraform ownership, architecture and adoption

Phase 2B implemented these. The current versions are:

- ownership, variables, safety controls and acceptance criteria:
  [HW3-M2-TERRAFORM.md](HW3-M2-TERRAFORM.md);
- layout, import mapping and the adoption checklist:
  [infra/terraform/README.md](../infra/terraform/README.md).

Where the Phase 2A plan was wrong or has changed:

| Phase 2A said | Now |
| --- | --- |
| Instance `metadata` is updatable | The provider's source forces **replacement** when `ssh_authorized_keys` or `user_data` change. Production does not declare `metadata` |
| Protect with `ignore_changes = [source_details, metadata]` | Only `source_details[0].source_id` is ignored, with a postcondition that fails on a mismatch |
| State in the native `oci` backend | Local encrypted state, separate per environment; no new bucket |
| Describe the VNIC and public IP | The VNIC is not declared: writing the true value of `assign_private_dns_record` after an import would replace the instance |
| Default security list behaviour unestablished | Import records the default resource's ID (provider source). An un-imported "create" would overwrite live rules |

### Room for the database and agent services

These are constraints to settle before sizing anything:

- 1 GB with a 650 MB API limit is very unlikely to hold a database and an agent
  as well. **[assumed]**
- The free Ampere shape is ARM64, while the release tooling accepts only
  `linux/amd64`. **[repo]** Using it needs multi-architecture publishing and a
  validator change.
- A database needs a persistent volume, backups and a restore drill. Prefer a
  separate block volume, protected from destroy, over the boot volume.
- The merged authentication and database work adds database settings, a token
  encryption key, a session secret and OAuth redirect URIs. Its dependencies are
  in `requirements.txt` but not `requirements-runtime.txt`, so the release image
  does not start with them (**reproduced**; see
  [HW3-M2-INTEGRATION.md](HW3-M2-INTEGRATION.md)).
- Google does not accept a raw IP address as a web redirect URI host
  (localhost excepted). **[source]**, from a summary of a truncated page. Real
  user sign-in therefore likely needs a **domain name**, which also changes the
  Nginx and certificate setup.
- Keep the database and agent ports private. Only 80 and 443 (and restricted 22)
  should be reachable.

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

**Reported expenditure to date: $0**, on a Free Tier account **[owner]**. No
billing data was seen from this workstation. All other figures below are list
prices or estimates in USD.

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
| Production compute | One E2.1.Micro; reported cost $0 [owner] |
| Boot volume | 50 GB [owner]. Within 200 GB if it is the only volume (other volumes unknown) |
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

## 11. Status after Phase 2B

Terraform, bootstrap, the plan checker, tests and a validation workflow were
written and validated offline in Phase 2B.

**After Phase 2C (2026-12-01):** production's six network and compute resources
are in Terraform state. Results and open follow-ups are in
[HW3-M2-TERRAFORM.md](HW3-M2-TERRAFORM.md#production-adoption-phase-2c6). The
certificate renewal is still unverified and the notification subscription still
pending ([follow-ups](HW3-M2-TERRAFORM.md#operational-follow-ups)).

| Phase | Status on 2026-12-01 |
| --- | --- |
| 2A: audit | Complete |
| 2B: Terraform implementation | Complete |
| 2C: production adoption | Technically complete |
| 2D: disposable environment | **Complete.** Provisioned and verified; kept until 2026-12-08 ([record](HW3-M2-DISPOSABLE-RUNBOOK.md#live-record-2026-12-01)) |

Open decisions: who approves plans; whether a separate compartment can be
provided; x86 or ARM64 for the later services; whether there will be a domain.

## 12. Stage 1 status

Roadmap as clarified by the owner on 2026-11-30.

| Stage | Status | Evidence in the repository | Still pending |
| --- | --- | --- | --- |
| 1A: immutable image building and GHCR publishing | Implemented and tested locally. **Nothing published** | `publish-image.yml`, partner provenance check, pinned `Dockerfile`; `test_publish_image_workflow.py` (26); local build and smoke test; `ef72cf9` | `ghcr-publishing` environment, branch protection, first publication |
| 1B: digest-based deployment | Implemented and tested locally | `deploy-image-oci.yml`, `compose.production.yaml`, `deploy_release.py`, manifest validation; `test_release_manifest.py` (20), `test_digest_deployment.py` (34), `test_deploy_image_workflow.py` (29); `2c3175a` | Deployment environment, read-only GHCR identity, first real deployment |
| 1C: release tracking and automated rollback | Implemented and tested locally | Durable release state (`2c3175a`), rollback and interrupted-run recovery (`acfe838`); `test_rollback_reliability.py` (138) | First real run |
| 1D: controlled deployment and rollback testing | **Partly covered, locally only** | `tests/stack/host/run.sh`: releases and rollbacks of the API and agent against a local registry on a capped host. On the disposable OCI VM, 2026-12-01: one [manual rehearsal release](HW3-M2-DISPOSABLE-RUNBOOK.md#rehearsal-record-2026-12-01), deployed, checked from outside and finalized | Rollback on the VM; a published image; the protected workflow, which no demonstration exercised |
| 1E: disposable environment recovery demonstration | **Partly covered** | Recovery with disposable containers and the registry stopped: `docs/evidence/stage1c-local-recovery.json`. A disposable cloud environment was provisioned and verified on 2026-12-01 (Phase 2D) and now runs a rehearsal release; data survived restarts there, but no recovery exercise has run on it | Rollback, backup, restore and failure evidence from that environment |
| 1F: final integration into `hw3-milestone2` and production deployment | **Integrated and verified locally** on this branch, 2026-12-01. Not merged into `hw3-milestone2` or published; deployed only to the disposable VM by hand | [HW3-M2-INTEGRATION.md](HW3-M2-INTEGRATION.md): multi-service release, migration gate, re-baselining, capped-host rehearsal | Review and merge; production sign-in; environments, registration, publication; disposable then production deployment |

Image signing and attestation are out of scope.

- No release step has run against GitHub or GHCR, or against production. The
  release script has run on the disposable VM, by manual rehearsal.
- `hw3-milestone2` remains the shared integration and release branch.
- **Order of work:** official cloud evidence for 1D and 1E needs a published image.
  `publish-image.yml` publishes only the live tip of `hw3-milestone2`, and a
  manually dispatched workflow must also exist on the default branch. That is
  `main`, whose only workflow is CI and which the team treats as frozen. So some
  integration has to happen before 1D and 1E can finish, and the owner has to
  decide how the workflow gets registered.
- `deploy-image-oci.yml` is bound to the production environment. On a disposable
  host the release script is run directly, which does not exercise that workflow.
- Until re-baselining exists, a change to a runtime value or to
  `compose.production.yaml` blocks later digest deployments. Adding the database
  and agent will be such a change.

### Pending Stage 1F work: integration blockers

Identified 2026-11-30. This is the list as identified; most were resolved in
Stage 1F, and the current status of each is in
[HW3-M2-INTEGRATION.md](HW3-M2-INTEGRATION.md).

| ID | Pending blocker |
| --- | --- |
| B1 | Textual conflicts in `ci.yml` and `requirements.txt` |
| B2, B3 | Release image does not build; with that fixed, the app does not start |
| B4 | `alembic` not on `PATH` in the release image |
| B5 | Health checks pass without a usable database |
| B6, B7, B8 | No production sign-in; gateway clears `Authorization`; development sign-in not refused when `ENV` is unset |
| B9, B10 | Released API cannot reach the database; release tooling manages one service |
| B11, B12 | No re-baselining; no schema version, backup or migrate step |
| B13 | Release workflows not registered and environments not protected |
| B14, B15 | Agent database access undecided; memory limits exceed the VM |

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
