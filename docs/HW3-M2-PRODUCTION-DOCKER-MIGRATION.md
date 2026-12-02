# Production Docker image store: migration plan, rehearsal and rollback

2026-12-02 (UTC). Prepared by Yashwanth with an AI assistant. **Status: executed on production the same day, 15:43 to 15:48 UTC, without a
rollback ([results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md)).** The text below is the plan as it stood before the window and is kept as written (it speaks in the future tense and
says "not executed"). When it was written, production was only read (a read-only inventory over SSH: no file, setting, container or service was changed), and the
migration was rehearsed in an isolated engine on a laptop. Executing the procedure needs the owner's explicit written
approval ([section 11](#11-operator-authorization)). The pre-maintenance preparation (archive, encrypted backups, checks against the live host)
is done and recorded in [the maintenance checklist](HW3-M2-DOCKER-MIGRATION-CHECKLIST.md).

## 1. Summary and recommendation

| | |
| --- | --- |
| **Problem** | Production runs Docker 29.9.3 with the **containerd image store**. The release tool compares Docker's image ID with the image's *configuration* digest. In that store the ID is the digest of the image's *top-level object* (an OCI index here), so the comparison can never be true and every registry release is refused before anything is replaced |
| **Recommended fix** | Switch production to the **classic overlay2 store** (`{"features": {"containerd-snapshotter": false}}`), load a verified archive of the exact M1 image, recreate the one container without building. The disposable VM already runs this way and the release tool is proven there |
| **Rejected** | Changing the verifier to read the configuration digest another way: it touches about 33 references to image identity in the safety-critical path, would be new and unrehearsed, and is not needed ([section 4](#4-recommended-approach-and-the-alternative)) |
| **Rehearsed** | Yes, in an isolated engine with production's exact versions, 13 scripted stages, all passed ([section 6](#6-rehearsal)) |
| **Expected interruption** | Measured 22 to 28 s on a laptop. **Inferred 1.5 to 4 minutes on production** (a throttled CPU), plus Nginx answering 502. **Measured on production afterwards: 277.79 s**, above that range ([results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md)) |
| **State at risk** | None. The container's writable layer holds nothing, there is no volume and no database. The inputs are the image, `.env` and `secrets/`, which are backed up |
| **Recommendation** | **Conditional GO**, on the conditions in [section 12](#12-gono-go-recommendation). Not before the fresh backups, the verified image archive and written approval exist |

**What this does not do.** It does not deploy the M2 application, publish to GHCR, change authentication, Nginx, DNS,
certificates, Terraform or the disposable VM, or touch the old containerd store (its images, containers and snapshots stay
exactly as they are).

## 2. Root cause

The release tool never compares a registry tag with anything. It requires that **Docker's own image ID equals the
configuration digest** recorded in the release manifest (`image_id`, which the publishing workflow takes from the registry's
manifest), at every identity check: after pulling (`verify_image`, `scripts/deploy_release.py`), when choosing a rollback image
(`verify_rollback_image`), for the running containers, and when the rehearsal manifest is written
(`scripts/rehearsal_manifest.py`). The Docker documentation of this project says so
([HW3-M2-RELEASE-ENGINEERING.md](HW3-M2-RELEASE-ENGINEERING.md#the-hosts-image-store)).

In the classic store, Docker's image ID *is* the configuration digest. In the containerd store it is the digest of whatever
sits at the top of the image in containerd: an **OCI index** for an image built by BuildKit with its default provenance
attestation, or the **manifest** for a single-platform image pulled from a registry. Neither is the configuration digest.
Production's current image shows three different identifiers:

| What | Digest (first 19 characters) | Meaning |
| --- | --- | --- |
| Docker image ID, and `docker image ls` | `sha256:8a6aa002949eb2f5…` | the OCI **index** (856 bytes) |
| Compose's `com.docker.compose.image` label | `sha256:36ed49e043cceea9…` | the **amd64 image manifest** inside it |
| **Configuration digest** (what the verifier needs) | `sha256:40a35438de929cbd…` | the image configuration, read from containerd's content store |
| A fourth object in the index | `sha256:7f72f218d300…` | BuildKit's SLSA provenance attestation (`unknown/unknown`) |

So `Id == image_id` fails in the containerd store whatever is deployed, including a correctly published GHCR release. This
was found on the disposable VM on 2026-12-01, which was moved to the classic store, and it is reproduced here with the real
check ([stage 6 of the report](evidence/docker-migration/rehearsal-report.txt)): *"pulled image configuration ID does not
match the manifest"*. The legacy Milestone 1 rollback target is **not** affected (it only compares an ID with the same ID in
the same store), which is why the first M1-to-M2 step would appear to start and then fail at the first registry check.

## 3. Production inventory (read-only, 2026-12-02 01:43 UTC)

Sanitized record: [production-inventory.json](evidence/docker-migration/production-inventory.json). Raw output stays outside
the repository. No secret value, address or cloud identifier was printed or stored. Production was **not** assumed to match the
disposable VM, and it does not:

| Area | Production (found) | Disposable VM |
| --- | --- | --- |
| Host identity | Host name `document-storage-api`, application checkout `483e58c` (clean), not a `dsam2lab` host | `dsam2lab…` |
| Engine | Docker 29.9.3, containerd v2.4.2, runc 1.5.2, Compose 5.7.1: **the same versions as the rehearsal** | same |
| Image store | **containerd** (`overlayfs`, `io.containerd.snapshotter.v1`). **No `/etc/docker/daemon.json`** (`/etc/docker` is empty), no systemd override. `dockerd -H fd:// --containerd=/run/containerd/containerd.sock`: the **system** containerd service | classic overlay2 |
| Data | `/var/lib/docker` about 1.5 MiB (no `overlay2` directory); `/var/lib/containerd` about **2.4 GiB** (content about 415 MiB, snapshots about 2.0 GiB, plus a 1.95 GB build cache). 40 GB free of 48 | different |
| Application | **One** container, `document-storage-api`, Compose project `sandbox`, service `api` (`compose.yaml`, `build: .`), image `sandbox-api:latest` built **on the host** on 2026-11-29, no registry digest, up since 2026-11-29, 0 restarts | API, agent, database |
| Runtime | user `appuser`; `restart: unless-stopped`; memory 650 MiB (swap limit 1300 MiB, **not** the 512 MiB of the M2 file); 128 processes; port `127.0.0.1:8000`; network `sandbox_default`; **no healthcheck**; `json-file` logs, no rotation; not read-only, no capability drop. One bind mount, `./secrets:/app/secrets` read-only. 14 environment variable names from `.env` (values never read); `REDIS_URL` is empty |
| State | **No named volume, no database, no database file.** `docker diff` shows only `C /app` and `A /app/secrets` (the mount point). Nothing is stored in the writable layer |
| Files | `.env` `ubuntu:600`; `secrets/` `root:711`; `compose.yaml` `ubuntu:664`; no `agent.env`, no `db.env`, **no `.release-state`** (the release tool has never run here) |
| Images and rollback | One image. **No archive of it exists anywhere outside Docker's storage**, and it cannot be re-pulled (it was never pushed) |
| Gateway | Nginx 1.24 valid and active; two server files (address and `syncflow.duckdns.org`); 151m body limit; firewall accepts new 22, 80, 443 only; 8000 loopback only; `/health` 200 locally |
| TLS | Address certificate **renewed** (valid from 2026-12-02 00:25 UTC to 2026-12-08 16:25 UTC); domain certificate valid to 2027-03-01; cron runs both three times a day |
| Resources | 952 MiB memory (653 MiB available), 2 GiB swap (200 MiB used), load 0.3, container about 26 MiB, no connection on 8000 at the time of the inventory |

**Persistent state.** There is none inside Docker, so the migration has nothing to *preserve* beyond the image. The inputs
that make the container what it is are `~/sandbox/.env` and `~/sandbox/secrets/`, which the migration does not touch
(bind-mounted, outside Docker's storage) and which the procedure hashes before and after. The application's data lives in
Dropbox, the partner services and Trello.

## 4. Recommended approach, and the alternative

**Switch the store (recommended).** `containerd-snapshotter: false` makes Docker use overlay2 for new images. The classic
store is empty at first, so the image is loaded from an archive whose content was verified independently, and the container
is recreated from it.

**Why this is the lowest-risk option.**
* It is the configuration the release tool was built and tested on, and the disposable VM has run the whole release,
  rollback and recovery set on it ([capacity](HW3-M2-CAPACITY.md) and recovery reports).
* It changes one setting and one image, for one stateless container.
* Rollback is a single, rehearsed setting that returns the untouched original store ([section 8](#8-rollback)).
* The M2 release tool, the rehearsal tooling, the rollback records and the evidence all assume it.

**Compatibility correction in the tool (rejected for now).** The tool could read the configuration digest through
containerd (`docker image inspect` does not expose it in this store; it would need the content store or a registry round
trip) and compare that. What it would touch: `verify_image`, `verify_rollback_image`, the running-container check, the
known-good record's meaning of `image_id`, the compatibility fingerprint, the legacy baseline, the rehearsal manifest tool,
and their tests: about 33 references to image identity, in the code path that decides whether a release is promoted or rolled
back. It would be new, unrehearsed code on the guarantee we must not weaken, with a week of launch ahead, to avoid a
one-time, reversible change. It stays an option for later, and the identity helper added here
(`scripts/docker_store_identity.py`) shows how the configuration digest can be read from immutable content.

## 5. Backups

What exists, and whether it is enough:

| Backup | Holds | Enough? |
| --- | --- | --- |
| OCI **boot volume** backup, 2026-12-01 (reported by the owner; not re-verified) | The whole disk, including `/var/lib/containerd` with the image | Contains the image; **predates** the domain certificate and the renewed address certificate. **Refresh before the window** |
| Encrypted **host backup** on the owner's laptop, 2026-11-30 local evening | `.env`, `secrets/`, Nginx, Let's Encrypt, cron, as of then | **Predates** the domain work. **Refresh before the window** (`infra/terraform/scripts/adoption/backup-host.sh`) |
| `/var/backups/syncflow-domain-20261201T193946Z` on the host (root-only) | Nginx, Let's Encrypt, cron as they were before the domain work | Not a pre-migration backup. Keep |
| **Archive of the M1 image** | nothing | **Does not exist. Create it** (below) |
| Docker daemon configuration | `/etc/docker/daemon.json` does not exist | Nothing to back up; the procedure records that fact |

**The image archive is the key new backup**, because the image was built on the host and has no registry copy. It is made
with `scripts/docker_store_check.sh save`, which runs `docker save`, hashes every blob inside it against its own name, prints
the configuration digests it contains and writes a SHA-256 file. The configuration digest it reports **must** be
`sha256:40a35438de929cbd932603fdaa797fa8bff7ecd0387742fda3bbafa5434fdb77`, the value read independently from containerd's
content store. It goes under `/var/backups` (root-only, outside Docker's storage) and a copy goes to the laptop, **encrypted
and outside Git and outside any synced folder**, like the existing host backup. It holds the application code and a base
image, not secrets (the secrets arrive at run time; the image's own environment is only `PATH`, `LANG` and Python settings).

The original containerd store is **preserved, not copied**: it stays on disk untouched and is the first rollback.

## 6. Rehearsal

**Method.** An isolated engine on a laptop (WSL2), run by `scripts/rehearse_docker_store_migration.sh`: static Docker 29.9.3,
containerd 2.4.2 and runc 1.5.2 started from a throwaway directory with their own socket and data root, `dockerd
--containerd=<socket>` as on production, no `daemon.json`, no firewall changes, and a refusal to run on the production or
disposable VM. Docker Desktop, the disposable VM and production were not used. The stand-in application is the **M1 Dockerfile
and `compose.yaml` at commit `483e58c`**, built with BuildKit through buildx (so it is an OCI index with an attestation,
like production), with a synthetic environment and no production data.

**It reproduced production's starting point** (no `daemon.json`, containerd store, Docker's image ID equal to the index digest,
`docker diff` showing only `C /app` and `A /app/secrets`) and then ran 13 stages
([full report](evidence/docker-migration/rehearsal-report.txt), [summary](evidence/docker-migration/rehearsal.json)). All
passed:

| # | Stage | Result |
| --- | --- | --- |
| 1 to 3 | Start in the production state; build and run the application; read every identifier | Image ID = index digest; configuration digest read from containerd's content store, **different** |
| 4 | Inventory and runtime record with the production check script | Recorded, no secret value in the file |
| 5 | `docker save`, verify every blob, read the configuration digest | 17 of 17 blobs hash to their names; archive configuration digest **equals** the containerd-store one |
| 6 | The release tool's own `verify_image` | **Refuses**: "pulled image configuration ID does not match the manifest" |
| 7 | Stop by hand, write the setting, restart Docker, load the archive, recreate without building | classic overlay2 active; the engine sees **0 containers and 0 images**; loaded `Id` **equals** the verified configuration digest; healthy |
| 8 | `docker_store_check.sh verify` | all seven checks passed, runtime configuration unchanged |
| 9 | The tool's own checks, classic | the ID comparison passes (it stops only at the registry-digest check, because the stand-in was never pushed); legacy M1 rollback target preserved and verified |
| 10 | Rollback with `containerd-snapshotter: true` | original image back with its **original ID**, original container back, started, healthy, runtime configuration **identical** to the original record |
| 11 | The tool's checks, containerd again | refuses again, as on production today |
| 12 | Remove `daemon.json` instead | the engine **stays on overlay2** |
| 13 | Forward again after a rollback | nothing lost, nothing auto-started |

**What the rehearsal found that the plan depends on.**
1. **Removing the setting is not a rollback.** Once overlay2 content exists, Docker 29 keeps overlay2 by default. The
   rollback writes `containerd-snapshotter: true` explicitly. "Restore the original configuration" on production means that,
   not deleting the file.
2. **The two stores are invisible to each other, not mixed.** After the switch the classic engine lists nothing from the
   old store, so Compose cannot recreate or remove the original container, and the original container and image are not
   deleted. The same holds in the other direction. Do not use `docker compose down`, `docker rm` or `docker rmi` and expect
   them to reach the other store.
3. **A manual stop is what keeps a container from restarting.** Containers with `unless-stopped` that were not stopped by
   hand restart when their store becomes active. Always `docker stop` the application before changing the store, and never
   try to `docker start` a container that is not in the active store. (A failed start attempt in one test cleared that flag.)
4. **Compose recreates cleanly** from the loaded image with `--no-build --pull never`; the only difference in the container's
   configuration is Compose's own `replace` label.
5. **Stage timings (laptop-class, not production):** stop 1.4 s, switch 2.2 s, **load 15.7 s**, recreate 1.5 s, until healthy
   1.6 s, total **22.3 s** (a first manual run: 28.0 s).

**Limitations, plainly.** It is not the production host: no CPU throttling (production has 19% steal at idle), a faster disk,
no Nginx or real network. The engine's containerd is a second process started by the script, where production's is a system
service, with the same version and the same `--containerd` arrangement. The stand-in image was built from the same source at the
same commit but is not the production image, whose archive does not exist yet. **No reboot was tested**, and rollback was not
timed separately. The release tool's registry path (`verify_image` all the way through) was not exercised, because M1 has no
registry image.

## 7. Production migration procedure

Run by the operator named in the approval, with an observer. `<host>` and `<key>` are the production address and SSH key
from the operator's own settings; do not paste them anywhere. Stop at any step whose expected result does not appear and
go to [section 8](#8-rollback) if the application is down.

### 7.1 Before the window (the day before, or earlier)

1. **Authorization.** Written approval; the window announced in the team channel at least an hour ahead (the team's rule for
   planned maintenance); operator and observer named; low-usage time chosen; the owner reachable; **a 45-minute window reserved**
   (the forward procedure has a hard 900 s limit and the rollback up to 1455 s, sections 7.2 and 8).
2. **Copy the check tools** to the host, **outside** the Git checkout (do not `git pull` or dirty `~/sandbox`):
   ```sh
   ssh -i <key> -o ConnectTimeout=15 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 ubuntu@<host> 'mkdir -p ~/docker-migration && chmod 700 ~/docker-migration'
   scp -i <key> -o ConnectTimeout=15 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 \
     scripts/docker_store_check.sh scripts/docker_store_identity.py scripts/docker_migration_clock.sh ubuntu@<host>:docker-migration/
   ```
3. **Confirm identity and state** on the host:
   ```sh
   hostname                                        # document-storage-api (not dsam2lab...)
   git -C ~/sandbox rev-parse HEAD                  # 483e58ca934857cd6d615632a0aec3dab0b7be92
   git -C ~/sandbox status --porcelain | wc -l      # 0
   bash ~/docker-migration/docker_store_check.sh inventory
   ```
   Expected from `inventory`: image store `containerd`; `daemon.json: absent`; one container
   `document-storage-api`; application image `sha256:8a6aa002949eb2f51166af1089f092399469461a54e0357e7835093d8e9c2972`;
   writable-layer changes only `C /app A /app/secrets`; at least 10 GB free. **If any differs from section 3, stop and
   re-plan.**
4. **Record the runtime configuration and the input files** (no value is printed or kept in the clear):
   ```sh
   bash ~/docker-migration/docker_store_check.sh record ~/docker-migration/runtime-record.json
   sudo sh -c 'sha256sum /home/ubuntu/sandbox/.env /home/ubuntu/sandbox/secrets/* > /home/ubuntu/docker-migration/inputs.sha256; chmod 600 /home/ubuntu/docker-migration/inputs.sha256'
   ```
5. **Archive the exact M1 image** (the only write before the window; about 160 to 300 MB):
   ```sh
   STAMP=$(date -u +%Y%m%dT%H%MZ); BK=/var/backups/docker-store-migration-$STAMP; echo "$BK" > ~/docker-migration/backup-dir
   sudo bash ~/docker-migration/docker_store_check.sh save "$BK"
   sudo grep -c 40a35438de929cbd932603fdaa797fa8bff7ecd0387742fda3bbafa5434fdb77 "$BK/sandbox-api_latest.report.json"    # must print 1
   ```
   Expected: `archive verified: every blob hashes to its own name`, `bad_blobs: []`, the configuration digest above. Copy it off
   the host, check the checksum on both sides and encrypt the laptop copy:
   ```sh
   ssh -i <key> -o ConnectTimeout=15 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 ubuntu@<host> "sudo cat $BK/sandbox-api_latest.tar" > sandbox-api_latest.tar
   sha256sum sandbox-api_latest.tar          # equals the line in $BK/sandbox-api_latest.tar.sha256
   gpg --symmetric --cipher-algo AES256 sandbox-api_latest.tar     # then remove the plain copy; keep it out of Git and synced folders
   ```
6. **Refresh the other backups** (the owner's passphrases): a new OCI **boot volume backup** (console or CLI), wait for
   `AVAILABLE` and note the time; and `bash infra/terraform/scripts/adoption/backup-host.sh` for the encrypted host backup
   (it now includes the domain and renewed certificates).
7. **No deployment may run in the window.** No GitHub workflow in progress; nobody pushes a `deploy-oci-*` tag or runs
   `deploy-image-oci.yml`; the M2 workflow has not been used.
8. **Read the rollback ([section 8](#8-rollback)) aloud** with the observer, and have `/etc/docker/daemon.json`'s rollback text
   ready. Start an outside prober on the laptop (one request a second to `/health` on both names, with timestamps) to measure the
   interruption.

### 7.2 During the window

**Two clocks, both enforced by the tools** (`scripts/docker_migration_clock.sh`). The **forward clock is 900 s (15 minutes)
and hard**: it starts at the stop, and once it is spent no further forward command is started, every one that is running is
killed at the deadline, and everything exits nonzero. The **rollback clock is separate (1500 s, 25 minutes) and informational**:
it never refuses and never shortens a step. A spent forward clock cannot block, shorten or delay a rollback, every rollback step
keeps its **full own limit** however little of the rollback budget is left, and past the budget the output says OVER BUDGET (the
owner's decision; the boot-volume backup is the last resort). Time is the host's uptime in whole seconds, so a changed wall clock
does not matter. A host reboot is detected by the Linux **boot ID** saved with the clock (uptime going backwards is only the
fallback): it voids the forward clock (forward then refuses, which is the right answer) and leaves the rollback alone.

**How the commands stop.** Every command line is a `&&` chain: it halts at its first failure. Every command that could block
runs through `$CLK run <clock> <label> <max seconds> <command>` or one of the `$FW`/`$RB` checks, which hold it to its own limit and, on the forward
clock, to the smaller of that and the time left. A timeout, a spent deadline, a failed guard and a failed command are all
**nonzero**, so the next command does not run and **you do not start the next step**. Nothing waits for ever, and the guards fail
closed (if Docker does not answer within its limit, a guard fails; it does not pass). A command that overruns is sent TERM and,
5 s later, KILL, so the most a step can run past the deadline is those 5 seconds. Every step's elapsed time is printed and kept
in `~/docker-migration/clock/forward.log`. Set the helpers once in the shell you use for the window (run it inside `tmux` or
`screen` if the host has one, so a dropped SSH connection does not end a chain half-way):
```sh
CLK="bash $HOME/docker-migration/docker_migration_clock.sh"
FW="env DEADLINE_CLOCK=forward bash $HOME/docker-migration/docker_store_check.sh"
RB="env DEADLINE_CLOCK=rollback bash $HOME/docker-migration/docker_store_check.sh"
$CLK reset forward; $CLK reset rollback          # move any earlier clock aside: a clock is never restarted by accident
```

| Forward step (runs on the forward clock) | Own limit | Notes |
| --- | --- | --- |
| stop | 45 s | `docker stop -t 30` plus 15 s |
| write / validate the setting | 20 s / 30 s | |
| restart Docker, then wait for it | 180 s, 120 s | `systemctl restart`, then `wait-docker` |
| load the archive | 600 s | |
| recreate, then wait for health | 300 s, 300 s | |
| each Docker query inside a check | 20 s | `docker info`, `ps`, `inspect`, `image inspect` |

The limits add up to more than 900 s on purpose: **the clock, not the sum, is the deadline**. Worst case for the whole forward
procedure: **900 s (+ the 5 s kill grace)**, whatever the individual steps do.

1. **Go/no-go checkpoint.** Both endpoints answer `/health` 200 from outside; `sudo docker ps` shows one container; the archive
   checksum still verifies: `(cd "$(cat ~/docker-migration/backup-dir)" && sudo sha256sum -c sandbox-api_latest.tar.sha256)`;
   no upload in flight: `sudo ss -tn state established '( sport = :8000 )' | tail -n +2 | wc -l` is 0 (an interrupted upload
   is retried by its client; a retry of one that did complete returns 409, as the service never overwrites). The clock has not started.
2. **Start the forward clock and stop the application by hand** (this is also what stops it restarting):
   ```sh
   $CLK start forward && $CLK run forward stop 45 sudo docker stop -t 30 document-storage-api \
     && $CLK run forward stopped 20 sudo docker inspect document-storage-api --format '{{.State.Status}} {{.State.ExitCode}}' && $FW guard running
   # CLOCK forward started: 900s, then: exited 0, then: PASS  guard running: no container (running) and nothing listening on 8000
   ```
   The service is now down; Nginx answers 502. **Do not continue unless the guard prints PASS.** If the stop times out or fails,
   the clock is running: look at `sudo docker ps` first. A container that is still running means nothing was changed: leave it
   (or `sudo docker start document-storage-api` if it exited) and stop here.
3. **Write the one setting, validate it, never overwrite an existing file.** The text is the prepared, already validated file
   `~/docker-migration/forward-daemon.json`:
   ```sh
   $CLK run forward write-setting 20 sudo sh -c "test ! -e /etc/docker/daemon.json && cp $HOME/docker-migration/forward-daemon.json /etc/docker/daemon.json" \
     && $CLK run forward validate-setting 30 sudo dockerd --validate --config-file /etc/docker/daemon.json \
     && $FW same ~/docker-migration/forward-daemon.json /etc/docker/daemon.json
   # configuration OK, then: PASS  ... are identical.   If daemon.json already exists the chain stops: review it by hand and merge, never overwrite.
   ```
4. **Restart Docker and confirm the classic store:**
   ```sh
   $CLK run forward restart-docker 180 sudo systemctl restart docker && $FW wait-docker 120 \
     && $CLK run forward store-check 20 sudo docker info -f '{{.Driver}} {{.DriverStatus}}' && $FW guard none
   # PASS Docker answers; overlay2 [[Backing Filesystem extfs] ...] (no io.containerd.snapshotter); PASS guard none
   $CLK run forward images-visible 20 sudo docker image ls -q          # no output: the old store is invisible, not deleted
   ```
5. **Load the verified archive and check its identity:**
   ```sh
   $CLK run forward load 600 sudo docker load -i "$(cat ~/docker-migration/backup-dir)/sandbox-api_latest.tar" \
     && $CLK run forward image-id 20 sudo docker image inspect sandbox-api:latest --format '{{.Id}} {{.Os}}/{{.Architecture}} {{.Config.User}}'
   # sha256:40a35438de929cbd932603fdaa797fa8bff7ecd0387742fda3bbafa5434fdb77 linux/amd64 appuser
   ```
6. **Recreate without building or pulling** (from the existing Compose project; the network `sandbox_default` is kept). The
   guard comes first: it refuses to start anything while any container exists or anything listens on 8000, and the wait for
   health gives up after 5 minutes of the clock (the rollback trigger):
   ```sh
   $FW guard none && cd ~/sandbox && $CLK run forward recreate 300 sudo docker compose up -d --no-build --pull never \
     && $FW wait-health 300 && $CLK stage forward healthy
   ```
   **Never `--build`, never a bare `docker compose up` that could build.** The `healthy` stage prints the interruption so far.
7. **Verify** with the check script, which fails closed, and then close the forward clock. This is where the 900 s ends: the
   application must be **healthy and verified inside it**, and `stage forward verified` exits nonzero if it is not:
   ```sh
   $FW verify ~/docker-migration/runtime-record.json sha256:40a35438de929cbd932603fdaa797fa8bff7ecd0387742fda3bbafa5434fdb77 \
     && $CLK run forward inputs 30 sudo sha256sum -c --quiet /home/ubuntu/docker-migration/inputs.sha256 && $CLK stage forward verified
   ```
   It must end `ALL CHECKS PASSED` and `STAGE  verified`.
8. **Outside checks**, from the laptop, with certificate verification on (never `-k`): both names `GET /health` 200 and
   `GET /` 200; `http://` redirects (301); a protected route (`/health/provider`, `/files/download`) is 401 without the login
   and `/health/provider` is 200 with it; an announced 151 MiB + 1 body gets 413; port 8000 closed on both names; a TLS check
   of both certificates; the adoption checks `infra/terraform/scripts/adoption/health-check.ps1` and `host-check.sh post`.
   Every request in them has its own timeout (`scripts/production_external_checks.sh` at most about 5 minutes for both names). They
   are outside the forward clock; if any fails, roll back (section 8, on its own clock).
9. **Protect the rollback image** with a second reference (no effect on anything else), then print the record of the window
   and stop the prober; record the interruption:
   `sudo timeout 20 docker tag sandbox-api:latest document-storage-rollback:m1-483e58c; $CLK show forward`.

### 7.3 After the migration

* Record in the evidence (sanitized, in this repository): the image ID and configuration digest, the archive checksum, the
  interruption, the outside checks, the boot-volume backup time. No address, key, passphrase or raw log.
* **Release tooling:** `docker_store_check.sh verify` already proves the classic store and the ID equal to the configuration
  digest. The tool's first M1-to-M2 deployment will capture the legacy baseline and tag the image itself
  (`document-storage-rollback:legacy-<deployment-id>`); the manual tag above does not replace that and invents no
  provenance: **the legacy baseline stays an operator-established M1 baseline, with no GHCR evidence.**
* **Leave the old containerd store alone** (about 2.4 GiB, 40 GB free). Do not run `docker system prune` or delete
  `/var/lib/containerd` or `/var/lib/docker`. It is the first rollback until the M2 release has run and been accepted;
  removing it is a separate decision with its own approval.
* Do not reboot the host as a test during launch week; if it reboots, Docker starts in the classic store (the setting is in
  `daemon.json`) and the container restarts by policy.

## 8. Rollback

**Triggers: roll back at once if any of these happens.** Docker does not start after the restart; the classic store is not
active (`io.containerd.snapshotter` still reported); `docker load` fails or the archive's configuration digest is not
`sha256:40a35438…`; the loaded `Id` is anything else; the container cannot be recreated or its runtime configuration differs
from the record (`verify` fails); `/health` is not ok within 5 minutes of the recreate; a gateway check on either name fails;
the input files' hashes changed; **any forward command prints `timed out`, `deadline is spent` or `was not started`**, or the
forward clock reaches **900 s** (15 minutes from the stop) before `STAGE verified` prints. Whoever is operating decides; nobody
needs permission to roll back, and **a forward deadline never prevents it**: the rollback has its own clock and its own
commands (`$RB`, `$CLK run rollback`), none of which reads the forward clock.

**The rollback clock.** 1500 s (25 minutes) from `start rollback`. It is a budget and a report, not a gate, and it never shortens a step: every step keeps its
own limit whatever the clock says, so a host that is down is always worked on, and past the budget the output says OVER BUDGET
(tell the owner; the boot-volume backup is the last resort). Elapsed time at every step is printed and kept in
`~/docker-migration/clock/rollback.log`. If the helpers are not set in this shell, set them as in 7.2 (`CLK`, `RB`). If the
rollback clock was forgotten, the first `run` starts it.

| Rollback step | Own limit |
| --- | --- |
| stop the new container | 45 s |
| write and validate the setting | 20 s, 30 s |
| restart Docker, wait for it, check the store | 180 s, 120 s, 20 s |
| list containers | 20 s |
| each guard (one Docker query) | 20 s |
| start the original, wait for health | 60 s, 300 s |
| **fallback:** recreate, wait for health | 300 s, 300 s |

**Worst case, added up:** the main path (steps 1 to 3) is at most **835 s** (about 14 minutes); with the fallback of step 5 it is at most
**1455 s** (24 minutes), which fits the 1500 s budget. (Each limit is enforced to the second; a command that overruns can add
its 5 s KILL grace.) Together with a forward procedure that ran to its 900 s deadline, the longest planned stretch is
900 + 1455 = **2355 s (39 minutes)**, plus outside checks and the observer's checks: reserve a **45-minute window** (checklist).

1. **Stop the new container by hand**, if it exists, so it cannot restart on its own and no two instances can ever run. If Docker
   is not answering the stop times out after 45 s and the guard fails; go on to step 2 (the restart fixes the daemon):
   ```sh
   $CLK reset rollback; $CLK start rollback
   $CLK run rollback stop 45 sudo docker stop -t 30 document-storage-api; $RB guard running        # PASS: nothing running, nothing on 8000
   ```
2. **Write the rollback setting. Do not just delete the file** (the engine would stay on overlay2). The chain first checks that
   `daemon.json` is still exactly the file this procedure wrote, so an unrelated setting is never overwritten:
   ```sh
   $RB same ~/docker-migration/forward-daemon.json /etc/docker/daemon.json \
     && $CLK run rollback write-setting 20 sudo cp ~/docker-migration/rollback-daemon.json /etc/docker/daemon.json \
     && $CLK run rollback validate-setting 30 sudo dockerd --validate --config-file /etc/docker/daemon.json \
     && $CLK run rollback restart-docker 180 sudo systemctl restart docker && $RB wait-docker 120 \
     && $CLK run rollback store-check 20 sudo docker info -f '{{.Driver}} {{.DriverStatus}}'      # overlayfs [[driver-type io.containerd.snapshotter.v1]]
   ```
   If `same` fails because `daemon.json` **does not exist**, the store was never switched: go to step 3. If it exists but
   **differs**, stop and review it by hand; do not overwrite it.
3. **Check the original is back**, then start **the original container** (not a rebuild, not a pull), only if nothing is
   running and nothing listens on 8000:
   ```sh
   $CLK run rollback list 20 sudo docker ps -a --format '{{.Names}} {{.Status}} {{.Image}}'   # document-storage-api Exited (0) ... sha256:8a6aa002949eb2f5...
   $RB guard running && $CLK run rollback start-original 60 sudo docker start document-storage-api && $RB wait-health 300 && $CLK stage rollback healthy
   ```
4. **Verify**: the container's image is `sha256:8a6aa002949eb2f51166af1089f092399469461a54e0357e7835093d8e9c2972` (the original
   index digest), `$RB inventory` reports the containerd store and the same image, the outside checks of step 7.2.8 pass, and
   `$CLK run rollback running 20 sudo docker ps -q` prints exactly one id; then `$CLK stage rollback verified`.
5. **If the original container will not start**, recreate it from the original image, which is still in the containerd store:
   `$RB guard running && cd ~/sandbox && $CLK run rollback recreate-original 300 sudo docker compose up -d --no-build --pull never && $RB wait-health 300`.
   If the Docker service itself cannot start with either setting, read `sudo timeout 20 journalctl -u docker -n 80`; the last
   resort is restoring the boot volume backup taken in step 7.1.6, which is the owner's decision (it replaces the disk).
6. **Afterwards** leave `daemon.json` with the explicit `true` (a stable, valid state), keep the archive and every record
   (including `$CLK show forward` and `$CLK show rollback`), and write down what failed before trying again.

**Why two instances cannot run together.** Five independent guards, each checked by a command in the procedure:
(1) one Docker daemon has one active store at a time and cannot see the other store's containers, so the old and new
containers are never both listed or runnable; (2) the application is stopped **by hand** before the store changes, so
neither container is flagged to restart by itself; (3) both want `127.0.0.1:8000`, a port that can be bound once, so a second
instance cannot start while the first runs; (4) the procedure checks, before every start, that no container is running and
nothing listens on 8000; (5) the recreate refuses to run unless `docker ps -aq` is empty, so Compose has nothing to
"recreate" and nothing to remove. The two cases the rehearsal exposed are covered: a new container left *running*
when the store is switched back would restart by policy the next time the classic store is active (hence the manual stop),
and a `docker start` of a container that is not in the active store does nothing useful. Nothing in the procedure uses `docker system prune`, `docker rm`, `docker rmi`,
`docker volume rm`, `docker compose down`, or deletes any Docker data directory.

## 9. Verification criteria

The migration is complete only when **all** of these hold, recorded with the time:

| Check | Evidence |
| --- | --- |
| Classic store active | `docker info` shows `overlay2` and no `io.containerd.snapshotter` (verify check 1) |
| Exact image identity | `docker image inspect` `Id` equals `sha256:40a35438de929cbd932603fdaa797fa8bff7ecd0387742fda3bbafa5434fdb77`, which the archive and containerd's content store both gave; platform `linux/amd64`; user `appuser` |
| One container, that image | `verify`: running, image equals the digest, exactly one container running |
| Runtime configuration unchanged | `verify` compares memory 650 MiB and swap 1300 MiB, 128 processes, restart policy, `127.0.0.1:8000`, network, the read-only secrets mount, user, command, and every environment variable by name, length and salted hash |
| Inputs unchanged | `sha256sum -c` of `.env` and `secrets/` passes |
| Health | `/health` is `{"status":"ok"}` locally; both names 200 from outside; `/health/provider` 200 with the login, 401 without |
| Gateway and TLS | HTTP redirects; protected routes 401; 413 above 151 MiB; both certificates valid and verified; the cron file unchanged |
| Ports | 8000 closed from outside on both names; the firewall unchanged (no 8000 rule); listeners as before |
| Resources and permissions | Memory and swap as before; `.env` `ubuntu:600`, `secrets/` `root:711` unchanged |
| Rollback ready | Archive and checksum on the host and encrypted on the laptop; the original containerd store untouched; the rollback setting known |
| Tool compatibility | The ID equals the configuration digest (the tool's comparison); the first M2 deployment will establish the legacy baseline and its tag |

## 10. Risks and expected interruption

| Risk | Likelihood and effect | Mitigation |
| --- | --- | --- |
| **Service interruption** | Certain. Nginx answers 502 from the stop until `/health` is ok. **Measured 22 to 28 s on a laptop; inferred 1.5 to 4 minutes on production** (the archive load took 15.7 s with a fast CPU; production's is throttled, steal 19% at idle). Not measured on production | Announce; low-usage time; the 15-minute limit before rollback |
| An upload in flight is cut | Low (no connection on 8000 at inventory time). The client retries; a retry after a completed write returns 409 | Check the connection count first; announce |
| `docker load` is slow or fails on the throttled CPU | Medium for time, low for failure; the archive was hashed before | The checkpoint before the stop; the rollback trigger |
| Docker does not restart with the new setting | Low (valid JSON, `--validate` first, same version rehearsed) | The explicit rollback file |
| Rollback by deleting the file | The rehearsal showed it does not work | The procedure writes `true`, never deletes |
| Old container invisible in the new store, restarted unexpectedly later | Low | Manual stops; the rollback leaves one active store |
| Disk | Negligible: about 0.6 to 0.8 GiB for the classic image plus 0.3 GiB for the archive against 40 GB | Check 10 GB free first |
| BuildKit provenance attestation is not carried into the classic store | Certain, harmless: nothing reads it and the release tool uses its own manifests | None needed |
| A reboot during launch week | Possible, untested | Docker starts in the classic store from `daemon.json`; the container restarts by policy |
| Timing against the class launch (Dec 2 to 6) | Medium | Choose a quiet window; this change does not add M2 or authentication |
| The legacy `deploy-oci.yml` (tag-based, builds on the host) | Would still work and now builds into the classic store | Do not run it during the window |

## 11. Operator authorization

Writing this procedure authorizes nothing. Executing it on production needs **all** of:

1. The owner's **explicit written approval** of this document and of the window.
2. A named **operator** and an **observer** who has read sections 7 and 8.
3. The window **announced** to the team at least an hour before.
4. The **backups complete and verified** (section 7.1: the image archive with its checksum on both machines, the new boot volume
   backup `AVAILABLE`, the refreshed encrypted host backup).
5. No deployment or release workflow running.

The operator's own credentials are needed for the boot volume backup (the OCI key passphrase) and the host backup (a gpg
passphrase). The assistant has neither and ran nothing that needs them.

## 12. Go/no-go recommendation

**Conditional GO** for executing the production migration. The change is small, stateless, reversible, rehearsed with the
production versions and an independent identity check, and it removes the blocker for every official release. The
conditions: the approval and the window ([section 11](#11-operator-authorization)); the image archive verified
against `sha256:40a35438…` and encrypted off the host; a new boot-volume backup `AVAILABLE`; and the first checkpoint in
7.2 passing. **No-go** if the inventory in 7.1.3 differs from section 3, the archive does not verify, or a
backup is missing. Residual risk is mostly the unmeasured production timing and an untested reboot; both are bounded by the
15-minute limit and the rollback.

## 13. Findings for other documents

* **The address certificate has renewed** (valid from 2026-12-02 00:25 UTC to 2026-12-08 16:25 UTC), observed read-only on the host
  at 01:43 UTC. The operational-readiness assessment (PR #91) lists this as pending (R-20) and should be updated with this
  evidence; nothing here edits that document.
* Annie's PR #92 (interrupted agent runs) is not part of this change and was not reviewed here.
* `HW3-M2-RELEASE-ENGINEERING.md` still says supporting the containerd store "is not done". That remains true after this
  change; the migration makes it unnecessary for production.

## 14. Evidence and tools

| What | Where |
| --- | --- |
| Sanitized production inventory | [evidence/docker-migration/production-inventory.json](evidence/docker-migration/production-inventory.json) |
| Rehearsal summary and full report | [rehearsal.json](evidence/docker-migration/rehearsal.json), [rehearsal-report.txt](evidence/docker-migration/rehearsal-report.txt) |
| Isolated rehearsal (13 stages, guarded, cleans up after itself) | `scripts/rehearse_docker_store_migration.sh` |
| Host checks: inventory, record, save, verify (read-only except one archive) | `scripts/docker_store_check.sh` |
| Archive verification, secret-safe configuration summaries and comparison | `scripts/docker_store_identity.py` |
| Tests (archive identity and tamper detection, no secret values, safety lints of the scripts) | `tests/test_docker_store_tools.py` |
| Raw outputs (with identifiers) | outside the repository, on the operator's laptop |
