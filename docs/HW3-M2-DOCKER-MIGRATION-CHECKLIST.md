# Docker image store migration: pre-maintenance record and maintenance-window checklist

Companion to [HW3-M2-PRODUCTION-DOCKER-MIGRATION.md](HW3-M2-PRODUCTION-DOCKER-MIGRATION.md) (the plan, rehearsal and exact
commands). This file records what the **pre-maintenance preparation** found on 2026-12-02 and gives the operator the checklist
for the window. **The migration itself is not authorized and has not been run.** Nothing below changed Docker, its
configuration or store, the container, Nginx, TLS, Terraform or the disposable VM.

## 1. Preparation done on 2026-12-02 (02:20 to 02:50 UTC)

Machine-readable: [preparation.json](evidence/docker-migration/preparation.json). Raw outputs stay outside the repository.

| Task | Result |
| --- | --- |
| Host identity, M1 release, store, configuration, disk, external health | Same as the plan: host `document-storage-api` (not a `dsam2lab` host), checkout `483e58c` clean, container `3d4a09a807ac` running since 2026-11-29 with 0 restarts and the same image, containerd store, no `daemon.json`, 40 GB free. External checks: **20 of 20 pass** on both names (`scripts/production_external_checks.sh`) |
| Drift against the plan | **None.** 34 identity and configuration facts identical; only disk use, load and memory differ in the ordinary way |
| Tools on the host | `docker_store_check.sh` and `docker_store_identity.py` copied to `~/docker-migration` (mode 700, outside the Git checkout); both hash to the committed files; the identity helper parses (Python 3.12.3) and the check script's syntax passes there |
| Export of the **running** image | `docker save` at the lowest CPU and I/O priority, 35 s, the container never stopped. 31 health samples during it: all 200, slowest 0.099 s. The host was briefly saturated (steal up to 72%, idle down to 2%), which is why the export belongs well before the window |
| Archive identity | 164,678,656 bytes, **SHA-256 `1a1b0c6109b590e433df62d505e580922ada0035e1d1bb2466ecad69b6c2745d`**; 17 of 17 blobs hash to their own names; **configuration digest `sha256:40a35438de929cbd932603fdaa797fa8bff7ecd0387742fda3bbafa5434fdb77`** (equals the required value and the one read from containerd's content store); tag `sandbox-api:latest`; top-level index `sha256:8a6aa002949e…` (the current Docker image ID). On the host in `/var/backups/docker-store-migration-20261202T0223Z` (root-only, mode 600, with its report and checksum) |
| Encrypted copy on the laptop | Streamed over SSH straight into AES-256 encryption (no plaintext file on either machine); plaintext checksum while streaming equals the host's. **Independently verified:** decrypted again, the stream's SHA-256 equals the expected checksum, all 17 blobs verify and the configuration digest equals the required one; a wrong passphrase fails (exit 2). 163,732,155 bytes, outside Git and any synced folder |
| Fresh encrypted host configuration backup | 128 members: `.env`, `secrets/`, `compose.yaml`, all of `/etc/nginx` (both gateway files, the login file), all of `/etc/letsencrypt` (both certificates, their keys, renewal settings and the deploy hook), the renewal cron file, `/etc/docker` (empty), `/etc/containerd`, the SSH daemon settings, the authorized keys and the runtime record. Decrypts to the checksum taken while streaming; SSH host private keys deliberately excluded. Plus an encrypted text capture of the runtime state (603 lines: versions, store, container configuration without values, firewall, listeners, effective Nginx configuration, certificates, cron, file modes, effective SSH settings) with no secret value in it |
| Original containerd store untouched | `/var/lib/containerd` **2,483,288 KiB before and after**; the same single image and container in it; `docker diff` unchanged; nothing pruned |
| Application healthy after the preparation | Same container, same start time, 0 restarts; `/health` ok; **20 of 20 external checks pass again**; Nginx valid and active |
| OCI boot-volume backup | **Created by the operator, reported:** `document-storage-api-pre-docker-store-migration-20261202`, `FULL`, `AVAILABLE`, 9 GB unique, Free-tier retained, 2026-12-02 02:53:43 UTC ([section 2](#2-fresh-oci-boot-volume-backup-created-by-the-operator)). Not seen by me |
| Certificates (no change made) | Address certificate valid 2026-12-02 00:25:23 to **2026-12-08 16:25:22 UTC** (renewed by the scheduled job); domain certificate valid 2026-12-01 18:41:43 to **2027-03-01 18:41:42 UTC**; two cron lines present; the expired staging certificate untouched |
| Commands checked against the host | `dockerd --validate` on the host accepts both exact configuration texts (forward and rollback, files in `~/docker-migration`; `/etc/docker` untouched) and refuses a broken one; `docker compose up -d --no-build --pull never --dry-run` reports only `Running`; `docker compose config -q` succeeds; `daemon.json` still absent; the flags the procedure uses exist on the host |
| The verify tool on the real host | Run against the current containerd state it fails exactly the three identity checks it should (store, image ID, container image) and passes platform, single container, **runtime configuration unchanged** and health. That is the expected result before the migration |
| Procedure and simultaneous containers | The procedure now has explicit guards, [section 8 of the plan](HW3-M2-PRODUCTION-DOCKER-MIGRATION.md#8-rollback): no container running and nothing listening on port 8000, checked before every start; the manual stop; one store per daemon; one binding of `127.0.0.1:8000`; and a recreate that refuses to run unless `docker ps -aq` is empty |

**Backup passphrase (operator action).** The encrypted backups use a random 48-character passphrase generated for this
preparation and stored in a file that only your Windows account can read (`~/.docstore/docker-migration/keys/`), never printed
or committed. A passphrase next to its backups protects against a copied file, not against someone on this laptop. Move it into
your password manager and, if you prefer, re-encrypt with a passphrase you choose:
`gpg -d <file>.gpg | gpg --symmetric --cipher-algo AES256 -o <new>.gpg`.

## 2. Fresh OCI boot-volume backup: created by the operator

**Operator-reported, 2026-12-02. I did not see OCI** (that needs the operator's key passphrase), so this is recorded as reported,
not independently verified.

| Field | Reported value |
| --- | --- |
| Name | `document-storage-api-pre-docker-store-migration-20261202` |
| Lifecycle state | `AVAILABLE` |
| Type and source | `FULL`, `MANUAL` |
| Volume size / unique backup size | 50 GB / **9 GB** |
| Free-tier retained | **true** |
| Created | **2026-12-02 02:53:43 UTC**, after the image archive (02:23) and the host configuration backup (02:2x), and with no change to the host since |

**Cost.** Oracle reports the backup as retained within the Free Tier, which is what the allowance of five volume backups
predicted ([adoption runbook](HW3-M2-ADOPTION-RUNBOOK.md#1-boot-volume-backup)). One existed at the last inventory
(`docstore-pre-terraform-adoption-20261130`, 8 GB stored), so this is the second. The expected cost is none. If it were ever
charged, the project's earlier unconfirmed Object Storage price (0.0255 USD per GB-month) gives about **0.23 USD a month** for
the 9 GB stored. The operator still checks Cost Analysis the next day. The backup is crash-consistent and did not stop or slow the
instance; the application was healthy afterwards (section 6).

**Retention.** Keep it until the migration is accepted and the M2 release has run on the migrated host, then decide whether to
delete it. Do not delete the earlier pre-adoption backup in the meantime.

To re-check it yourself before the window (read-only; the CLI asks for the passphrase; do not paste output into chat):
```powershell
$tfvars = Get-Content .\infra	erraform\envs\production	erraform.tfvars -Raw
$t = [regex]::Match($tfvars, 'ocid1\.tenancy\.[a-z0-9.\-]+').Value
(oci bv boot-volume-backup list --compartment-id $t --all | ConvertFrom-Json).data | Where-Object { $_.'display-name' -like 'document-storage-api-pre-docker-store-migration*' } |
  Select-Object 'display-name','lifecycle-state',type,'unique-size-in-gbs','time-created'
```

## 3. Maintenance-window checklist

Tick each item and write the time. **Any unchecked or failed item stops the procedure** (before the stop: do not start; after
the stop: the rollback). Commands marked *host* run over SSH on production; *laptop* in Git Bash.

### T minus one day

- [ ] Written approval from the owner for the plan and this window; operator and observer named; both have read plan sections 7 and 8.
- [x] The boot-volume backup is `AVAILABLE` (reported: `document-storage-api-pre-docker-store-migration-20261202`, created 2026-12-02 02:53:43 UTC, 9 GB, Free-tier retained). Re-check it with the command in section 2 if you want it first-hand.
- [ ] The backup passphrase is in the password manager.
- [ ] The observer has re-run the laptop archive verification: `gpg -d m1-image-<stamp>.tar.gpg | sha256sum` prints `1a1b0c61…745d`.
- [ ] A quiet window is chosen and **announced to the team at least one hour before** (the team's rule for planned maintenance).

### T minus one hour (all *host* unless stated)

- [ ] *laptop:* no GitHub Actions run is in progress, nobody will push a `deploy-oci-*` tag or run `deploy-image-oci.yml`.
- [ ] `hostname` is `document-storage-api`; `git -C ~/sandbox rev-parse HEAD` is `483e58ca934857cd6d615632a0aec3dab0b7be92`; `git -C ~/sandbox status --porcelain | wc -l` is 0.
- [ ] `bash ~/docker-migration/docker_store_check.sh inventory`: store `containerd`; `daemon.json: absent`; one container; image `sha256:8a6aa002949eb2f51166af1089f092399469461a54e0357e7835093d8e9c2972`; changes `C /app A /app/secrets`.
- [ ] The same container as in the preparation: `sudo docker inspect document-storage-api --format '{{.Id}} {{.State.StartedAt}} {{.RestartCount}}'` is `3d4a09a807ac… 2026-11-29T03:28:38… 0`. **If it restarted or was recreated, regenerate the record** (`docker_store_check.sh record …`) and re-run the archive step before going on.
- [ ] The archive is intact: `sudo sha256sum -c "$(cat ~/docker-migration/backup-dir)/sandbox-api_latest.tar.sha256"` says OK.
- [ ] The inputs are unchanged: `sudo sha256sum -c --quiet ~/docker-migration/inputs.sha256` prints nothing and exits 0.
- [ ] Capacity: `df -h /` shows at least 10 GB available; `free -m` shows at least 400 MiB available and swap used under 1 GiB; `sudo ss -tn state established '( sport = :8000 )' | tail -n +2 | wc -l` is 0.
- [ ] Both configuration texts are on the host and valid: `sudo dockerd --validate --config-file ~/docker-migration/forward-daemon.json` and `…rollback-daemon.json` say `configuration OK`; `[ ! -e /etc/docker/daemon.json ]`.
- [ ] *laptop:* `bash scripts/production_external_checks.sh` ends `ALL EXTERNAL CHECKS PASSED`, and `curl -i -u <your login> https://syncflow.duckdns.org/health/provider` answers `200` (`401` without `-u`).
- [ ] *laptop:* the prober is running (below) and shows only `200`.
- [ ] Certificates: the address certificate is valid for at least 24 more hours (it ends 2026-12-08 16:25 UTC; the job renews it) and the domain certificate to 2027-03-01.
- [ ] Rollback text open in front of both people (plan section 8; the copy below).

**Prober** (*laptop*; run in its own window; one request a second):
```sh
for _ in $(seq 1 3600); do printf '%s %s\n' "$(date +%s.%N)" "$(curl -s -m 3 -o /dev/null -w '%{http_code}' https://syncflow.duckdns.org/health)"; sleep 1; done > prober.txt   # stops by itself after an hour
# afterwards: seconds of outage = lines whose second column is not 200
awk '$2 != 200 {n++} END {print n+0, "failed probes"}' prober.txt
```

### In the window

Follow plan section 7.2 step by step and write the time against each step. The checks that decide the next step:

| After | Must be true | If not |
| --- | --- | --- |
| Stop (7.2.2) | `docker ps -q` is empty and nothing listens on 8000 | Do not continue. Start the container again with `sudo docker start document-storage-api` (nothing was changed) |
| Restart (7.2.4) | `docker info` shows `overlay2`, no `io.containerd.snapshotter`; `docker ps -aq` and `docker image ls -q` are empty | Rollback |
| Load (7.2.5) | `Id` is `sha256:40a35438de929cbd932603fdaa797fa8bff7ecd0387742fda3bbafa5434fdb77`, `linux/amd64`, `appuser` | Rollback |
| Recreate (7.2.6) | the guard passed first; `/health` ok within 5 minutes | Rollback |
| Verify (7.2.7) | `ALL CHECKS PASSED`; inputs unchanged | Rollback |
| Outside checks (7.2.8) | `ALL EXTERNAL CHECKS PASSED`; `/health/provider` 200 with the login | Rollback |

**Expected interruption.** From the stop to a healthy `/health`, with Nginx answering 502 throughout. Measured in the rehearsal:
22 to 28 s (stop 1.4, switch 2.2, **load 15.7**, recreate 1.5, health 1.6). **Production is slower and was not measured:**
inferred **1.5 to 4 minutes** (the export of the same image took 35 s at low priority on this throttled CPU, with steal up to 72%).
Plan a 30-minute window with this clock: **T+0 stop; T+5 the store must have switched and the image loaded; T+10 healthy; T+15
the hard limit: if the application is not healthy and verified, roll back.**

**Rollback triggers** (the operator decides; nobody needs permission): Docker does not start; the classic store is not active;
`docker load` fails or the archive's digest is not `sha256:40a35438…`; the loaded `Id` is anything else; the container cannot
be recreated, `verify` fails or the runtime configuration differs; `/health` is not ok 5 minutes after the recreate; any gateway
check fails on either name; the inputs' hashes changed; or T+15 passes.

**Rollback** (same as plan section 8). Every line is a `&&` chain: it stops at its first failure, **and a FAIL or a timeout means
you do not run the next line.** Nothing waits for ever, and the guards fail closed. Stop the new container by hand first; never
just delete the file:
```sh
CK="bash $HOME/docker-migration/docker_store_check.sh"
sudo docker stop -t 30 document-storage-api; $CK guard running                       # PASS: nothing running, nothing on 8000 (skip if Docker does not answer)
$CK same ~/docker-migration/forward-daemon.json /etc/docker/daemon.json && sudo cp ~/docker-migration/rollback-daemon.json /etc/docker/daemon.json \
  && sudo dockerd --validate --config-file /etc/docker/daemon.json && sudo timeout 180 systemctl restart docker && $CK wait-docker 120 \
  && sudo docker info -f '{{.Driver}} {{.DriverStatus}}'                             # containerd again: overlayfs [[driver-type io.containerd.snapshotter.v1]]
sudo docker ps -a --format '{{.Names}} {{.Status}} {{.Image}}'                      # the ORIGINAL, image sha256:8a6aa002949eb2f5...
$CK guard running && sudo docker start document-storage-api && $CK wait-health 300
```
If `same` fails because `daemon.json` does not exist, the store was never switched: skip the second line. If it exists but differs,
stop and review it by hand (do not overwrite it). Then the same outside checks. If the original container will not start:
`$CK guard running && cd ~/sandbox && sudo timeout 300 docker compose up -d --no-build --pull never && $CK wait-health 300`.
Last resort, the owner's decision: restore the boot-volume backup (now available, section 2).

### After the window

- [ ] Outside checks pass on both names; the prober's failed probes are recorded as the interruption; `/health/provider` 200 with the login.
- [ ] `docker_store_check.sh verify` was `ALL CHECKS PASSED` (or the rollback verified the original).
- [ ] Evidence recorded (sanitized): image ID and configuration digest, the archive checksum, the interruption in seconds, the times of each step, the boot-volume backup name, any step that differed. No address, key, passphrase or raw log.
- [ ] `sudo docker tag sandbox-api:latest document-storage-rollback:m1-483e58c` done (plan 7.2.9). The old containerd store is **left alone** (no prune, no deletion).
- [ ] Teammates told; the M2 deployment stays a separate, later step.

## 4. External verification commands (by hand)

`bash scripts/production_external_checks.sh` runs all of these on both names. Individually, with `<name>` the domain or the
address and certificate verification **on** (never `-k`):
```sh
curl -s -o /dev/null -w '%{http_code}\n' https://<name>/health                       # 200
curl -s -o /dev/null -w '%{http_code}\n' https://<name>/health/provider              # 401 without the login
curl -s -o /dev/null -w '%{http_code}\n' http://<name>/health                        # 301
curl -s -o /dev/null -w '%{http_code}\n' --connect-timeout 6 http://<name>:8000/health   # 000: port 8000 closed
curl -s -o /dev/null -w '%{http_code}\n' --http1.1 -X POST -H 'Content-Type: multipart/form-data; boundary=x' \
     -H 'Content-Length: 158334977' https://<name>/files/upload                      # 413: announced 151 MiB + 1 is refused
echo | openssl s_client -connect <name>:443 -servername <name> 2>/dev/null | openssl x509 -noout -dates   # certificate dates
curl -i -u <your login> https://syncflow.duckdns.org/health/provider                 # 200 with the login
```

## 5. What remains

| Owner | Action |
| --- | --- |
| Owner | Written approval of the plan and the window (plan section 11) |
| Operator | Move the backup passphrase into the password manager; optionally re-encrypt. Check Cost Analysis the day after the backup |
| Operator and observer | Copy the **updated** `docker_store_check.sh` to the host if it is older than this PR's (the window uses its `guard`, `wait-docker`, `wait-health` and `same` modes); run the window with this checklist |
| Team | Review of the pull request carrying these documents and tools (it changes no production setting) |

## 6. Are the technical pre-maintenance requirements satisfied?

**Yes. Nothing technical stands between this and the window; what remains is authorization.** Checked against the plan and the
checklist on 2026-12-02:

| Requirement | Status | Evidence |
| --- | --- | --- |
| Host identity, M1 release, store, configuration, capacity, external health | **Satisfied** (re-confirmed after the OCI backup) | section 1; same container, same image, 0 restarts, 20 of 20 external checks |
| No drift from the plan | **Satisfied** | 34 facts identical |
| Reviewed tools on the host, in a dedicated directory | **Satisfied** (updated tool copied; see below) | hashes equal the commit |
| Exact image archive, configuration digest equal to the required value | **Satisfied** | 17 of 17 blobs; `sha256:40a35438…` |
| Encrypted laptop copy independently verified | **Satisfied** | decrypts to the expected checksum; wrong passphrase fails |
| Fresh encrypted host configuration backup | **Satisfied** | 128 members, decrypts to its checksum |
| Fresh OCI boot-volume backup | **Satisfied, operator-reported** | section 2; not seen by me |
| Original containerd store untouched | **Satisfied** | 2,483,288 KiB before and after |
| Certificates recorded, TLS unchanged | **Satisfied** | address to 2026-12-08 16:25 UTC, domain to 2027-03-01 |
| Commands reviewed against the host | **Satisfied** | `dockerd --validate`, compose dry run, the verify tool in its expected state |
| Rollback safety: halting chains, fail-closed guards, daemon.json never overwritten, bounded waits and timeouts | **Satisfied** (corrected in this change) | the plan, section 8, and the checklist's rollback block; the new check modes ran on the host |
| Two containers never at once | **Satisfied** | five guards, each a command in the procedure |
| Merge conflicts | **None** | PR #99 reports mergeable and clean; it adds files only |

**Not technical, still open:** the owner's written approval, the named operator and observer, the announced window, and the
password-manager step. **Not measured:** the interruption on production (inferred 1.5 to 4 minutes) and a reboot.
