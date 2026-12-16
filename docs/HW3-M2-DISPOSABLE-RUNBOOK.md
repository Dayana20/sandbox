# Disposable environment runbook (Phase 2D): provision, verify, destroy

**Status, 2026-12-01.** `dsa-m2-lab` is provisioned, verified and running
([record](#live-record-2026-12-01)), with a
[manual rehearsal release](#rehearsal-record-2026-12-01) of the API, agent and
database on it. **Destroy it by 2026-12-08.**

**Phase 2 capacity testing is complete** ([report](HW3-M2-CAPACITY.md)): the release was
loaded and overloaded on this host, restored and re-verified, and the operator
confirmed `-Action verify -State deployed` and `-Action destroy-plan`
([record](evidence/capacity/operator-verification.json)). The VM still exists and
the teardown has **not** been run.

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

# Repeat the verification at any time. The state is named, never guessed:
powershell -NoProfile -ExecutionPolicy Bypass -File $d -Action verify                    # a new, empty VM (what apply checks)
powershell -NoProfile -ExecutionPolicy Bypass -File $d -Action verify -State deployed    # the VM with a release on it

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
| Host, over SSH (`bootstrap`) | cloud-init done, versions, Docker runs a container, services, Nginx configuration, swap, memory, disk, firewall, directories, no `.env`, SSH passwords off |
| Outside | SSH answers; 80, 443 and 8000 do not; production `/health` is 200 with `status: ok` over verified TLS |

The SSH host key is accepted on first use.

### Two states: bootstrap and deployed

`verify-host` judges the host against one of two states, chosen with `-State`
(default `bootstrap`; `apply` always uses it). It is never detected, so a deployed
host cannot pass as an empty one, and an empty one cannot pass as deployed.

| | `bootstrap` (a new VM) | `deployed` (a release on it) |
| --- | --- | --- |
| Shared | cloud-init, versions, services, Nginx configuration, certbot, swap, memory, disk, firewall for 80 and 443 and none for 8000, directories, SSH passwords off | the same |
| Containers | none running; Docker runs `hello-world` once | exactly `document-storage-api`, `-agent` and `-db`; each running and healthy, never restarted or killed for memory, with its user, memory and process limit, `unless-stopped`, published only where intended (API and agent on `127.0.0.1`, the database on nothing), on the internal backend network, with no Docker socket and no test directory mounted. Docker uses the classic image store. Nothing is started, stopped or run |
| Release | | the host's known-good record equals its current record and names a successful rehearsal; its commit, image ID and registry digest equal those of the **release evidence file** (`-ReleaseEvidence`, default `docs/evidence/phase1-disposable-deployment.json`); the API and agent run that image; the image was built from that commit; the checkout is at it |
| Configuration | no `.env` | production mode and session sign-in; every local-only sign-in switch off; the calendar, issue tracker and model are the controlled implementations; the three environment files and the gateway password are readable only by the deploy user; the login file is `root:www-data 640`; the TLS key `root:600` (modes, never contents) |
| Listeners | SSH listens; 80, 443 and 8000 do not | SSH, 80 and 443 on every address; 8000 and 8001 on loopback only; nothing else but rpcbind and the resolver; no firewall rule for 8000, 8001, 5432 or 5000 |
| Gateway | | Nginx loads a login file, the 151m upload limit and only the two loopback upstreams; the certificate is valid for another day; the API reports `schema: current` and the agent reports ready |
| From outside | SSH answers; 80, 443 and 8000 do not | SSH, 80 and 443 answer; 8000, 8001, 5432, 5000 and 111 do not; TLS verifies against **the certificate the host published** (signature, validity, the address it names, TLS 1.2 or newer), `GET /health` is 200, `/health/provider` and `/agent/health` are 401 without a login, `http` redirects with 301, a body announced as 151 MiB + 1 byte gets 413 |
| Production | `/health` is 200 over verified TLS | the same |

Each value the deployed judge reads must be *printed* by the host; an absent
value fails, so a silent script cannot pass an empty list of mounts. The
deployed record is kept in `checks.json` as its own section, next to the
bootstrap one, and in `evidence.json`.

The gateway's certificate on a disposable host is a test certificate, so it is
verified against itself and nothing else (`pinned_tls.py`): never `verify=False`
and never the operating system's store. An empty or malformed certificate
is refused, because Python would otherwise fall back to that store.

`evidence.json` is a summary without identifiers, addresses or keys. It is the
only file meant for the repository.

## Deploying the application by hand

A rehearsal, not a release: no GHCR, no workflow. The VM must hold only
synthetic values. Docker needs `sudo`, as on production. If your address has
changed, SSH stops working: the plan guard accepts creation and teardown only.

1. **Image store, once per new host.** Ubuntu hosts built by this tooling start
   with Docker's containerd image store, where an image's ID is not its
   configuration digest, so the release script refuses every release. Switch to
   the classic store before any image is loaded: add
   `"features": {"containerd-snapshotter": false}` to `/etc/docker/daemon.json`,
   check it with `sudo dockerd --validate --config-file /etc/docker/daemon.json`,
   and `sudo systemctl restart docker`. `sudo docker info -f '{{.Driver}} {{.DriverStatus}}'`
   must not mention `io.containerd.snapshotter`.
2. **Checkout.** `~/sandbox` already holds `secrets/` and `.release-state/`, so
   use `git init` there, fetch the release commit and check it out.
3. **Settings,** mode 600: `db.env` with new random passwords, `.env` with the
   `docstore_app` URL, `CALENDAR_IMPL=fake`, `TRACKER_IMPL=fake` and a synthetic
   Dropbox value, and `agent.env` with the `docstore_agent` URL
   ([example](../agent.env.example)). Never production's.
4. **Image.** Build from a clean export of a commit that CI passed, for
   `linux/amd64` with `--provenance=false` and the `org.opencontainers.image`
   `source`, `revision` and `created` labels. Run `publish-image.yml`'s smoke
   steps on it and keep their receipt (JSON with `image_id`, `git_commit_sha`,
   `result` and `executed_at`; `scripts/recovery/smoke.sh` writes one when `SMOKE_REPORT` is set).
   `docker save`, compress, record the SHA-256, copy, verify the
   checksum, `docker load`, and check the image ID is the one you tested.
5. **Temporary registry,** loopback only:
   `sudo docker run -d --name rehearsal-registry -p 127.0.0.1:5000:5000 -v rehearsal-registry:/var/lib/registry registry:2`,
   then `sudo docker push localhost:5000/rehearsal/document-storage:<tag>`.
6. **Rehearsal manifest,** written from what the host holds. The smoke result in it is read from the receipt;
   with no receipt, a receipt for another image or commit, or any result but `passed`, nothing is written:

   ```sh
   python3 -m scripts.rehearsal_manifest --reference <repository>@sha256:<digest> \
     --tested-image-id sha256:<id> --smoke-report <receipt.json>      --archive image.tar.gz --commit <sha> \
     --branch <branch> --out ~/rehearsal/evidence --docker-sudo
   ```

7. **Database:** `sudo scripts/release_data.sh <repository>@sha256:<digest>`.
8. **Release,** from `~/sandbox`:

   ```sh
   python3 -m scripts.deploy_release deploy --rehearsal \
     --manifest ~/rehearsal/evidence/release-manifest.json \
     --trusted-origin ~/rehearsal/evidence/trusted-origin.json \
     --compose-file compose.production.yaml --runtime-env "$HOME/sandbox/.env" \
     --agent-env "$HOME/sandbox/agent.env" --secrets-dir "$HOME/sandbox/secrets" \
     --state-dir "$HOME/sandbox/.release-state" \
     --authorized-image-repository localhost:5000/rehearsal/document-storage \
     --deployment-id <id> --docker-sudo --readiness-timeout 180 --command-timeout 300
   ```

9. **Gateway.** Put a test certificate and a password file in place
   ([Finish the host](../infra/terraform/README.md#finish-the-host-by-hand)), then
   `sudo DOCSTORE_SHARE="$HOME/sandbox/infra/nginx" docstore-enable-gateway <public-ip>`.
   The variable matters: the config installed at provisioning is older than the
   release and has no `/agent/` route.
10. **External checks,** from your machine, as
    `deploy-image-oci.yml` does them, with `curl --cacert`, never `-k`. Only
    then repeat step 8 with `finalize` instead of `deploy`, adding
    `--external-checks-source operator_manual` because you ran the checks (the option exists from PR #89; a host whose
    checkout is older, such as `d932d82`, refuses it, so leave it out there and note that the recorded value is not
    a statement about who ran the checks). The tool cannot see them: it records
    the source you state (`passed_by_operator_manual_checks`) and refuses `protected_workflow` together with
    `--rehearsal`. Only the deployment workflow's wrapper (`run_digest_deployment.sh`) states `protected_workflow`.

**Smoke tests** need a sign-in the release does not have. Stop Nginx, recreate
`api` and `agent` with `tests/stack/compose.verification.yaml` added (same image,
development sign-in, controlled providers, loopback only), and run
`sudo python3 tests/stack/verify.py`. Afterwards restore the release with
`deploy_release rebaseline --rehearsal --confirm <compatibility id>` and start
Nginx. Never leave the override running.

**For the next release or a rollback exercise:** `sudo docker start
rehearsal-registry`. A rehearsal release and an official one never replace or
roll back to each other; to move this host to an official release, remove the
two application containers and move `.release-state/` aside first.

## Rehearsal record, 2026-12-01

Sanitized evidence:
[`phase1-disposable-deployment.json`](evidence/phase1-disposable-deployment.json).

| | |
| --- | --- |
| Commit | `cb35988e4aac6bb6d59120b11bbe496a2496e424`, CI passed |
| Image ID (configuration digest) | `sha256:e291a0c82d65dd67eca564533c437dc2064e5a4c07cc4c0f2b8fe5a02f25790d` |
| Registry digest (temporary registry) | `sha256:042a9453253279b1dc44d670519fe31e576d768a2fed2613e8a15e0752a22b90` |
| Transferred archive | 100 MB, SHA-256 `4410aaa75eb4e0ca329a75734b8cd3e347ba887f0af91f911eae2881ae954943`; copy 24 s, load 50 s |
| Database | `release_data.sh`: migrations 0001 to 0006, health 5 of 5, 104 s including the PostgreSQL pull |
| Release | `rehearsal-1`: deployed and host-verified in 49 s, finalized. Known-good, first install, so there is no earlier release to roll back to yet |
| Gateway and network | 21 of 21 external checks, twice. 8000, 8001, 5000, 5432 and 111 closed from outside |
| End to end | 49 of 49 with the verification override; then restored by re-baselining |
| Persistence | 14 tables identical, row by row, after restarting the database, API and agent and recreating the database container |
| Ready again after a restart | database 4 s, API 28 s, agent 16 s |
| Production | Not connected to except its public `/health` (200, `status: ok`) before and after |

**Resources** (2-second samples; container figures include file cache):

| | Idle, 280 s | Highest during deploy, smoke tests and restarts | Limit |
| --- | --- | --- | --- |
| API | 102 MiB | 168 MiB | 512 MiB |
| Agent | 85 MiB | 108 MiB | 192 MiB |
| PostgreSQL | 43 MiB | 75 MiB | 192 MiB |
| Host memory available | 508 MiB | lowest 417 MiB | 952 MiB total |
| Swap used | 140 MiB peak | 181 MiB peak | 2 GiB |
| CPU busy | 13% | mean 72 to 83%, of which 52 to 61% stolen | 2 vCPU |

Disk: 4.9 GB used before, 5.9 GB after, 42 GB free; database volume 48 MB. No
container restarted by itself and nothing ran out of memory. **This is not a
capacity result:** no load, large upload, overload or backup was run on this
host at that point. The capacity run came later, on the same release:
[HW3-M2-CAPACITY.md](HW3-M2-CAPACITY.md); backup is still not covered. The stolen CPU time is the micro shape being throttled, and it is why
startup is slow.

**Limitations.** Providers and the model were not real. The released services
have no sign-in, so through the gateway only health and readiness succeed.
Rollback has not been exercised here. The certificate is a test certificate.

## When your address changes (manual change, 2026-12-01)

The firewall admits SSH (22) and the gateway (80, 443) from one `/32`: yours at
creation. Between the rehearsal (about 15:10 UTC) and the capacity testing
(about 20:20 UTC) the operator's public address changed, and SSH, 80 and 443 all
timed out although the VM was fine. The plan guard accepts creation and
teardown only, so the rule cannot be changed through Terraform.

**What was done.** The operator edited the security list's three source-address
rules (22, 80, 443) to the new address with the OCI CLI. Other rules and tags
were not touched, by the operator's report. It was not read back through OCI by
the assistant, which has no access to the key; what was checked is that SSH,
80 and 443 answer from the new address and that the VM's public address and
identity are the disposable ones. This is a **manual change outside Terraform**.

**Reconciliation.**

| What | State |
| --- | --- |
| `variables.tfvars.json` and `expect.json` in the environment folder (local, never committed) | Source address set to the new `/32` for both `ssh_source_cidr` and `gateway_source_cidr`. The previous files are kept next to them as `*.before-cidr-change-<time>`. `-Action verify` compares the live rules with `expect.json`, so without this it would report the change as a defect |
| Terraform state | Still holds the old address. Not edited by hand. It refreshes at the next `destroy-plan`, which reads OCI before it plans |
| The Terraform in the repository | Unchanged: the address is a variable, not code |

**Why teardown stays valid.** `destroy-plan` plans with a refresh, so the changed
rule appears as drift on the environment's own security list. The guard
(`check_disposable_plan.py --destroy`) accepts drift on the six resources it
knows, requires six `delete` actions and nothing else, and checks the
resources' name, tags, compartment and that no production identifier appears.
It does not look at source addresses at all. Drift on anything else is still
refused. `test_teardown_still_passes_after_the_source_address_was_changed_by_hand`
pins both facts. Teardown itself uses OCI, not SSH.

**To confirm it yourself,** from your own window (each asks for the passphrase):
`-Action verify -State deployed` must end with every check passing (plain `-Action verify`
checks for a new, empty VM and fails five checks on this host, by design; see
[Two states](#two-states-bootstrap-and-deployed)), and `-Action destroy-plan`
must list six deletes and, at most, a drift note on the security list.

**Next time.** Check your address first: `curl https://checkip.amazonaws.com`.
If SSH times out, change the three rules to that address, then update the two
local files as above.

## Recovery procedures (Phase 3, 2026-12-01)

Each of these was exercised live on this VM; the evidence is in [HW3-M2-RECOVERY.md](HW3-M2-RECOVERY.md). All of them use
the deployment tool's own commands (`python3 -m scripts.deploy_release ... --rehearsal`). Rolling a release back is **not**
restoring the database: a rollback replaces containers and never touches the data volume. For the data use
`scripts/db/restore.sh` (Shini's procedure).

| Situation | What you see | What to do |
|---|---|---|
| A new release fails its readiness check | The tool rolls back by itself from the verified local image; last outcome `deployment_failed`, rollback `rollback_succeeded` | Run the external checks, then `finalize`. Known-good never moved. |
| The deployment process was killed or lost | Services may be down or half replaced; `.release-state/reservation.json` still names the deployment; a new deployment is refused with "unresolved deployment reservation exists" | `python3 -m scripts.deploy_release recover --deployment-id <the same id> ...`, then the external checks, then `finalize`. Do not delete `reservation.json` by hand. |
| The registry is down before a deployment | The deployment is refused during preparation (phase `pull`), nothing is replaced | Start the registry and deploy again with a new deployment id. |
| The registry goes down during a deployment | Rollback still uses the local known-good image (image source `local`) | As for a failed release. If the local image is missing the tool stops safely and builds nothing: restore it from the saved archive (`docker load`), verify the image id, and run `recover`. |
| The API or agent process dies | Docker restarts it (about 26 s for the API) | Nothing. Check `docker ps` for health and restart count. |
| PostgreSQL stops | Readiness answers `503 database_unavailable`, liveness stays 200, no restart cascade | `sudo docker start document-storage-db`; both services are ready a few seconds later. |
| The agent dies mid-run | The run stays `running` for ever (defect D1 in the recovery document) | Reconcile by hand, below. |

Reconcile stuck agent runs. A run cannot legitimately work for more than `AGENT_MAX_SECONDS` (60 s), so a row still
`running` after a few minutes belonged to a process that died. Look first, change second:

```sh
echo "select id, user_id, updated_at from agent_runs where status='running' and updated_at < now() - interval '5 minutes';"   | sudo docker exec -i document-storage-db sh -c 'psql -U "$POSTGRES_USER" -d "${POSTGRES_DB:-docstore}"'
# then, for the rows listed, and only after checking what the run had already done (its workflows):
#   update agent_runs set status='failed', stop_reason='interrupted', updated_at=now() where id in (...);
```

A run interrupted after its workflows were created may already have caused external effects. This cannot be reconstructed
from the run row (its tool call count was still 0). Read the user's workflows for the same time window, and treat any
proposal that has no recorded decision as unapproved. Exactly-once execution is not claimed.

### Checklist for a teammate who runs this independently

Run from your own machine; stop and ask if any answer is surprising. This is the exercise that is still pending: the
experiments in the recovery document were run by one operator under direction and are not independent evidence.

1. `disposable.ps1 -Action verify` passes (state, cloud and host), and the host is the disposable one (`hostname` starts `dsam2lab`, address is not production's).
2. Take a snapshot: `python3 ~/recovery/snapshot.py snapshot before --t0 <baseline t0>` and keep the file.
3. Start the registry (`sudo docker start rehearsal-registry`), deploy the second release with a new deployment id, run the external checks, `finalize` (with `--external-checks-source operator_manual` where the tool has it). Confirm known-good changed only at `finalize`, and what `last-outcome.json` says about the checks.
4. Deploy a broken variant (reuse the `C_port` or `C_exit` bundles already on the VM under `~/recovery/bundles`: the corrected manifest tool refuses to register a broken image, because no smoke test passes on it). Confirm the automatic rollback, `rollback_succeeded` and `passed`, and that known-good did not move.
5. Kill a deployment 5 s after `replacement_started`; confirm a second deployment is refused; run `recover`.
6. `kill -9` the API's main process; confirm it comes back by itself.
7. Stop the database for under a minute; confirm `503` on readiness, then recovery.
8. Compare with `snapshot.py compare before.json after.json` (it must print `IDENTICAL`), stop the registry, run `disposable.ps1 -Action verify` again, and check production `/health` is unchanged.
9. Write down what you saw and what you had to do that is not written here.

## Teardown

**Due by 2026-12-08.** `destroy` has not been run; the VM still exists.

**Teardown plan, made by the operator on 2026-12-01** (`-Action destroy-plan`, after the capacity
testing): 0 to add, 0 to change, 6 to destroy; every guard check passed; the configuration, the
provider lock file and the variables match the prepared plan; SHA-256
`a99a9c8ef7a9d32ec88edb53db5397fa613d7b17339f44452d264b29968b8040`. The plan file stays in the
operator's environment folder and is not committed; the hash approves nothing without it and the
typed confirmation. If the plan is remade, the hash changes: use the new one.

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
