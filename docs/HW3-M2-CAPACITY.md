# Capacity and overload testing on the disposable OCI VM (Phase 2)

2026-12-01, 20:30 to 22:00 UTC. The integrated backend (API, agent, PostgreSQL) of
release `cb35988` was loaded on the disposable VM `dsa-m2-lab`, with controlled
providers and a scripted model. **Production was not touched.** The release was
restored afterwards and checked against its pre-test identity
([section 11](#11-restoring-the-release)).

**Status: Phase 2 is complete** ([section 15](#15-phase-2-completion-status)). The operator has also run the
OCI-side verification and the teardown plan ([section 11](#11-restoring-the-release)); the VM still exists.

**What this is.** A measurement of this VM and this code: where the first
bottleneck is, how the services behave past it, and a launch capacity that can
be defended. **What it is not.** A measurement of Dropbox, Google, Trello or a
real model ([section 13](#13-what-is-measured-estimated-and-unverified)).

## 1. Result

| Question | Answer | Basis |
| --- | --- | --- |
| Does the declared launch workload meet every target? | **Yes.** 15 min, 5 req/s, 2 tasks/min, 10 users: ordinary p95 212 ms, p99 391 ms (4,500 requests), 0 failures; 30 of 30 tasks correct, agent p95 1.7 s; 0 leaks | measured |
| What is the first bottleneck? | **CPU on a throttled host, in the one API process.** The VM loses 19% of its CPU to steal at idle and 54 to 65% at the knee; the single API process runs at 0.5 to 0.7 cores. Memory, swap, disk, network and PostgreSQL are not the first limit | measured |
| Sustainable ordinary API rate | **10 req/s meets every target** (p95 205 ms, p99 610 ms); **15 req/s does not** (p95 1.2 s); at 20 the p95 is 2.0 s. Recommended ceiling: **5 to 6 req/s**, half of the last passing step | measured (knee), recommended (ceiling) |
| Safe concurrent active users | **10**, as declared. The knee corresponds to about 20 to 30 users behaving like the declared ones (0.5 req/s each); the generator varied rates, not user counts | measured at 10; the rest is estimated |
| Sustainable controlled agent rate | **48 tasks/min** (24 times the declared rate) with the scripted model and 5 req/s alongside; at 96 the admission limit refuses 17% and ordinary p95 passes 1 s. A real model changes this ([section 12](#12-recommended-limits-and-launch-restrictions)) | measured with the scripted model |
| Safe upload size and concurrency | **Files of 10 MiB or less; one larger upload at a time.** 10 MiB is harmless, 50 MiB is marginal, a 150 MiB upload slows everyone for about 30 s, two at once need 462 MiB of the API's 512 MiB limit (resident plus swap), three need 638 MiB and stall the host for 16 s | measured |
| Are the container limits right? | **Yes, keep them.** Peak resident memory (page cache included) over the whole run: API 364 MiB of 512, agent 127 of 192, database 61 of 192. Only three simultaneous 150 MiB uploads pushed the API past its limit (638 MiB needed, the excess went to swap), and that is the case to forbid | measured |
| Is the shape enough for the initial launch? | **Yes, for the declared launch and the restrictions below**, with about 2 times of margin on ordinary requests. It has no room for growth, for large uploads in parallel, or for running anything else on the host | measured and assessed |

**Safety.** Four times the watchdog stopped the load ([section 8](#8-safety-thresholds)). In none of them did a container
restart or run out of memory, and after each the services answered normally.

## 2. What was tested

| | |
| --- | --- |
| Tested commit | `cb35988e4aac6bb6d59120b11bbe496a2496e424`, image `sha256:e291a0c82d65dd67eca564533c437dc2064e5a4c07cc4c0f2b8fe5a02f25790d`, release `rehearsal-1` |
| Harness | `scripts/observability/load_test.py` with three added options (`--environment`, `--workers`, `--label`; defaults unchanged); `scripts/capacity/` for sampling, the watchdog and the analysis |
| Host | `dsa-m2-lab`, VM.Standard.E2.1.Micro: 2 vCPU as the guest sees them (AMD EPYC 7551, throttled; the shape is 1/8 of a core with bursts), 952 MiB memory, 2 GiB swap file, 48 GB root disk (42 GB free), Ubuntu 24.04, Docker's classic image store |
| Limits in place | API container 512 MiB memory and 1 GiB with swap, 128 processes; agent 192 MiB, 128; PostgreSQL 192 MiB, 64. One uvicorn worker each for the API and the agent. API database pool 3 + 2 connections, 5 s wait; PostgreSQL 17.12, `max_connections` 25. Agent admits 4 runs at once |
| What was real | The built image, the API and agent code, the workflow engine, PostgreSQL, Docker and its cgroup limits, the release's own Nginx configuration (in the upload tests) |
| What was controlled | Storage: in memory, 50 ms per read. Calendar and issue tracker: in memory. Model: scripted, 300 ms per turn, two turns per task. No Dropbox, Google, Trello or model key was used |
| Sign-in | The agent has no sign-in the release can use, so the load ran under Phase 1's verification override: same image, `AUTH_MODE=dev`, **Nginx stopped, ports 8000 and 8001 on loopback only**. Nothing was reachable from outside while it ran. The release was restored afterwards |
| Where the load came from | The 15-minute launch run: the operator's laptop through an SSH tunnel to loopback (so it includes the network path and none of the generator's CPU is on the VM). Everything else: the VM itself, over loopback, with the generator costing 0.04 to 0.11 cores (4 to 13 CPU-seconds per 2-minute step) |
| Mix | Ordinary requests are half `GET /v1/whoami` and half workflow-status reads (a database read), as a CLI or Slack client polls while a user waits. Tasks are readiness questions through the agent. 10 simulated users. Open-loop: requests go out on schedule whether or not earlier ones have answered |
| Sampling | Every 1.6 s from `/proc` and the cgroups: host memory, swap, CPU including steal, pressure stall (PSI), network, disk; per container memory (resident, anonymous, swap), CPU time, processes, OOM kills; PostgreSQL connections every 8 s |

Sample sizes and durations are in each table. Each rate was run **once**; the
host's steal varies from minute to minute (18 to 77%), so a repeat could move a
number. The knee is bracketed by two steps, not repeated.

## 3. Baseline

300 s, the release as deployed (Nginx up, original containers), readiness checked
at the start, middle and end.

| Measure | Value |
| --- | --- |
| Release identity | Commit `cb35988`; the known-good record, compatibility id and image IDs match the Phase 1 record |
| CPU | busy 10.4% (user 4.3, system 6.1); **steal 18.6%** (up to 65% in a 1.6 s interval); I/O wait 0.3%; load average at most 1.1 |
| Memory | host available at least 550 MiB; 216 MiB of swap in use |
| Containers (resident plus swapped) | API 138 MiB, agent 121 MiB, database 50 MiB. Resident only: 29, 24 and 21 MiB (`docker stats`). The API keeps about 86 MiB of its idle memory in swap |
| CPU per container | 0.05, 0.05 and 0.04 cores |
| PostgreSQL | 3 client connections of 25, 1 active |
| Disk and network | 5.9 GB used, 42 GB free; the network is idle (0.01 Mbit/s) |
| Health | `/health/ready` ok on both services at all three checks; 0 restarts |

After the restore, a 180 s idle window gave the same picture (busy 9.9%, steal
17.9%, swap 182 to 184 MiB, 0 restarts).

## 4. The declared launch workload

15 minutes after the baseline, from the laptop, through the tunnel
([result](evidence/capacity/steps/launch-laptop.md)). All seven targets pass.

| Indicator | Target | Measured | Samples |
| --- | --- | --- | --- |
| Ordinary API p50 / p95 / p99 | p95 < 500 ms, p99 < 1 s | 96 / **212** / **391** ms (max 2.2 s) | 4,500 |
| Unexpected API failures | < 1% | **0** | 4,500 |
| Agent completion p50 / p95 | p95 < 60 s; feedback p95 < 5 s | 913 ms / **1.69 s** | 30 |
| Correct tasks | at least 95% | **30 of 30** | 30 |
| Cross-user leaks, duplicate runs | 0 | **0** | 40 checks |
| Schedule lag p99 | (load kept the plan) | 1.1 ms | |

The 96 ms median is mostly the network path (about 85 ms; on the VM's loopback
the median is 12 ms). On the host during these 15 minutes: CPU busy 14%, **steal
29%**, API 0.15 cores (peak 0.27), agent 0.07, database 0.06; PostgreSQL at most
5 connections, 1 active; host memory available at least 458 MiB, swap at most
147 MiB; API footprint at most 166 MiB. No restart.

## 5. Stepping the load up

Two minutes per step on the VM, 10 users. Ordinary requests mixed with 2 tasks
a minute. Every step had 0 errors (5xx or no answer) unless noted.

### 5.1 Ordinary API rate

| Offered | Ordinary p50 / p95 / p99 / max (ms) | n | Verdict | Steal | API cores (mean, peak 10 s) | PostgreSQL conns (active) |
| --- | --- | --- | --- | --- | --- | --- |
| 5 req/s (launch, above) | 96 / 212 / 391 / 2217 (via tunnel) | 4,500 | pass | 29% | 0.15, 0.27 | 5 (1) |
| **10 req/s** | 12 / **205** / **610** / 1,117 | 1,200 | **pass** | 38% | 0.20, 0.30 | 5 (1) |
| **15 req/s** | 21 / **1,216** / 2,213 / 3,715 | 1,800 | **miss** | 51% | 0.38 | 7 (3) |
| **20 req/s** | 116 / **2,001** / 3,106 / 5,005 | 2,400 | **miss** | 54% | 0.53, 0.70 | 7 (1) |
| 40 req/s | stopped by the watchdog after 48 s: `/health` failed 6 probes in a row | | stopped | 65% | 0.50, 0.64 | 7 (1) |

The knee is **between 10 and 15 req/s**. Past it nothing fails: requests queue.
The largest latency at 20 req/s is 5.0 s; at 40 req/s the API log shows workflow
reads of 4.7 s and 20 s that still returned 200. No step produced a 5xx, so the
database pool never timed out.

**The ordinary API has no load shedding**: overload shows up as latency, not as
a refusal.

### 5.2 Agent task rate

5 req/s of ordinary requests alongside, 2 minutes per step.

| Tasks/min | Tasks (accepted / refused `429` / correct) | Agent p50 / p95 (ms) | Ordinary p95 / p99 (ms) | Steal | Agent cores | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| 6 | 12 / 0 / 12 | 818 / 2,229 | 118 / 293 | 34% | 0.09 | pass |
| 12 | 24 / 0 / 24 | 1,012 / 1,394 | 182 / 206 | 35% | 0.08 | pass |
| 24 | 48 / 0 / 48 | 1,204 / 1,915 | 220 / 397 | 49% | 0.13 | pass |
| **48** | 96 / 0 / 96 | 944 / 1,921 | **199 / 302** | 44% | 0.14 | **pass** |
| **96** | 159 / **33** / 159 | 1,487 / 4,805 | **1,122 / 2,599** | 63% | 0.21 | **miss** (ordinary) |

With the scripted model a task takes about 0.8 to 1.5 s on this VM (0.73 s on the
Mac of the local runs). **48 tasks a minute, 24 times the declared rate, leave
every target met**; at 96 the admission limit of 4 refuses 17% with `429` and the
ordinary API suffers. All 159 accepted tasks were correct and 0 of 159
isolation checks failed. 10 of 38 retries of an already accepted request were
answered `429` as well ([section 10](#10-findings-for-the-owners)); no run was
executed twice (159 started for 159 accepted).

## 6. Uploads

Synthetic zero-filled files (so the test writes nothing to disk itself),
straight to the API on loopback (override stack, in-memory storage), and through
a **throwaway Nginx on loopback ports** built from the release's own gateway
file, in front of the same stack. The system Nginx stayed stopped.

### 6.1 One upload at a time

| Size | Result | Time |
| --- | --- | --- |
| 1 MiB / 10 MiB / 50 MiB / 100 MiB | 201 | 0.2 / 1.3 / 1.7 / 3.6 s |
| **150 MiB** (the limit) | 201 | 12.3 s |
| 150 MiB + 1 byte | **413 `file_too_large`** (JSON) | **10.3 s**: the whole body is received and spooled before the size is checked |
| Same, through the gateway | 150 MiB: 201 in 15.3 s. 150 MiB + 1: JSON 413 after 11.8 s (it fits Nginx's 151m) | |
| 151 MiB, and 151 MiB + 1, through the gateway | **413 from Nginx in 0.09 s and 0.007 s** (HTML), nothing forwarded | |
| No login | 401; `/health` 200 | |

The **Nginx limit** is `client_max_body_size 151m`, 150 MiB plus 1 MiB of
multipart framing, as its comments say; the same 413 was seen on the restored
release's real gateway after the test. The **API limit** is 150 MiB and is
enforced after the body has been received.

### 6.2 Memory and disk while uploading

API container, 512 MiB limit. "Footprint" is resident memory plus swap. The
anonymous memory alone under-reports because the 1.6 s sampling misses the
short peak and the spooled file sits in the page cache.

| Upload | API footprint peak (rise over before) | API in swap | Host swap peak | I/O wait | Disk used, peak | Time to finish |
| --- | --- | --- | --- | --- | --- | --- |
| 10 MiB, with the workload | 191 MiB (+15) | 121 MiB | | 1% | | 0.2 s |
| 50 MiB, with the workload | 215 MiB (+37) | 121 MiB | | 1% | | 3.3 s |
| 150 MiB | **368 MiB (+198)**, 72% of the limit | 110 MiB | 301 MiB | **18%** | +94 MiB | 12.3 s |
| 150 MiB through the gateway | 382 MiB (+214) | 121 MiB | 328 MiB | 2% | **+268 MiB** (Nginx's copy, then the API's) | 15.3 s |
| **2 × 150 MiB at once** | **462 MiB (+301)**, 90% of the limit (resident 279 MiB, the rest swapped) | 183 MiB | 378 MiB | 1% | | **32 and 34 s** (12 s alone) |
| 2 × 150 MiB through the gateway | 453 MiB (+287) | 122 MiB | 340 MiB | 7% | +473 MiB | 40 and 44 s |
| **3 × 150 MiB at once** | **638 MiB** (past the 512 MiB limit, into swap) | 274 MiB | 483 MiB | 9% | | **stopped by the watchdog**: the host stalled for 16 s; 1 of 3 finished (41 s) |

One 150 MiB upload takes about **1.3 times its size** in the API container
(1.4 through the gateway). Nginx itself stays small (30 MiB resident) and left no
temporary files. Memory is released within seconds of the request ending.

### 6.3 Effect on everyone else

A single upload during the launch workload (5 req/s, 6 tasks/min, 2 minutes,
n = 600 ordinary requests and 12 tasks each):

| Upload during the workload | Ordinary p95 / p99 | Agent p95 | Errors | Verdict |
| --- | --- | --- | --- | --- |
| 10 MiB | 119 / 311 ms | 1.7 s | 0 | pass |
| 50 MiB | 296 / **1,989** ms | **5.7 s** | 0 | p99 and feedback miss |
| **150 MiB** | **4,391 / 6,300 ms** | **17.2 s** | 0 | **miss**; the upload itself took 31.5 s |

A large upload does not threaten availability by itself (0 errors, all tasks
correct, no restart), but for about half a minute it makes the API and the agent
slow for everyone.

## 7. Overload

Always with the watchdog armed. 5 req/s of ordinary requests alongside.

| Scenario | Task requests | Accepted / refused `429` | Refusal latency p50 / p95 | Ordinary p95 / p99 | 5xx | Back to normal |
| --- | --- | --- | --- | --- | --- | --- |
| 6 waves of 12 at once (3 times the limit of 4) | 73 | 25 / **48** | 0.3 s / 2.2 s | 348 / 1,416 ms | 0 | **1.8 s** |
| 6 waves of 48 at once (12 times the limit) | 289 | 25 / **264** | 0.9 s / **10.5 s** | 611 / 1,306 ms | 0 | **1.5 s** |
| 25 req/s ordinary with 96 tasks/min | | | | | | **stopped by the watchdog after 36 s** |
| Recovery run (5 req/s, 6 tasks/min, 2 min) | 12 | 12 / 0 | | **293 / 421 ms** | 0 | all targets met again |

The admission limit works: the **accepted** tasks were all correct (50 of 50) and
no one was served twice, and 0 5xx. But refusals are not instant on this VM. The
Mac run measured a median of 8 ms; here the median is 0.3 to 0.9 s and a refusal
can wait 10 s when 48 arrive together, because the agent process shares the
throttled CPU ([SLO-RESULTS.md](SLO-RESULTS.md) says 8 ms).

**Resources during overload:** steal 37 to 52%; host memory available at least
380 MiB; **swap up to 599 MiB** (29% of the swap file; the API alone held 393 MiB
of it); PostgreSQL at most 9 of 25 connections; no restart, no OOM kill. After
the 150 s idle window the API still held about 340 MiB in swap (its idle pages do
not come back until used); a restart of the API and agent, as the restore did,
cleared it.

## 8. Safety thresholds

A watchdog on the VM read the host every second and, on any of these, killed
every load generator and refused to let more start until the marker was cleared:

| Threshold | Fired? |
| --- | --- |
| Host available memory below 128 MiB | no (lowest 349 MiB) |
| Swap in use above 1 GiB | no (highest 625 MiB) |
| A container's anonymous memory at 90% of its limit | no (API 325 of 512 MiB) |
| OOM kill, or a container restart or cgroup loss | no (0 in the whole run) |
| Disk free below 3 GiB | no (lowest 40.9 GiB) |
| `/health` of API or agent failing 6 probes in a row (about 12 s) | **yes, twice** |
| The watchdog's own loop stalled 8 s (host unresponsive) | **yes, twice** |

| Stopped at (UTC) | Why | What was running | After it |
| --- | --- | --- | --- |
| 21:01:04 | `/health` failed 6 probes in a row | 40 req/s ordinary | healthy within seconds, 0 restarts |
| 21:18:10 | loop stalled 10 s | **my own test script writing 610 MB of test files** | the script was changed to use sparse files. A harness defect, but also a measurement: bulk writes to the boot volume stall this host for 10 s |
| 21:22:26 | loop stalled 16 s | 3 × 150 MiB uploads at once | healthy, 0 restarts, one agent probe timed out once |
| 21:44:06 | `/health` failed 6 probes in a row | 25 req/s plus 96 tasks/min | healthy, 0 restarts; the recovery run then passed |

The memory thresholds never fired. The stops were all about the CPU or the disk
making the host unresponsive; none ended in an out-of-memory kill. The records
are in [safety-aborts.txt](evidence/capacity/safety-aborts.txt).

## 9. Bottlenecks, in the order they appeared

1. **CPU, because the host is throttled.** Steal is 19% at idle, 29% at the
   launch load, 38% at 10 req/s, 54% at 20. The guest's own CPU use stays low
   (busy 21% at the knee, 25% idle) but the API is one Python process and gets
   only the share of one vCPU that the host leaves it: **0.5 to 0.7 cores at the
   knee**. Requests then queue behind it.
2. **Still the one process, for the agent.** At 96 tasks/min the agent used 0.21
   cores and the API 0.46; the shared CPU lowers the API's answers too.
3. **Disk, for large uploads.** Each upload goes to disk twice (Nginx's copy and
   the API's spool): up to 268 MiB for one, 473 MiB for two, and a burst of
   writes stalls the host (10 s for 610 MB).
4. **Memory, for concurrent uploads.** Two 150 MiB uploads need 462 MiB of the API's
   512 MiB limit (resident plus swap); three need 638 MiB, so the excess goes to swap
   and the host stalls.
5. **Not limits at this load:** PostgreSQL (at most 9 connections of 25, at most
   3 active, 0.14 cores), the API's database pool (no pool timeout at any step),
   the network (0.04 Mbit/s), host memory
   (at least 349 MiB available), swap (at most 31%), disk space.

## 10. Findings for the owners

Nothing here was changed; these are for the people who own the code.

- **No load shedding on ordinary API requests** (API owner). Under overload a
  request waits up to 20 s and still gets 200. A concurrency or queue-time limit,
  or an Nginx `limit_req` on the gateway, would turn that into a quick refusal and
  keep `/health` and the agent responsive.
- **Admission refusals are slow when the host is saturated** (Annie, agent). The
  documented 8 ms is a Mac figure; on this VM the median is 0.3 to 0.9 s.
- **A retry of an accepted request can be refused** (agent). `create_run` takes an
  admission slot before it looks up the run for that `client_request_id`, so while
  all four slots are busy a retry of a finished request gets `429` ("retry with the
  same `client_request_id`") instead of the stored result. It is not a leak and no
  run executes twice, but the load test counts it against its hard gate (10
  failures of 38 retries at 96 tasks/min). Looking the run up first would remove it.
  *Update after merging `hw3-milestone2`: the integration branch looks the run up before admission (`ad6ecb3`), which is this fix. It was not re-measured on the VM.*
- **An oversize upload is received in full before it is refused** (API). 150 MiB
  plus 1 byte costs about 11 s of transfer, CPU and disk before the `413`. Nginx
  refuses at 151m, so this window is one MiB wide; a lower limit at the gateway
  would shrink it.
- **Idle memory ends up in swap** (operations). After heavy use the API keeps
  about 340 MiB in swap; the first requests after a quiet period pay for paging it
  back in.

## 11. Restoring the release

After the tests the override was removed with `deploy_release rebaseline
--rehearsal` (the mechanism of Phase 1), Nginx was started, and the result was
compared with the record taken before the first test
([identity-before-after.json](evidence/capacity/identity-before-after.json)).

| Check | Result |
| --- | --- |
| Commit, compatibility id, Docker daemon settings, compose file, runtime and agent environment files | **unchanged** |
| API and agent image IDs, and their compose configuration hashes | **unchanged** |
| API and agent containers | recreated by the rebaseline, as designed; running as `ENV=production`, `AUTH_MODE=session`, ports on loopback only, same limits |
| Database container | **the same container**, never restarted |
| Known-good record | updated by the rebaseline (`rebaselined_by`), deployment `rehearsal-1` and the compatibility id unchanged |
| Migration state | revision `0006`; the 14 tables are the same; readiness reports `schema: current` |
| Database rows | nothing removed. The load added synthetic rows: workflows 6 to 672, workflow steps 18 to 2,016, agent runs 3 to 491, audit events 9 to 672, users 1 to 181; approvals and proposals unchanged at 3. Database size 11 MB |
| From outside | health 200, `/health/provider` and `/agent/` 401 without a login, `http` redirects to `https`, an announced 151 MiB + 1 body gets 413; ports 8000, 8001, 5432 and 5000 closed |
| Containers over the whole run | 0 restarts, 0 OOM kills |
| Production | not contacted |
| **Operator's own run** of `disposable.ps1 -Action verify -State deployed` (with the OCI key, which the assistant cannot use) | **operator-reported:** `verify-state`, `verify-cloud` and `verify-host` (deployed) all with 0 failures; the three containers healthy with 0 restarts and no OOM events; release `cb35988e4aac`, its image identity and registry digest verified; internal ports unreachable from outside; gateway TLS, authentication rejection, HTTPS redirection and upload rejection passed; production ingress and egress rules unchanged; production `/health` 200 over verified TLS; the updated single-address ingress restriction confirmed. [Record](evidence/capacity/operator-verification.json) |
| **Deployed-host verification** (`disposable.ps1 -Action verify -State deployed`, host half, run by the assistant after the run) | **100 of 100 checks passed, 0 failed** at 22:40 UTC: the three expected containers only, each healthy with 0 restarts; the release record, image, commit and registry digest equal the recorded rehearsal; production mode and no local-only switch; secret files readable only by the deploy user; API and agent on loopback only, gateway and SSH public, nothing else listening; TLS verified against the host's own certificate; `/health` 200, protected routes 401, redirect 301, 413 on an oversize announcement; ports 8000, 8001, 5432, 5000 and 111 closed from outside; production `/health` 200. [Record](evidence/capacity/deployed-host-verification.json), [output](evidence/capacity/deployed-host-verification.txt) |

A schema hash could not be compared: `pg_dump` output differs between two
consecutive runs. The pre-test row counts were captured once and I overwrote that
file by mistake during the check; they were restored from the capture shown at the
time and are marked as such in the evidence.

## 12. Recommended limits and launch restrictions

For the initial launch (the class, December 2 to 6; at most 10 active users):

1. **At most 10 simultaneous active users, and no more than 5 to 6 ordinary
   requests a second** (the declared load; the last passing step was 10). The
   existing alert on API latency and the operations view are the way to see it
   approach.
2. **Files of 10 MiB or less.** At most one upload above 10 MiB at a time, and
   nothing above 50 MiB while people are using it. The API's own 150 MiB limit is
   a contract with Dropbox and stays; to enforce the restriction, `client_max_body_size
   25m` and one concurrent upload per client at the gateway are the natural levers.
   *Not applied here.*
3. **Keep the container limits** (API 512, agent 192, database 192 MiB) and
   `AGENT_MAX_CONCURRENT_RUNS=4`. No container was OOM-killed or restarted in the
   whole run; a larger API limit would mostly feed swap on a 952 MiB host.
4. **Agent rate with a real model.** The scripted model's 48 tasks a minute does
   not carry over. With a model call of *T* seconds the agent finishes at most
   4 × 60 / *T* a minute (24 a minute at 10 s), well above the declared 2; the CPU
   limit above applies on top.
5. **Run nothing else on this host** while it is in use: load tests, builds, bulk
   copies. It has no CPU to spare and bulk disk writes stall it.
6. **Watch** steal, swap and `/health/ready`. A swap above 1 GiB or an available
   memory below 200 MiB means the limits above are being exceeded.

**Not tested, so not recommended:** a second API worker (it would use the second
vCPU but add roughly 100 MiB, and steal may take the gain), a larger shape, and
any change of limit values.

### 12.1 Rapid live restriction update

The Phase 2 load and upload runs above are preserved evidence; do not repeat them merely to fill this section. After an
authorized integrated deployment, record normal-use or already-authorized read-only measurements from the lab and production.
Never run overload, concurrent large-upload ramps, dependency injection, D1/D2 or stop-switch exercises on production. Do not
raise a limit from one healthy smoke test. Changing worker count, container limits, gateway limits or architecture requires a
separate reviewed change and is outside this evidence update.

| Restriction | Current enforcement | Live evidence / replacement value | Failure action |
| --- | --- | --- | --- |
| At most 10 simultaneous active users | Procedural; not system-enforced | **PENDING:** observed/announced cohort and UTC interval | Stop admitting new users above 10; do not infer capacity from user count alone |
| 5 to 6 ordinary requests/s ceiling | Procedural; API has no ordinary-request load shedding | **PENDING:** offered rate, eligible count, 5xx/no-answer count, p95 and p99 | Pause new agent work if latency crosses SLO; rollback for a release regression or failed readiness/outside check |
| Files normally at or below 10 MiB | Procedural; API contract still permits 150 MiB | **PENDING:** sanitized size buckets only, never names or paths | Reject/defer larger user work during the window |
| At most one upload above 10 MiB; none above 50 MiB while users are active | Procedural; gateway concurrency/25 MiB recommendation not applied | **PENDING:** aggregate concurrent-upload count and maximum bucket | Stop the extra upload; do not run a production upload stress test |
| API / agent / database memory limits: 512 / 192 / 192 MiB | Enforced by Compose | **PENDING:** `docker stats --no-stream` after deployment and smoke | A container at/over its limit or any OOM/restart is a stop; preserve evidence and use the matching rollback path |
| `AGENT_MAX_CONCURRENT_RUNS=4` | Enforced by agent admission | **PENDING:** concurrency metric and accepted/refused aggregate counts | Keep 4; investigate unexpected refusal/error behavior before launch |
| No builds, load tests or bulk copies on the production host | Procedural | **PENDING:** operator confirmation for the release window | Stop competing work; remeasure only after the host returns to normal |
| Host available memory at least 200 MiB | Operator threshold | **PENDING:** `free -m` | Below 200 MiB: pause new agent work and uploads; recover/rollback if caused by the release |
| Host swap use no more than 1 GiB | Operator threshold | **PENDING:** `swapon --show` / `free -m` | Above 1 GiB: pause new agent work and uploads; recover/rollback if caused by the release |
| API p95 < 500 ms and p99 < 1 s | SLO; valid percentile sample sizes still required | **PENDING:** `p95=<...>; p99=<...>; n=<...>` | Do not claim a percentile below 100/1,000 samples; restrict traffic or roll back a release regression |
| Unexpected API failures below 1% | SLO; 4xx reported separately | **PENDING:** `<5xx + no answer>/<eligible requests>` | Roll back for more than 5% over 5 minutes or more than 1% over a day; never count 4xx as 5xx |
| Agent first feedback p95 < 5 s; completion p95 < 60 s | SLO; real-path deployed sample pending | **PENDING:** both p95 values, accepted-task count and model price date | Keep the planning restriction if undersized or missed; pause on spending cap |

Capture resource and SLO values in [SLO-RESULTS.md](SLO-RESULTS.md#rapid-live-result-insertion) and link the sanitized
artifact here; do not paste raw logs or metrics containing dynamic identifiers. The existing limits remain in force until a
reviewed decision explicitly replaces them.

| Live restriction decision | Value |
| --- | --- |
| Environment, release identity and UTC interval | **PENDING** |
| Sanitized resource/status evidence | **PENDING:** `docs/evidence/observability/<artifact>.md` |
| Restrictions changed? | **No**, unless a separately reviewed change and evidence are linked |
| Final capacity disposition | **PENDING:** `within restrictions` / `restricted further` / `not ready` |
| Operator and independent reviewer | **PENDING** |

## 13. What is measured, estimated and unverified

| | |
| --- | --- |
| **Measured** | everything in sections 3 to 8 on this VM with this code: latencies, rates, error counts, CPU, steal, memory, swap, disk, PostgreSQL connections, restarts, OOM kills, the Nginx and API upload limits, recovery after overload, the restored identity |
| **Estimated** | the user count at the knee (20 to 30: the load was varied by rate, with 10 users); the ceiling of 5 to 6 req/s (half of the last passing step); agent capacity with a real model (`4 × 60 / T`); how much memory a real storage provider adds to an upload |
| **Unverified** | real Dropbox, Google and Trello latency and errors, and real-model latency, tokens and cost; whether those waits free the CPU and so raise capacity, or add work and lower it; Nginx and TLS cost for ordinary requests (the ramps bypass Nginx, which was stopped); production authentication in the path; other shapes; the long-term behaviour of steal over a week; repeat runs of each step; real users' file sizes |

Other things that limit these numbers: the storage is an in-memory fake that holds
the bytes until deleted (each file was deleted after its test); the files were
zero-filled; the ramp steps ran the generator on the VM (up to 0.11 cores, about a
fifth of the API's own use at 20 req/s), so those steps may slightly understate
capacity, while the 15-minute run did not; the combined overload lasted only 36 s
before the watchdog stopped it; and every step is one run.

## 14. Evidence and reproduction

Everything is in [docs/evidence/capacity/](evidence/capacity/): the operator's confirmation
([operator-verification.json](evidence/capacity/operator-verification.json), marked as reported), the deployed-host
verification ([the two states and what each checks](HW3-M2-DISPOSABLE-RUNBOOK.md#two-states-bootstrap-and-deployed)),
the result of every step (JSON and Markdown; the per-call arrays are kept only for the launch
run), the per-window resource analysis, the upload logs, the safety stops, the
identity before and after, and the raw samples (`samples.txt.gz`, `marks.txt`).
They hold counts, timings and verdicts, with no credentials, addresses or
request contents.

To redo the analysis: `python scripts/capacity/analyze.py <folder with
samples.txt and marks.txt>`. The scripts that drove the VM are in
`scripts/capacity/` and `scripts/capacity/stages/`; they refuse to run unless the
host is the disposable VM, a guard added after the run. The disposable VM's
source-address change that made this run possible is recorded in
[HW3-M2-DISPOSABLE-RUNBOOK.md](HW3-M2-DISPOSABLE-RUNBOOK.md#when-your-address-changes-manual-change-2026-12-01).

## 15. Phase 2 completion status

Phase 2 asked for measured infrastructure capacity, demonstrated controlled overload behavior and a
defensible initial launch capacity.

| Criterion | Where | Status |
| --- | --- | --- |
| Baseline, launch workload, ramps and uploads measured on the OCI shape | sections 3 to 6, 9 | **done**: single runs, with controlled providers and a scripted model |
| Controlled overload, with automatic safety stops, and recovery | sections 7 and 8 | **done**: four stops, no restart or OOM kill, recovery in under 2 s |
| Initial launch capacity and restrictions | sections 1 and 12 | **done**, with the restrictions below kept as written |
| Release restored and its identity proved | section 11 | **done**, and confirmed again by the operator's own run |
| Disposable environment still consistent with Terraform, teardown still valid | [runbook](HW3-M2-DISPOSABLE-RUNBOOK.md#when-your-address-changes-manual-change-2026-12-01) | **done**: `destroy-plan` by the operator, 0 to add, 0 to change, 6 to destroy, every guard check passed |

**Operator-confirmed, 2026-12-01** (reported by the operator, who ran both commands in their own window; the
assistant did not run or read back these OCI-side steps): `-Action verify -State deployed` passed
`verify-state`, `verify-cloud` and `verify-host` with 0 failures, and `-Action destroy-plan` produced a plan
of 0 to add, 0 to change and 6 to destroy, with every guard check passing and the configuration, provider
lock file and variables matching the prepared plan. Nothing was destroyed. The plan's SHA-256 is in the
[runbook](HW3-M2-DISPOSABLE-RUNBOOK.md#teardown); the plan file, the state, the cloud identifiers and the
address are not in the repository.

**Unchanged by this update.** Sections 1 to 14 stand as written, including every limitation in
[section 13](#13-what-is-measured-estimated-and-unverified), every recommended restriction in
[section 12](#12-recommended-limits-and-launch-restrictions) (files of 10 MiB or less, one larger upload at
a time, at most 10 active users and 5 to 6 requests a second, nothing else on the host) and the findings for
the owners in [section 10](#10-findings-for-the-owners). The restrictions are recommendations; none is applied
in any configuration.

**Still open, none of it blocking Phase 2:**

1. The disposable VM exists and is due for teardown by 2026-12-08. A `destroy-plan` is not a `destroy`; the
   rollback and database-recovery exercises of the next phase need the VM, so destroy it after them.
2. The unverified items of section 13 (real providers and model, Nginx cost for ordinary requests, repeat
   runs, real file sizes) need other environments and are not part of this phase.
3. The findings of section 10 are with their owners, and so is the review of the two documents that this
   change edits ([SLO-RESULTS.md](SLO-RESULTS.md) and [LAUNCH-READINESS.md](LAUNCH-READINESS.md): one
   pending row and one risk row each, no figure changed).
4. The firewall admits one operator address; if it changes again, SSH and the gateway time out until the
   three rules are edited (see the runbook).
