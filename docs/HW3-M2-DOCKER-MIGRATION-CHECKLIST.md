# Docker image store migration: pre-maintenance record and maintenance-window checklist

Companion to [HW3-M2-PRODUCTION-DOCKER-MIGRATION.md](HW3-M2-PRODUCTION-DOCKER-MIGRATION.md) (the plan, rehearsal and exact
commands). This file records what the **pre-maintenance preparation** found on 2026-12-02 and gives the operator the checklist
for the window. **The migration was executed on 2026-12-02 (15:43 to 15:48 UTC) and completed without a rollback:
[results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md); [section 7](#7-outcome-of-the-window-2026-12-02) maps it to this checklist.**
Sections 1 to 6 are the record as written **before** the window, kept as they were. Nothing in sections 1 and 2 changed Docker, its
configuration or store, the container, Nginx, TLS, Terraform or the disposable VM.

**Time limits (added after the production preflight, 2026-12-02).** The first version counted tries instead of seconds and let a
hung Docker command wait for ever. Now: a **forward clock of 900 s (15 minutes), hard**, a **separate rollback clock of 1500 s (25
minutes)** that never blocks the rollback, Docker commands that cannot hang, and the elapsed time of every step recorded. Worst
cases, added up: forward **900 s**; rollback **835 s** on the main path and **1455 s** with the fallback; together **2355 s (39
minutes)**, so **reserve a 45-minute window**. Details: [plan 7.2 and 8](HW3-M2-PRODUCTION-DOCKER-MIGRATION.md#72-during-the-window).
The host's copy of `docker_store_check.sh` predates this and **must be replaced**, together with the new
`docker_migration_clock.sh` (section 3, "T minus one day").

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
- [ ] **Copy the three tools** (the check script changed and the clock script is new) and verify them on the host:
  `scp -i <key> -o ConnectTimeout=15 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 scripts/docker_store_check.sh scripts/docker_store_identity.py scripts/docker_migration_clock.sh ubuntu@<host>:docker-migration/`, then
  `sha256sum ~/docker-migration/docker_store_check.sh ~/docker-migration/docker_migration_clock.sh ~/docker-migration/docker_store_identity.py` equals the three values in section 5, and
  `chmod 700 ~/docker-migration/*.sh`. No VM was changed by the pull request; this copy is the operator's step.
- [ ] The observer has re-run the laptop archive verification: `gpg -d m1-image-<stamp>.tar.gpg | sha256sum` prints `1a1b0c61…745d`.
- [ ] A quiet window is chosen and **announced to the team at least one hour before** (the team's rule for planned maintenance).

### T minus one hour (all *host* unless stated)

- [ ] *laptop:* no GitHub Actions run is in progress, nobody will push a `deploy-oci-*` tag or run `deploy-image-oci.yml`.
- [ ] `hostname` is `document-storage-api`; `git -C ~/sandbox rev-parse HEAD` is `483e58ca934857cd6d615632a0aec3dab0b7be92`; `git -C ~/sandbox status --porcelain | wc -l` is 0.
- [ ] `bash ~/docker-migration/docker_store_check.sh inventory`: store `containerd`; `daemon.json: absent`; one container; image `sha256:8a6aa002949eb2f51166af1089f092399469461a54e0357e7835093d8e9c2972`; changes `C /app A /app/secrets`.
- [ ] The same container as in the preparation: `sudo docker inspect document-storage-api --format '{{.Id}} {{.State.StartedAt}} {{.RestartCount}}'` is `3d4a09a807ac… 2026-11-29T03:28:38… 0`. **If it restarted or was recreated, regenerate the record** (`docker_store_check.sh record …`) and re-run the archive step before going on.
- [ ] The archive is intact: `sudo sha256sum -c "$(cat ~/docker-migration/backup-dir)/sandbox-api_latest.tar.sha256"` says OK.
- [ ] The inputs are unchanged: `sudo sha256sum -c --quiet ~/docker-migration/inputs.sha256` prints nothing and exits 0.
- [ ] The helpers are set and no old clock is left: `CLK="bash $HOME/docker-migration/docker_migration_clock.sh"; FW="env DEADLINE_CLOCK=forward bash $HOME/docker-migration/docker_store_check.sh"; RB="env DEADLINE_CLOCK=rollback bash $HOME/docker-migration/docker_store_check.sh"`, then `$CLK reset forward; $CLK reset rollback`. As a trial of the refusal (touches nothing): `$FW guard running` must **FAIL** (no forward clock) and exit nonzero.
- [ ] A **45-minute window** is reserved and the owner and observer are reachable for all of it.
- [ ] Capacity: `df -h /` shows at least 10 GB available; `free -m` shows at least 400 MiB available and swap used under 1 GiB; `sudo ss -tn state established '( sport = :8000 )' | tail -n +2 | wc -l` is 0.
- [ ] Both configuration texts are on the host and valid: `sudo timeout 30 dockerd --validate --config-file ~/docker-migration/forward-daemon.json` and `…rollback-daemon.json` say `configuration OK`; `[ ! -e /etc/docker/daemon.json ]`.
- [ ] *laptop:* `bash scripts/production_external_checks.sh` ends `ALL EXTERNAL CHECKS PASSED`, and `curl -i -u <your login> https://syncflow.duckdns.org/health/provider` answers `200` (`401` without `-u`).
- [ ] *laptop:* the prober is running (below) and shows only `200`.
- [ ] The time rules are understood by both people: the forward clock is 900 s from the stop and **hard**; `timed out`, `deadline is spent` or `was not started` means **stop and roll back**; the rollback has its own clock and is never blocked.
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
| Stop (7.2.2) | `docker ps -q` is empty and nothing listens on 8000 | Do not continue. Look at `sudo docker ps`: still running, leave it; exited, `sudo docker start document-storage-api` (nothing was changed) |
| Restart (7.2.4) | `docker info` shows `overlay2`, no `io.containerd.snapshotter`; `docker ps -aq` and `docker image ls -q` are empty | Rollback |
| Load (7.2.5) | `Id` is `sha256:40a35438de929cbd932603fdaa797fa8bff7ecd0387742fda3bbafa5434fdb77`, `linux/amd64`, `appuser` | Rollback |
| Recreate (7.2.6) | the guard passed first; `/health` ok within 5 minutes | Rollback |
| Verify (7.2.7) | `ALL CHECKS PASSED`; inputs unchanged; **`STAGE  verified` printed inside 900 s** | Rollback |
| Outside checks (7.2.8) | `ALL EXTERNAL CHECKS PASSED`; `/health/provider` 200 with the login | Rollback |

**Expected interruption.** From the stop to a healthy `/health`, with Nginx answering 502 throughout. Measured in the rehearsal:
22 to 28 s (stop 1.4, switch 2.2, **load 15.7**, recreate 1.5, health 1.6). **Production is slower and was not measured:**
inferred **1.5 to 4 minutes** (the export of the same image took 35 s at low priority on this throttled CPU, with steal up to 72%).
That is the expectation; the limits below are the **worst cases the tools enforce**.

| Clock | Budget | Enforced how | Worst case |
| --- | --- | --- | --- |
| **Forward** (stop to `STAGE verified`) | **900 s** (15 min), hard | `docker_migration_clock.sh`: no step starts after it, a running step is killed at it (TERM, KILL 5 s later), every exit nonzero | **900 s** (+ 5 s kill grace) |
| **Rollback** (from its own start) | **1500 s** (25 min), a budget and a report | own clock, informational: never refuses and never shortens a step (each keeps its full own limit); past the budget the output says OVER BUDGET | main path **835 s**; with the fallback recreate **1455 s** |
| Both, back to back | | | **2355 s (39 min)**, plus outside checks |

**Reserve a 45-minute window** (not 30): 39 minutes of enforced worst case plus the observer's and the outside checks. The
elapsed time of every step is printed as it happens and kept in `~/docker-migration/clock/forward.log` and `rollback.log`
(`$CLK show forward`, `$CLK show rollback`); copy them into the evidence.

**Rollback triggers** (the operator decides; nobody needs permission): Docker does not start; the classic store is not active;
`docker load` fails or the archive's digest is not `sha256:40a35438…`; the loaded `Id` is anything else; the container cannot
be recreated, `verify` fails or the runtime configuration differs; `/health` is not ok 5 minutes after the recreate; any gateway
check fails on either name; the inputs' hashes changed; any forward command prints `timed out`, `deadline is spent` or `was not started`; or **900 s pass
from the stop before `STAGE  verified` prints**.

**Rollback** (same as plan section 8, with its own clock). Every line is a `&&` chain: it stops at its first failure, **and a
FAIL or a timeout means you do not run the next line.** Every command that could block is bounded (`$CLK run rollback <label>
<seconds> ...`, or `$RB`), and a spent forward clock does not matter to any of them. Stop the new container by hand first; never
just delete the file:
```sh
$CLK reset rollback; $CLK start rollback
$CLK run rollback stop 45 sudo docker stop -t 30 document-storage-api; $RB guard running        # PASS: nothing running, nothing on 8000 (a timeout here: go on, the restart fixes Docker)
$RB same ~/docker-migration/forward-daemon.json /etc/docker/daemon.json \
  && $CLK run rollback write-setting 20 sudo cp ~/docker-migration/rollback-daemon.json /etc/docker/daemon.json \
  && $CLK run rollback validate-setting 30 sudo dockerd --validate --config-file /etc/docker/daemon.json \
  && $CLK run rollback restart-docker 180 sudo systemctl restart docker && $RB wait-docker 120 \
  && $CLK run rollback store-check 20 sudo docker info -f '{{.Driver}} {{.DriverStatus}}'      # containerd again: overlayfs [[driver-type io.containerd.snapshotter.v1]]
$CLK run rollback list 20 sudo docker ps -a --format '{{.Names}} {{.Status}} {{.Image}}'       # the ORIGINAL, image sha256:8a6aa002949eb2f5...
$RB guard running && $CLK run rollback start-original 60 sudo docker start document-storage-api && $RB wait-health 300 && $CLK stage rollback healthy
```
If `same` fails because `daemon.json` does not exist, the store was never switched: skip the second line. If it exists but differs,
stop and review it by hand (do not overwrite it). Then the same outside checks. If the original container will not start:
`$RB guard running && cd ~/sandbox && $CLK run rollback recreate-original 300 sudo docker compose up -d --no-build --pull never && $RB wait-health 300`.
If the output says `OVER BUDGET` (1500 s), keep going and tell the owner. Last resort, the owner's decision: restore the
boot-volume backup (now available, section 2).

### What is bounded, and what still is not

Reviewed for every command the window, the pre-window steps and the checks run (2026-12-02).

| Command | Bound |
| --- | --- |
| Every forward and rollback step that touches Docker, systemd or `daemon.json` | `$CLK run`: its own limit and the time left on its clock; killed at the limit |
| `docker_store_check.sh` guards, `inventory`, `record`, `verify`; each Docker query in them | 20 s each (`DOCKER_TIMEOUT`), and the time left on the clock |
| `wait-docker`, `wait-health` | wall-clock seconds, never a count of tries; each try bounded (20 s / 3 s) |
| `docker save` (pre-window, `save` mode) | `SAVE_TIMEOUT`, 900 s |
| Health probes (`curl`) | `-m` on every one; the laptop checks `-m 12`/`-m 8` and `--connect-timeout 6`; both names at most about 5 minutes |
| `host-check.sh` (adoption check, step 8) | `timeout 120` around its one `ssh`, with `ConnectTimeout` and keep-alives (added) |
| `ssh`/`scp` of the pre-window steps | `ConnectTimeout=15`, keep-alives (added to the commands) |
| `sha256sum`, `ss`, `python3 docker_store_identity.py`, `cmp`, `df` | local, no network or daemon; run time is the size of the file (the 165 MB archive hashes in seconds) |

**Limitations that remain** (none of them lets a step wait for ever; each is a thing the operator should know):

1. **Whole seconds.** The clock is the host's uptime in whole seconds, so each elapsed time is accurate to about a second, and a
   command that overruns runs up to 5 s past its limit (TERM, then KILL) before the chain stops.
2. **Only commands run through the helpers are bounded.** A command typed by hand outside `$CLK run`, `$FW` and `$RB` has no limit.
   The procedure types none; a test checks that every Docker, systemd and `sudo` call in the window's commands is bounded.
3. **A timeout stops the client, not always the work.** Killing `docker load` or `docker compose up` leaves whatever the daemon had
   done; `systemctl restart` continues as a systemd job. That is why a timeout means roll back, and the rollback starts by stopping
   the container and checking the guard.
4. **A hung Docker daemon is not repaired by any of this.** Its queries fail on time, and the rollback's restart of Docker is the remedy;
   if Docker will not start with either setting, the boot-volume backup is the owner's last resort.
5. **A dropped SSH session** can end a chain half-way. Use `tmux` or `screen` if the host has one (not checked); the clocks and logs
   are files, so they survive, and the next command shows the time left.
6. **A host reboot voids the clock**, detected by the Linux boot ID saved with it (uptime going backwards is only the fallback where the boot ID cannot be read): the forward clock then refuses everything (correct: roll back); the rollback is unaffected and reports its elapsed time as unknown.
7. **The rollback budget (1500 s) is a report, not a gate.** Past it every step still has its own limit, so the rollback cannot
   deadlock, and the total is bounded only by the sum of those limits (835 s, or 1455 s with the fallback, when none overruns).
8. **Not run on production.** These tools were tested against stand-ins that hang, answer slowly and fail, on Linux; the host still has the
   earlier tools until the operator copies the new ones. The rehearsal script (`rehearse_docker_store_migration.sh`, isolated engine, not
   part of the window) keeps its counted loops and unbounded `docker info`; it is not used in the window and was not changed.

### After the window

- [x] Outside checks pass on both names; the prober's failed probes are recorded as the interruption; `/health/provider` 200 with the login. *(Operator-reported: 20 of 20 before and after; 219 failed probes, 277.79 s.)*
- [x] `docker_store_check.sh verify` was `ALL CHECKS PASSED` (or the rollback verified the original). *(Operator-reported: forward verification completed at +345 s of 900 s and passed; no rollback.)*
- [x] Evidence recorded (sanitized): *(Done: [results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md) and the JSON record. The clock log itself stays with the operator.)*
  Original checklist text: image ID and configuration digest, the archive checksum, the interruption in seconds, the times of each step (the output of `$CLK show forward` and, if used, `$CLK show rollback`), the boot-volume backup name, any step that differed. No address, key, passphrase or raw log.
- [x] `sudo docker tag sandbox-api:latest document-storage-rollback:m1-483e58c` done (plan 7.2.9). *(Operator-reported: the tag exists.)* The old containerd store is **left alone** (no prune, no deletion).
- [ ] Teammates told; the M2 deployment stays a separate, later step. *(Not reported. The M2 deployment has not happened.)*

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

*As of before the window. After it: the forward clock ran on the host, so the updated tools were in place (whether their hashes were checked first was not reported); the authorization was operator-reported and there was no observer; see [section 7](#7-outcome-of-the-window-2026-12-02).*

| Owner | Action |
| --- | --- |
| Owner | Written approval of the plan and the window (plan section 11) |
| Operator | Move the backup passphrase into the password manager; optionally re-encrypt. Check Cost Analysis the day after the backup |
| Operator and observer | **Copy the three tools to the host** (the host still has the older `docker_store_check.sh`; this change added `docker_migration_clock.sh` and made the check script time-bounded) and check their hashes: `docker_store_check.sh` `c77d75b2e4fb1c64a77d8a9d0a621af899b73b7488e8ca1207827c920db2d6d4`, `docker_migration_clock.sh` `e582d357fa4e3f089a3f307aef467d0bc9efe601f2785d6cab97a709c22ce348`, `docker_store_identity.py` `e257c57f50ddd91f414806e08666f423b7578cf6bc659f240fbeca058da86d3c` (unchanged). Run the window with this checklist |
| Team | Review of the pull request carrying these documents and tools (it changes no production setting) |

## 6. Are the technical pre-maintenance requirements satisfied?

*As assessed before the window (kept as written).*

**Yes, once the updated tools are copied to the host; nothing else technical stands between this and the window. What remains is authorization.** Checked against the plan and the
checklist on 2026-12-02:

| Requirement | Status | Evidence |
| --- | --- | --- |
| Host identity, M1 release, store, configuration, capacity, external health | **Satisfied** (re-confirmed after the OCI backup) | section 1; same container, same image, 0 restarts, 20 of 20 external checks |
| No drift from the plan | **Satisfied** | 34 facts identical |
| Reviewed tools on the host, in a dedicated directory | **Needs the updated copy** (operator step, section 5): the time-bounded `docker_store_check.sh` and the new `docker_migration_clock.sh` | the host has the earlier versions; their hashes equalled the earlier commit |
| Exact image archive, configuration digest equal to the required value | **Satisfied** | 17 of 17 blobs; `sha256:40a35438…` |
| Encrypted laptop copy independently verified | **Satisfied** | decrypts to the expected checksum; wrong passphrase fails |
| Fresh encrypted host configuration backup | **Satisfied** | 128 members, decrypts to its checksum |
| Fresh OCI boot-volume backup | **Satisfied, operator-reported** | section 2; not seen by me |
| Original containerd store untouched | **Satisfied** | 2,483,288 KiB before and after |
| Certificates recorded, TLS unchanged | **Satisfied** | address to 2026-12-08 16:25 UTC, domain to 2027-03-01 |
| Commands reviewed against the host | **Satisfied** | `dockerd --validate`, compose dry run, the verify tool in its expected state |
| Rollback safety: halting chains, fail-closed guards, daemon.json never overwritten, bounded waits and timeouts | **Satisfied in the repository; the host needs the new tools.** Waits are on the wall clock, Docker commands cannot hang, forward is 900 s hard, rollback has its own 1500 s clock | the plan, sections 7.2 and 8; `tests/test_docker_migration_deadlines.py`. Not yet run on the host |
| Two containers never at once | **Satisfied** | five guards, each a command in the procedure |
| Merge conflicts | **None** | PR #99 reports mergeable and clean; it adds files only |

**Time limits (2026-12-02, after the preflight):** the forward procedure is bounded to **900 s** and the rollback to **835 s / 1455 s** by
tools, not by a person's clock; the host's copy of the tools must be replaced first (section 5). **Not technical, still open:** the owner's written approval, the named operator and observer, the announced window, and the
password-manager step. **Not measured:** the interruption on production (inferred 1.5 to 4 minutes) and a reboot.

## 7. Outcome of the window (2026-12-02)

**Executed 15:43:01 to 15:48:46 UTC; completed on the forward path; no rollback.** Full timeline, outage and final state:
[results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md). **Everything below is operator-reported; there was no observer.** An item the operator's report does not mention is
marked *not reported*, not ticked.

| Requirement in section 3 | Outcome |
| --- | --- |
| Written approval; operator and observer named | **Deviation.** Authorization operator-reported (no written approval in the repository); **no observer** |
| OCI boot-volume backup available | Reported before the window (section 2); not seen by the author |
| Backup passphrase in the password manager | *Not reported* |
| The observer re-ran the laptop archive verification | **Not done** (no observer) |
| Window announced at least an hour ahead | *Not reported* |
| Archive intact, inputs unchanged | **Reported:** archive checksum verified; production configuration inputs unchanged |
| External checks before | **20 of 20 passed** |
| Forward procedure inside the 900 s clock | **Yes:** verified at +345 s, 555 s remaining. Stop +12 s, store confirmed +106 s, loads done +239 s, healthy +278 s |
| Rollback triggers | **None fired.** Rollback not performed |
| Image identity | Configuration digest `sha256:40a35438…fdb77`; storage driver `overlay2`; new container `52e2867ea79d` |
| Outside checks and `/health/provider` with the login after | **20 of 20 passed; authenticated provider connectivity passed** |
| Rollback tag; old containerd store left alone | **Done / retained** |
| Interruption | **277.79 s** (upper bound 279.02 s; 219 failed probes), **above the inferred 1.5 to 4 minutes** |

**Deviations:** no observer; operator-reported authorization; the archive was loaded twice (both succeeded; the reason is not recorded); the outage
exceeded the estimate. **Limitations that remain:** no production reboot and no production rollback were exercised; the rollback is rehearsed, not proven
on production; the backups are not independently re-verified by this report; the first official release has not yet run on the host (the tool's first
M1-to-M2 deployment captures the legacy baseline). The old containerd store is **retained** (no prune); removing it is a separate decision after the
Milestone 2 release has run and been accepted.
