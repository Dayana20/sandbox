# HW3 Milestone 2 release engineering (Stages 1A.2 and 1B)

## Scope and baseline

This work starts from the production-verified commit
`483e58ca934857cd6d615632a0aec3dab0b7be92`. Stage 1A adds the local-to-GHCR
release path; Stage 1B adds a separate digest-consumption mechanism. Local
implementation does not deploy, change the OCI VM, change the `deploy-oci-*`
trigger, publish a package, or implement authentication, databases, agents,
clients or automatic rollback. The existing OCI workflow remains unchanged.

## Stage 1F: the API and agent release (current contract)

Added 2026-12-01. **Where later sections describe a single `api` service, an
empty database record or no re-baselining, this section replaces them.** Nothing
here has been published or deployed. Evidence is in
[HW3-M2-INTEGRATION.md](HW3-M2-INTEGRATION.md).

### What a release is

| Part | File | Changes with a release |
| --- | --- | --- |
| API and agent: one image digest, two containers | `compose.production.yaml` | Yes, together |
| Optional Slack bot: the same digest, a third container (only with `--slack-env`; [details](HW3-M2-SLACK-BOT-DEPLOYMENT.md#3-release-tool-scriptsdeploy_releasepy)) | `compose.slack.yaml`, an overlay added to `compose.production.yaml` | Yes, together, when on |
| PostgreSQL, database tools | `compose.data.yaml` (reuses Shini's `compose.yaml` services) | No: long-lived |
| Schema | `migrations/`, applied by `scripts/release_data.sh` | Only forward, before the release |

On the host: `~/sandbox/.env` (API), `~/sandbox/agent.env` (agent,
[example](../agent.env.example)), `~/sandbox/db.env` (database), `secrets/`,
`.release-state/`. The three env files are mode 600.

### Manual rehearsal releases

`deploy_release --rehearsal` (all modes) accepts evidence for an image that was
built and copied by hand. Without the flag, and so in every workflow, nothing
changes.

| | Official | Rehearsal |
| --- | --- | --- |
| Origin | The publishing run: `publish-image.yml`, `workflow_dispatch`, `hw3-milestone2` | Declares `manual-rehearsal` / `manual_rehearsal`; records the branch |
| Registry | The authorized GHCR repository | `localhost` or `127.0.0.1` only |
| Run IDs in the manifest | GitHub run and attempt | A local build number |
| Written by | The workflow | `scripts/rehearsal_manifest.py`, on the host, from the registry manifest and the loaded image |
| Known-good record | | Marked `rehearsal`; neither kind may replace or roll back to the other |

Every other check is the same. A rehearsal proves nothing about publication.
[How to run one](HW3-M2-DISPOSABLE-RUNBOOK.md#deploying-the-application-by-hand).

### The host's image store

The identity checks compare Docker's image ID with the configuration digest.
That holds with the classic `overlay2` store and **not with the containerd image
store**, which new Docker installations use: there the ID is a manifest digest,
and the release is refused before anything is replaced. Found on the disposable
VM on 2026-12-01. **Check a host before its first digest release**, production
included: `sudo docker info -f '{{.Driver}} {{.DriverStatus}}'` must not mention
`io.containerd.snapshotter`. Supporting that store would mean reading the
configuration digest another way; that is not done. **Production was migrated to the classic store on 2026-12-02**
([results](HW3-M2-PRODUCTION-DOCKER-MIGRATION-RESULTS.md)); the release tool has not yet run on it.

### Gates

| Refused before anything is replaced | |
| --- | --- |
| Env files | The API must use the `docstore_app` role and the agent `docstore_agent`; the agent file may hold no provider credential; neither may select development sign-in, a local-only prototype, another `ENV`, or set `RELEASE` |
| Rendered Compose | Both services: exact digest, loopback ports, uid 10001, memory and process limits, `ENV=production` and `AUTH_MODE=session`; the agent has no volume |
| Database | A one-off container of the new image must find the database exactly at its schema head |
| Rollback target | Same configuration fingerprints (both env files, secret files, Compose file), and its schema revision part of the new image's migration history |
| Containers | The running API and agent must be what the known-good record says |

After replacement each container's image identity is verified, then `/health`,
`/health/ready` and `/` for each service. A failure rolls both back. A rollback
never changes the database: the older release runs against the newer schema,
which is why **only additive migrations may be released**. That is a review rule;
no tool checks a migration's contents. The Milestone 1 baseline is the API alone,
so rolling back to it removes the agent.

### First release: moving from Milestone 1

The first release records the running Milestone 1 container as its rollback
target, and requires that container's environment to equal `.env`. So the
configuration changes **first**, with Milestone 1 still running:

1. Back up: boot volume, `.env`, `/etc/nginx`.
2. In `~/sandbox`, fetch the release commit **without checking it out**; copy
   `.env` to a safe place.
3. Add to `.env`: `DATABASE_URL=postgresql+psycopg://docstore_app:<password>@db:5432/docstore`.
   Do not add `RELEASE`, `ENV` or `AUTH_MODE`: the release sets them.
4. Recreate the Milestone 1 container without building:
   `sudo docker compose up -d --no-build --force-recreate api`, then check
   `/health`. Milestone 1 ignores the new variable.
5. Create `db.env` and `agent.env` from the examples, and a backup recipient key
   ([HW3-M2-DATABASE.md](HW3-M2-DATABASE.md#8-production-checklist-for-oci-yashwanth), steps 1 and 2).
6. Check out the release commit, then prepare the database (next section) and
   release.

Once a release is recorded, the old Milestone 1 deploy workflow must not be used.

### Every release

```bash
# On the host, in ~/sandbox at the release commit. The image must be pullable:
# for a private package, `sudo docker login ghcr.io` first and log out after.
sudo scripts/release_data.sh <repository>@sha256:<digest>   # backup if needed, migrate, health
```

Then run the deployment (the workflow, or `scripts/deploy_release.py deploy` as
`run_digest_deployment.sh` does). The workflow does not run the data step: until
it has run, the release is refused with the message naming this script.

### Changing configuration: re-baselining

Any change to `.env`, `agent.env`, a secret file or `compose.production.yaml`
blocks later releases until it is re-baselined:

```bash
python3 -m scripts.deploy_release rebaseline --compose-file compose.production.yaml \
  --runtime-env ~/sandbox/.env --agent-env ~/sandbox/agent.env \
  --secrets-dir ~/sandbox/secrets --state-dir ~/sandbox/.release-state \
  --authorized-image-repository <repository> --deployment-id rebaseline-<date> \
  --confirm <compatibility_id in .release-state/known-good.json> --docker-sudo
```

It recreates the known-good release with the new files, verifies it, and only
then records the new fingerprints; both sets stay in the history. If it fails,
restore the previous files and run it again with the same `--confirm`. It does
not roll back by itself, and the service is down while it fails.

### Publishing and registering the workflows

Read from GitHub on 2026-12-01 (public API):

- `publish-image.yml` and `deploy-image-oci.yml` are **not registered**: `main`
  holds only `ci.yml`.
- The environments `ghcr-publishing` and `oci-m2-digest-deployment` **do not
  exist**. GitHub creates a missing environment **without protection** on first
  use. The only environment, `production`, has no protection rules.
- `main` and `hw3-milestone2` are not protected. The repository is public and
  owned by a personal account, so only its owner can configure these.

In this order, each by the person named:

1. Owner (Dayana): create both environments with required reviewers, limited to
   `hw3-milestone2`. Protect `hw3-milestone2`.
2. Team: merge this work into `hw3-milestone2` after review.
3. Team agrees the exception to the frozen `main`, then a PR that adds only the
   two workflow files:
   ```bash
   git switch -c register-m2-workflows origin/main
   git checkout origin/hw3-milestone2 -- .github/workflows/publish-image.yml .github/workflows/deploy-image-oci.yml
   git commit -m "Register the Milestone 2 publish and deploy workflows"
   ```
4. Owner: add `OCI_HOST`, `OCI_USER`, `OCI_SSH_PRIVATE_KEY`, `OCI_KNOWN_HOSTS`,
   `GHCR_READ_USERNAME` and `GHCR_READ_TOKEN` to the deployment environment.
5. Dispatch publication from `hw3-milestone2`.

`main` was not changed, and the branch above was not created.

### Releasing to the disposable host

The workflow targets production, and the disposable host accepts SSH from one
address only, so run the scripts there by hand. `~/sandbox` already holds
`secrets/` and `.release-state/`: use `git init` and fetch. Without a published
image, load one over SSH into a registry on the host and build the manifest as
[`tests/stack/host/releases.sh`](../tests/stack/host/releases.sh) does. That
exercises the release code, **not** publication or the trusted origin.

## Existing pipeline audit

| Area | Reusable behavior | Weakness before Stage 1A |
| --- | --- | --- |
| `.github/workflows/ci.yml` | Deterministic tests, required real-Nginx gateway tests, Ruff, full mypy, Docker build, read-only repository permission, and a separate real-Dropbox conformance job. | Milestone 2 did not trigger CI. Its Docker image was rebuilt later and had no persistent identity. The live-provider condition would have exposed secrets to any newly added push branch unless narrowed. |
| `.github/workflows/deploy-oci.yml` | Exact deployment-tag checks, strict SSH host verification, loopback port checks, health/TLS/gateway verification, and `contents: read`. | It builds on the VM from source and follows a branch rather than consuming a tested digest. This is retained for production safety until Stage 1B. |
| `Dockerfile` | Non-root uid 10001, private application port 8000, and disabled raw-URL Uvicorn access logs. | The base tag was mutable, Git and development dependencies were in the runtime image, and release/provenance metadata was not checked. |
| Partner requirements | The deployed release tags selected known-compatible contracts and implementations. | Annotated Git tags have a tag-object SHA and a different peeled source-commit SHA. Treating pip's peeled commit as a replacement for the reviewed tag object made three dependencies appear to have changed. |
| `.dockerignore` | Excluded common root secrets and caches. | A denylist could admit new local files, and nested environment files, credentials, bytecode, keys, tokens, and development artifacts were not comprehensively defended. |
| `compose.yaml`, deployment tests, and docs | Loopback-only port, read-only secret mounts, resource limits, deployment-trigger tests, and operator guidance. | Compose has no digest input yet. Changing production consumption is intentionally deferred to Stage 1B. |

## Review corrections

| Finding | Root cause | Correction | Files | Remaining limitation |
| --- | --- | --- | --- | --- |
| Shell injection and authorization | `workflow_dispatch` input was interpolated directly into Bash and checkout happened before format validation. Authorization was checked only before a potentially long environment approval. | The input enters Bash only through `REQUESTED_SHA`; a lowercase 40-hex check precedes checkout and all requested-revision code. It must equal both the immutable workflow dispatch commit (`github.sha`) and the live authorized branch tip. The tip is checked again before build, after environment approval, and immediately before `docker push`. | `publish-image.yml`, workflow tests | A repository administrator can still change branch protections or workflow policy; environment review and repository governance remain required. |
| Partner revisions | Calendar, Team 5, issue-contract, and Trello releases use annotated tags. Their reviewed tag object and pip's installed peeled commit are legitimately different. | The five original requirement lines are restored. A dependency-free `--remote-only` check validates all live tag objects before pip executes in CI, release validation, and Docker. After installation, a separate check validates each installed `direct_url.json` source commit and records both identities in the image. | `requirements-runtime.txt`, `Dockerfile`, provenance script, CI/publish workflows, tests | PyPI transitives and wheel hashes are not fully locked; a moved partner tag fails closed before dependency installation. |
| Credential isolation | Build, smoke test, approval, login, and push shared one job with `packages: write`; login ordering alone did not remove the job token's capability. | Validation and build/smoke jobs have only `contents: read`; checkout never persists credentials. The protected publish job alone has `packages: write`, never checks out repository code, downloads a checksummed image archive, and never rebuilds it. | `publish-image.yml`, tests | GitHub permissions are job-scoped, not step-scoped. The protected job therefore has package-write capability for its lifetime, although only reviewed workflow commands use it and no repository code executes there. |
| Milestone 2 CI | CI triggers listed only Milestone 1 and the prior HW2 branch. | `hw3-milestone2` is included for PR and push deterministic validation. The real-Dropbox job is explicitly limited to the original two branches and same-repository PRs targeting them. | `ci.yml`, tests | Live provider testing remains intentionally separate and does not cover Milestone 2 automatically. |
| Artifact identity | The workflow did not preserve the pre-smoke image ID or compare the registry manifest configuration with the tested image. | The build job records the local `sha256` image ID before smoke, rechecks it after smoke, exports one Docker archive, hashes it, and retains it for seven days. Evidence records the original build run and attempt; the final manifest separately records build and publication attempts. Publish validates the archive hash and loaded ID. After push, the registry config digest must equal the tested local image ID. | `publish-image.yml`, tests | No real registry identity can be claimed until an owner-approved GHCR run succeeds. |
| Docker context | Broad `*token*` and `*credential*` exclusions could hide legitimate authentication source modules. | The allowlist remains primary. Credential exclusions now target common data formats and key/secret artifacts, while `app/auth/tokens.py` and `app/auth/credentials.py` are explicitly exercised as included source. Synthetic token JSON, credential JSON, env, key, bytecode, and cache files remain excluded. | `.dockerignore`, tests | Filename rules cannot identify credentials accidentally embedded in otherwise legitimate source code; review and secret scanning are still required. |
| Compatibility changes | Stage 1A unnecessarily changed Debian Trixie to Bookworm, removed Uvicorn standard extras, and checked only `app`. | The image is pinned to the amd64 manifest for `python:3.14.10-slim-trixie`; `uvicorn[standard]` is restored; both CI and release validation run `mypy .`. Multi-stage isolation still removes Git and test tools from runtime. | `Dockerfile`, requirements, workflows, tests | Pinning the current patch/digest improves artifact stability but requires a reviewed base update process for security fixes. |
| Testing and registration | Static policy tests could not demonstrate rejection paths, and manual workflows are not registered unless present on the default branch. | Behavioral tests execute authorization scripts with malicious/stale values, simulate test/smoke failure, registry digest/config mismatch, partner drift, and a real synthetic context build. Owner registration steps are documented below. | workflow tests, this document | Local tests cannot emulate GitHub environment approval or perform a private GHCR publication. |

## Corrected publishing architecture

`.github/workflows/publish-image.yml` is manual-only and has three jobs:

1. `validate` receives the requested SHA as data, validates it before checkout,
   requires it to match both `github.sha` and the live `hw3-milestone2` tip,
   checks out without persisted credentials, verifies partner remote references
   before installation and installed provenance afterward, then runs pytest,
   required gateway tests, Ruff, and `mypy .`.
2. `build_and_test` has no package-write permission. It reauthorizes the tip,
   builds one `linux/amd64` image, records its local image ID, runs the complete
   synthetic smoke contract, confirms the ID is unchanged, saves that exact
   image, creates evidence JSON containing the original build run/attempt,
   hashes the archive, and uploads both with seven-day retention.
3. `publish` is protected by the `ghcr-publishing` environment and alone has
   `packages: write`. It reauthorizes after approval, downloads and validates
   the archive, loads it without running repository code, confirms identity and
   revision, logs in, reauthorizes immediately before push, publishes, validates
   the registry digest and config digest, then emits the manifest and summary.

The registry repository is derived as `ghcr.io/${GITHUB_REPOSITORY,,}`. Tags are
`sha-<commit>-run-<run-id>-<attempt>`. A repeated release of the same commit
therefore receives a new, non-colliding audit tag and manifest; it may also have
a different digest because build time and unresolved transitives remain inputs.
The pipeline never emits `latest`. Tags are lookup/audit aids only. The sole
deployment identity is `image_repository@image_digest`.

### Supported retries

If only the protected publication job fails, use GitHub's **Re-run failed jobs**
operation. The successful build job is not rerun; publication downloads the
same checksummed, smoke-tested archive retained for seven days. Its evidence
keeps the original build run ID and attempt, while the new manifest records the
later publication attempt separately. A failure after an idempotent image push
may safely retry the same archive and tag; registry identity checks still run.

Do not start a new dispatch merely to retry publication. A new dispatch performs
a new build and receives a new audit tag. Once the seven-day tested-image
artifact expires, or if `hw3-milestone2` has moved, publication-only retry is no
longer supported: the stale authorization checks fail, and a newly authorized
full workflow run is required.

The smoke test uses only `CALENDAR_IMPL=fake`, `TRACKER_IMPL=fake`, and an empty
Redis URL. It receives no Dropbox, Calendar, Trello, Redis, OCI, or other provider
credentials. It verifies amd64, exact OCI source/revision labels, image ID,
`8000/tcp`, uid 10001, required imports and partner provenance, startup,
`GET /health`, and `GET /`.

## Partner dependency provenance

These are the preserved release identities:

| Package | Reviewed reference object | Installed source commit |
| --- | --- | --- |
| cloud-storage-api | `8309ac4e8e10b57269a303dcb3dbd7fac2e896ea` | `8309ac4e8e10b57269a303dcb3dbd7fac2e896ea` |
| calendar-contract | `d98635f43ab726a3708bc487ef9e23f3e801c272` | `db73e6261a93b0c3cc6aa0a48c4687f742aacc9b` |
| team5-calendar | `73d91334d94adb97124ca6b6ec671a09e8a4667f` | `a4da568621744584f54c076fb4db8311e3bb00d8` |
| issue-tracker-contract | `83bb9f79b90e5684a33f53b915d00c2ca5f08ab0` | `18fb7ae6f9c9cf5dbfed7208114d036a582ba54c` |
| team-4-issue-tracker-trello | `ce00648eeb6fccbbcd5bf85b90672db1c8b3c5af` | `c88ce2fd287f2524ba09ad5d94faf3983fdac08d` |

The differing values are expected for annotated tags: Git records a tag object,
then peels it to the source commit. Pip's `direct_url.json` records the latter.
The validator checks both instead of substituting one identity for the other.
Remote tag objects are checked before any partner installation; installed source
commits are checked only after installation.

## Build reproducibility boundary

The runtime base is the exact `linux/amd64` manifest
`python:3.14.10-slim-trixie@sha256:080b4f1282edb604b21e61dfca35d1d215ed6cd1c17de27ccfc34e6fadc4ee49`.
Trixie preserves the baseline distribution family. A builder contains Git and
installs dependencies; runtime receives only site packages, the provenance JSON,
and application files. Uvicorn standard extras are retained for runtime
compatibility. The production image does not contain pytest, Ruff, or mypy.

Published images are immutable once addressed by digest, but builds are not yet
fully reproducible. PyPI transitive packages and build backends are not hash
locked, Debian package indexes are not snapshots, external Git hosts and package
indexes are required, runner/BuildKit versions are not fixed, and the OCI
`created` label varies per build. A future reviewed change can introduce a
platform-specific hash lock after partner-package build behavior is validated.

## Release manifest and identity

`release-manifest-<sha>-<run>-<attempt>/release-manifest.json` is retained for 90
days and contains:

```json
{
  "schema_version": 1,
  "git_commit_sha": "<40 lowercase hex>",
  "image_repository": "ghcr.io/<owner>/<repository>",
  "image_tag": "sha-<sha>-run-<run>-<attempt>",
  "image_id": "sha256:<tested local config digest>",
  "image_archive_sha256": "<64 hex>",
  "image_digest": "sha256:<registry manifest digest>",
  "image_reference": "ghcr.io/<owner>/<repository>@sha256:<digest>",
  "registry_config_digest": "sha256:<same value as image_id>",
  "target_architecture": "linux/amd64",
  "build_timestamp": "<UTC RFC 3339>",
  "build_github_actions_run_id": "<original build run id>",
  "build_github_actions_run_attempt": 1,
  "publication_github_actions_run_id": "<publication run id>",
  "publication_github_actions_run_attempt": 2,
  "smoke_test_result": "passed"
}
```

The Stage 1B validator now enforces this schema, expected repository and commit,
requires `registry_config_digest == image_id`, supports read-only package access,
and deploys only `image_reference`. It never rebuilds or deploys a tag.

## Repository-owner actions before first publication

GitHub registers `workflow_dispatch` only when the workflow file exists on the
repository default branch. No default-branch change is made here. The owner must:

1. Review these local changes, then use the repository's normal reviewed PR
   process to place the identical publishing workflow on the default branch.
   Do not weaken its `hw3-milestone2` branch and SHA checks.
2. Ensure the reviewed workflow also exists unchanged on `hw3-milestone2`.
   In **Actions -> Publish immutable API image -> Run workflow**, explicitly
   select `hw3-milestone2`, never the default branch, and enter its full current
   lowercase SHA. A run dispatched from any other ref is rejected.
3. Create the `ghcr-publishing` environment, require reviewers, and restrict its
   allowed deployment branch to `hw3-milestone2` where the GitHub plan supports
   branch policies.
4. Protect `hw3-milestone2` with review, the deterministic CI check, no force
   pushes, and no direct pushes. Approval should occur only while its tip still
   equals the requested SHA; the workflow also rechecks this mechanically.
5. Permit GitHub Actions to create/write packages using the repository
   `GITHUB_TOKEN`. No PAT is required. Allow the pinned `actions/*` and
   `docker/*` actions under organization policy.
6. After the first run creates the package, confirm repository linkage and grant
   the eventual Stage 1B VM identity read-only package access. Do not make the
   package public unless separately reviewed and authorized.
7. Review the real run's manifest, summary, image ID/config equality, and digest
   before authorizing any Stage 1B consumption.

## Verification evidence

No provider credentials were used and no GHCR publication or OCI deployment was
performed.

| Command/check | Actual local result |
| --- | --- |
| Full pytest in Python 3.14/Trixie with required Nginx, htpasswd, OpenSSL, Git, and a non-root POSIX test user | `907 passed, 1 skipped in 19.38s`. The one skip was the Docker-daemon context test inside the isolated container; that test passed separately. The prior root/Git environment checks ran and passed. |
| Focused release-engineering policy suite | `25 passed, 1 skipped in 1.10s`; the skip was the same isolated-container Docker test. |
| Synthetic context test against the host Docker daemon with `REQUIRE_DOCKER_CONTEXT_TESTS=1` | Passed; `app/auth/tokens.py` and `app/auth/credentials.py` were present, while nested fake token JSON, credential JSON, env, PEM, bytecode, and cache files were absent. |
| `python -m ruff check .` | `All checks passed!` |
| `python -m mypy .` | `Success: no issues found in 106 source files` |
| `actionlint` 1.7.7 on `publish-image.yml` and `ci.yml` | Passed with no findings. |
| Local `docker build --platform linux/amd64` | Passed. Build output showed all five remote tag objects verified before the pip-install layer, followed by installed source provenance verification. Final image ID: `sha256:48e8c1087647ff54907eb0088a7fbd8beb680682daf4d4fe50682093e1f7d00e`. |
| Local container smoke test | Passed: startup, root, health, uid 10001, amd64, port 8000, OCI source/revision/created labels, provider imports, five-package provenance, and unchanged pre/post-smoke image ID. |
| Behavioral release-policy tests | Passed within the full suite: malicious/invalid input, dispatch-SHA mismatch, unauthorized/stale branch, test and smoke failure, image/config mismatch, invalid registry digest, source/secret context behavior, remote-reference drift, and installed provenance drift. |
| GHCR publication | Not performed and not claimed. |

## Agent-service integration considerations

The upcoming agent service should have its own image name, Dockerfile, smoke
contract, and manifest identity. Multi-service releases should map every service
to a separate digest-qualified reference. Agent builds must not receive API
provider credentials or broaden this API runtime. Those changes belong to Stage
1F.

## Stage 1B deployment audit

The operational `.github/workflows/deploy-oci.yml` has useful controls: strict
SSH host verification, the protected `production` environment, serialized
deployments, bounded health probes, loopback verification, real TLS checks and
gateway enforcement. It also has an intentional Milestone 1 limitation: the VM
checks out source and runs `docker compose build api`. Its tag trigger and all
of its behavior remain unchanged while the digest path is reviewed.

The development `compose.yaml` likewise remains unchanged. It builds locally,
loads `.env`, mounts `./secrets` read-only, publishes only
`127.0.0.1:8000`, and retains the 650 MB and 128-process limits. The Dockerfile
already supplies uid 10001 and `8000/tcp`. Nginx forwards only to the private
loopback port and enforces the existing Basic gateway while stripping the
gateway `Authorization` header. Existing tests cover the real Nginx config,
secret loading, route policy, port exposure, resource limits and deploy trigger.

Before Stage 1B there was no strict manifest parser, trusted artifact-origin
check, production no-build Compose file, pulled/running digest verification,
host deployment lock, previous/candidate release state, isolated registry
credential store, or rollback-ready deployment evidence.

## Digest-based deployment architecture

Stage 1B adds a separate path; it neither replaces nor calls the operational
Milestone 1 workflow:

1. `.github/workflows/deploy-image-oci.yml` is manual-only, runs only when
   dispatched from `hw3-milestone2`, and is gated by the protected
   `oci-m2-digest-deployment` environment. Its concurrency group is deliberately
   the same as the old workflow, so the old and new mechanisms cannot overlap.
2. The workflow validates the requested full SHA against both `github.sha` and
   the live branch tip. It queries a specifically selected, successful publishing
   run through the GitHub Actions API and downloads the exact manifest artifact
   from that run. It does not accept a user-uploaded manifest.
3. `scripts/validate_release_manifest.py` strictly validates the manifest and
   cross-binds it to a trusted-origin record created from that API response.
4. A non-secret bundle containing the production Compose file, validator,
   deployment script, manifest and origin record is copied through strict SSH.
5. `scripts/deploy_release.py deploy` validates all preconditions, pulls
   `repository@sha256:digest`, verifies the image, safely migrates the expected
   legacy `sandbox/api` container when present, and replaces only the API
   service with `--no-build`. It leaves the state at
   `host_verified_pending_external_checks`.
6. The Actions runner performs public TLS, gateway, redirect and public-port
   checks. Only after they pass does `deploy_release.py finalize` recheck the
   running identity and record `succeeded`.

The workflow uses no `packages: write` permission. The runner receives only
`contents: read` and `actions: read`; private image access occurs on the host
through a separately managed read-only identity.

## Production Compose contract

`compose.production.yaml` is separate from the development file. The API image
is required through `${DOCSTORE_IMAGE:?...}` and the deployment script accepts
only the validated manifest's exact `repository@sha256:digest` reference. There
is no `build` key and `pull_policy: never` prevents Compose from resolving or
fetching a different object after the script has pulled and verified the exact
digest. The start command also includes `--no-build`.

The file preserves:

- container name `document-storage-api` and `restart: unless-stopped`;
- explicit uid/gid `10001:10001`;
- the external runtime environment file;
- a read-only host secrets directory at `/app/secrets`, including the baseline
  Team 5 Google Calendar token;
- `127.0.0.1:<host-port>:8000`, with production default 8000;
- the 650 MB memory and 128-process limits.

The deployment writes a mode-0600, deployment-specific Compose interpolation
file containing only the digest reference, container name, port and absolute
runtime-file/secret-directory paths. Compose receives it through `--env-file`,
so `sudo` may apply its normal environment filtering; neither `sudo -E` nor
preservation of arbitrary variables is needed. Application credentials remain
only in the separate runtime `env_file` loaded by the service. Neither their
values nor registry credentials are in Git, the image, manifest or release
state. The single-service manifest remains intentionally simple. A later
multi-service version can add independently validated service-to-digest entries
without reintroducing host builds or mutable deployment tags.

## Manifest trust and validation model

The release manifest is untrusted JSON even though it came from Actions. The
validator limits each input to 64 KiB, requires an exact version-1 field set and
rejects unknown fields. It validates:

- a full lowercase 40-hex commit SHA;
- an exactly authorized lowercase image repository;
- SHA-256 manifest, tested configuration and registry configuration digests;
- equality of `registry_config_digest` and the smoke-tested `image_id`;
- exact `image_repository@image_digest` construction (never a tag);
- `linux/amd64`, successful smoke evidence and an RFC 3339 build time;
- positive build/publication run metadata, a common workflow run ID, and a tag
  consistent with the original build run and attempt.

Content validation alone cannot prove origin. The protected deployment workflow
therefore calls the GitHub API using its read-only token and creates a separate
trusted-origin record. It requires the publishing workflow path, manual event,
successful conclusion, `hw3-milestone2` head branch, selected SHA, repository,
run ID, run attempt and exact artifact name to agree. The host cross-binds those
values to the manifest. The workflow rechecks the live branch tip immediately
before deployment.

The origin record is not a cryptographic signature. Its trust comes from the
protected workflow, GitHub API response, environment approval and strict-SSH
transport. A compromise of repository administration, Actions, an authorized
reviewer or the host remains outside this mechanism. Image signing and
attestation are outside the current scope.

## Deployment lifecycle and verification

The host script uses a short-lived OS file mutex plus a durable reservation:

1. Reject an unresolved reservation, then validate the manifest, trusted origin
   and authorized repository and durably reserve the exact deployment ID,
   manifest identity and image configuration.
2. Validate runtime configuration, provider settings, secret directory, memory,
   release-state filesystem and Docker's actual storage filesystem. The latter
   is identified by `docker info` and checked through the corresponding safe host
   filesystem path. It does not mount the Docker data directory into an
   application container and works when no application container exists.
3. Inspect the named container. Docker permission/daemon failures fail closed;
   only an exact “no such container” response means absent. Require Compose
   service `api` and project ownership by either `sandbox` (legacy) or
   `document-storage-production`.
4. Pull and verify the exact digest/config/revision/platform. Render Compose as
   JSON with `--no-env-resolution`, then validate the effective image, no-build
   contract, uid, loopback binding, read-only secret mount and resource limits
   without rendering runtime credential values.
5. For the first legacy migration, tag the observed local image by configuration
   ID as `document-storage-rollback:legacy-<deployment-id>` and record it as the
   initial known-good baseline. No GHCR digest or revision label is required of
   that pre-existing image.
6. Durably record `replacement_started` before stopping anything. Reinspect the
   exact container ID, stop/remove only that expected owner, and start the
   candidate with `docker compose up --detach --no-build --no-deps api`.
7. Verify the actual running container's configuration ID, digest reference,
   revision, Compose ownership, uid and loopback port, then run bounded root and
   health readiness checks.
8. Persist the reservation while Actions performs public HTTPS and gateway
   checks. Finalization is accepted only for the same deployment ID, manifest,
   candidate container ID and running identity; it then advances known-good.
   Any post-replacement failure instead enters the Stage 1C rollback sequence
   below.

The public checks remain provider-independent: public health and root over
certificate-validated HTTPS, unauthenticated `GET /health/provider` rejected by
the gateway, HTTP-to-HTTPS redirect and no answer from public port 8000. Live
Dropbox, Calendar and Trello checks stay manual and use separately controlled
test credentials; deterministic deployment readiness never requires them.

When application authentication arrives, the Nginx policy must be reviewed.
The current gateway consumes and then clears `Authorization`, so it would remove
an API bearer token. Public-route and gateway tests must be deliberately updated
without weakening the loopback boundary. That is an authentication integration
change, not part of Stage 1B.

## Private GHCR authentication

The host receives the GHCR username and read token only as JSON on the encrypted
SSH standard-input stream. The token is never a command-line argument, manifest,
workflow summary or state value. The deployment script creates a mode-0700
temporary Docker configuration with a mode-0600 base64 Docker auth entry, passes
that isolated configuration explicitly to Docker, redacts credential material
from command errors, and removes the directory on every normal exit. It never
uses the operator's default Docker configuration.

The identity must have package read access only: no package write/delete,
repository administration or deployment-host write capability. GitHub and GHCR
may require additional source-repository read access for a privately linked
package; grant only what the actual package visibility requires. Tokens stay in
the protected environment as `GHCR_READ_USERNAME` and `GHCR_READ_TOKEN`, never
in the repository or VM files. A sudden process or host crash can leave OS-level
temporary data recoverable to a privileged host attacker; host security remains
required.

Docker may still be invoked through the existing narrow passwordless `sudo
docker` policy. Compose interpolation does not depend on sudo preserving process
environment variables, and the design does not require `sudo -E` or a weakened
sudoers rule.

## Release state and failure behavior

State defaults to `~/sandbox/.release-state` on the existing host:

- `known-good.json` is the only record of the current known-good release, and
  writing it is the promotion commit point;
- `history/<deployment-id>/rollback-target.json` is a write-once copy of
  known-good taken before replacement. It is the only rollback target for that
  deployment, and its hash is recorded in the attempt;
- `history/<deployment-id>/candidate-outcome.json` is a write-once record that
  the candidate failed. Once it exists the candidate cannot be promoted;
- `compatibility.key` is a host-only mode-0600 HMAC key for runtime
  fingerprints. It is not part of the collected evidence;
- `observed.json` is merely what was running when the latest attempt began;
- `previous.json` snapshots known-good for compatibility, never arbitrary
  observed state;
- `candidate.json` describes the selected release and verification phase;
- `history/<deployment-id>/attempt.json` records the attempt outcome, while
  `transitions/*.json` provides immutable, fsync-backed transition records;
  `observed-before.json`, `rollback.json` and non-secret Compose interpolation
  files retain deployment-specific evidence;
- `reservation.json` spans preparation, replacement, host readiness, external
  verification and finalization/failure;
- `current.json` mirrors the running release after a finalized promotion or a
  finalized rollback;
- `last-outcome.json` records the latest result and safe failure phase;
- `deployment.lock` is an OS lock whose ownership is released on process exit;
  the reservation, not a stale lock directory, carries interruption evidence.

Malformed evidence, missing runtime configuration, resource shortage, pull
failure, image mismatch and Compose validation failure occur before replacement;
the existing service remains untouched and no rollback runs. Once
`replacement_started` is durable, startup, identity, readiness, public HTTPS,
gateway or finalization failure automatically restores only the verified
`known-good.json` target. The reservation remains active until rollback host and
external verification complete or the state becomes `manual_recovery_required`.
An Actions cancellation handler is best-effort and is not guaranteed to run,
which is why the host reservation remains authoritative. State and errors redact
runtime credential values.

## Deployment workflow registration and owner actions

No workflow was registered, dispatched or deployed during local implementation.
Like the publishing workflow, a `workflow_dispatch` file is visible only after
the repository owner places the reviewed file on the default branch. Before the
first real deployment, the owner must:

1. Review and merge the exact Stage 1B workflow/tooling through normal policy to
   the default branch and `hw3-milestone2`; do not weaken the branch/SHA checks.
2. Create `oci-m2-digest-deployment`, require reviewers, restrict it to
   `hw3-milestone2`, and ensure the old `production` environment remains intact.
3. Add `OCI_HOST`, `OCI_USER`, `OCI_SSH_PRIVATE_KEY` and the exact
   `OCI_KNOWN_HOSTS` entry to the new environment. Reuse does not mean printing
   or copying them into repository files.
4. Create or select a deployment identity with GHCR package **Read** access and
   add `GHCR_READ_USERNAME` and `GHCR_READ_TOKEN`. Do not grant package write.
5. Ensure the host has Python 3, Docker Compose v2 with `config
   --no-env-resolution --format json`, the existing `.env` and
   `secrets` directory with restrictive modes, sufficient resources, and the
   existing narrowly scoped passwordless Docker command capability.
6. Complete a successful protected Stage 1A publication. Record its full SHA and
   publishing run ID; then manually dispatch this workflow from
   `hw3-milestone2` with exactly those values.
7. Review the manifest/origin validation, digest/config checks, public checks,
   state files and 90-day deployment evidence artifact before treating the
   release as operational.

The first real run expects the existing container to carry Compose project
`sandbox` and service `api` labels. The owner must inspect those labels and the
locally built image ID before approval. The run preserves that image under a
rollback tag, then replaces `document-storage-api`; it must therefore be
scheduled and approved as a production change. Unexpected or missing ownership
labels are refused. This local work does not perform that action.

## Stage 1B verification evidence

No GHCR publication, OCI connection or OCI deployment was performed. Synthetic
values in tests are deliberately not usable credentials. Final local command
results are recorded here after the complete regression and controlled local
registry demonstration:

| Command/check | Actual result |
| --- | --- |
| Focused manifest/deployment/workflow tests | Windows: `44 passed, 9 skipped in 3.37s`; the nine are Bash behavior cases because this Windows account cannot start its installed WSL Bash. The complete Linux run below executed those cases successfully. The deployment subset after final missing-container and interruption-recovery changes was `25 passed, 9 skipped in 4.22s`. |
| Full pytest with required Nginx checks | `958 passed, 3 skipped in 17.92s` as non-root uid 10001 with real Nginx, htpasswd, OpenSSL, Git and Bash. The read-only bind produced one expected pytest-cache warning. All real gateway tests ran. |
| Environment-specific skips | Docker was unavailable inside the isolated regression container, so the synthetic build-context test was required against the host daemon and passed (`1 passed`). The tracked executable-bit test passed separately in the real workspace (`1 passed`). The remaining Linux skip is the CI-only tool-availability guard because `REQUIRE_GATEWAY_TESTS` was unset; its underlying Nginx/OpenSSL/htpasswd suite did run and pass. |
| Ruff and full-repository mypy | Ruff: `All checks passed!`. Mypy: `Success: no issues found in 114 source files`. |
| actionlint and shellcheck where applicable | actionlint 1.7.7 passed all four workflows, including its embedded shell analysis. ShellCheck 0.10.0 passed the new deployment wrapper and existing Certbot hook. |
| Production Compose validation | Docker Compose v5.4.0 rendered JSON with `--no-env-resolution`; validation accepted its exact normalized `681574400` memory value and confirmed digest, no build, uid, loopback bind, read-only mount and process limit. The sudo-filter behavior test ran the complete deploy path with no `DOCSTORE_*` process variables and proved the non-secret interpolation file alone supplied Compose. |
| Docker image build and smoke test | Fresh `linux/amd64` build passed with image ID `sha256:ba1e106407dfb4835dddcb4a2c8d5e117549e9370d97dbca71a7951c010c4406`. Root and health returned `ok`; uid was 10001; binding was random loopback port 52109; all five provider imports and provenance entries passed; revision was `ef72cf98cc0b04cf1de38bd0bd7f4b605c1a7fdc`. |
| Disposable legacy-to-digest migration | `python scripts/demo_digest_deployment.py --confirm-local-demo --source-image document-storage-api:stage1b-local --legacy-image document-storage-api:stage1a2-local` passed. It migrated Compose project `docstore-legacy-97fc0525be`, preserved legacy image ID `sha256:48e8c1087647ff54907eb0088a7fbd8beb680682daf4d4fe50682093e1f7d00e`, deployed `127.0.0.1:60829/document-storage@sha256:f329acbc522729ecf866953fe81d0ef0667db7158ef2971f10e030ddb1f7b6d5`, and finalized the expected new config ID. Cleanup verification found no disposable containers or tags. |
| GHCR/OCI activity | Not performed. |

## Stage 1C rollback architecture

Stage 1C extends the same manifest, Compose, lock and release-state mechanism;
there is no parallel rollback system. A registry target must have an immutable
digest, exact configuration ID and expected revision. A legacy target must have
its exact observed configuration ID and preserved
`document-storage-rollback:legacy-...` tag. Neither path builds an image.

### Rollback readiness before replacement

Nothing is stopped until all of these hold. Any failure is a pre-replacement
rejection: the running service is untouched and the reservation is released.

1. The running production container matches the recorded known-good image ID,
   reference and ownership.
2. The known-good compatibility record equals the one computed for this
   deployment (see compatibility controls below).
3. The rollback image is available locally, or can be pulled by its exact
   digest, and its configuration ID, digest and revision match the record.
4. The candidate image is not the same image as the rollback target.

The first legacy migration also requires the existing checks (ownership, running
identity, non-root user, loopback binding, root and health) and requires the
legacy container's environment to equal its image defaults overlaid with the
current runtime file, which is what a rollback would give it. Variable names that
differ are reported; values are never printed or stored. The legacy baseline is
recorded only after every check passes.

With no known-good release and no existing container, the run is a first
install. Nothing is replaced and there is no rollback target, so a failure ends
in `manual_recovery_required`.

### Rollback image source

Rollback uses the local image when its identity, digest and revision verify. The
registry is contacted only when Docker reports that the exact digest reference is
absent. A local identity mismatch or inspection error fails closed. No other
image or tag is ever substituted. The legacy backup tag is never pulled. The
deployment tool has no image-prune operation.

## Release-state transitions and rollback triggers

Every reservation transition is written as a separate atomic, fsync-backed
record under `history/<deployment-id>/transitions/` before the mutable
reservation advances. Deployment IDs are single-use because any pre-existing
history directory is rejected.

The normal sequence is:

`preparing -> replacement_started -> external_verification -> finalization_in_progress -> released`

A failure after replacement follows:

`replacement_started/external_verification/finalization_in_progress -> rollback_pending -> rollback_in_progress -> rollback_external_verification -> rollback_finalization_in_progress -> released`

Three durable records decide the result. Everything else is derived from them
and rewritten safely after an interruption.

| Decision | Commit point | After it |
| --- | --- | --- |
| Candidate promoted | `known-good.json` names this deployment and identity | Recovery only rolls forward: candidate, current, attempt, last outcome, release. A later `fail` call cannot roll it back and is noted as `failure_reported_after_commit`. |
| Candidate failed | `candidate-outcome.json` exists | The candidate can never be promoted, even if the reservation still says `finalization_in_progress`. |
| Rollback succeeded | `rollback.json` is `rollback_succeeded` | Recovery only completes the remaining records. It runs no Docker command and cannot report failure. |

Automatic rollback triggers are candidate Compose startup failure, running image
identity failure, host root/health readiness failure, public HTTPS failure,
gateway/redirect/private-port enforcement failure, and finalization identity
failure. Failures before `replacement_started` clear only that attempt's
reservation and leave the old service untouched.

Rollback stops/removes only a container whose Compose service/project ownership
is expected. It tolerates an already-stopped or missing candidate. It renders
and validates the production Compose configuration, starts with `--no-build`,
then verifies exact image ID, digest/revision where applicable, ownership,
non-root user, loopback binding, root and health.

### Host recovery and external verification

`rollback.json` and `last-outcome.json` record these separately:

| Field | Values |
| --- | --- |
| `host_recovery` | `pending`, `succeeded`, `failed` |
| `external_recovery_verification` | `not_started`, `pending`, `passed`, `failed` (a public check failed), `unconfirmed` (finalization, cancellation or interruption) |

Only `rollback_succeeded` means externally verified recovery. The workflow
verifies the restored service only when the host answers
`rollback_host_verified_pending_external_checks`. If that verification or the
rollback finalization fails, the workflow calls `fail` again so the host records
`rollback_failed`. Missing targets, incompatible configuration, image failures,
invalid runtime configuration and failed readiness also end in manual recovery.
In every such case the reservation is retained, known-good is not overwritten
and the candidate's own failure record is left unchanged. The workflow summary
shows one recovery status; the host state is authoritative if the workflow was
cut off.

## Interrupted deployment recovery

The durable reservation survives SSH loss, process termination and runner
cancellation. A new deployment cannot pass it, and the OS lock prevents a
concurrent deploy or recovery process. Do not delete `reservation.json`.

From the original transferred release bundle, provide the same read-only GHCR
credentials on standard input and run:

```sh
sh .document-storage-m2/releases/<deployment-id>/scripts/run_digest_deployment.sh \
  recover .document-storage-m2/releases/<deployment-id> \
  ghcr.io/<owner>/<repository> <deployment-id>
```

Recovery binds the manifest, candidate and attempt to the same deployment ID and
identity. It completes a committed promotion or rollback first. A partly
recorded rollback failure is completed as manual recovery without retrying.
A pre-replacement interruption is recorded without rollback. Other states resume
with the preserved rollback target. Running `recover` again once the reservation
reads `manual_recovery_required` is a deliberate operator retry, after the cause
has been fixed. Repeating `recover`, `finalize` or `fail` after a terminal
promotion or rollback returns the same result.

After host recovery returns `rollback_host_verified_pending_external_checks`,
the operator must run the public HTTPS/gateway/private-port checks and call
`finalize` from the same bundle. If those checks fail, call `fail` with the
matching `--failure-kind`, keep the reservation and escalate. GitHub
cancellation handlers are useful best-effort recorders, not a guarantee.

## Rollback compatibility controls and limitations

The known-good record carries a non-secret compatibility record: production
Compose hash and contract, runtime variable names, a keyed HMAC-SHA256
fingerprint of the runtime file's non-comment lines and of every file it
references under `/app/secrets`, provider selections, paths, project, service,
container, port, platform, service set and empty database fields. Unchanged
variable names alone are not accepted as evidence. Both replacement and rollback
require an exact match.

Limitations:

- **No re-baseline operation exists.** Any change to a runtime value (including a
  credential rotation), a referenced secret file, or `compose.production.yaml`
  blocks every later digest deployment until the known-good compatibility
  evidence is re-established. Authorized re-baselining is planned for Stage 1F.
- Matching configuration shows that the old image is given what it ran with. It
  does not show that external providers still accept those credentials.
- Host-environment interpolation inside the runtime file is not part of the
  fingerprint. The legacy environment check compares plain parsed values, so
  inline comments or interpolation in the runtime file cause a rejection.
- Database schema-changing releases are not supported yet; migration
  compatibility is planned for Stage 1F. A non-null or missing
  schema or migration field rejects the release; there is no migration or backup
  reversal. The manifest cannot yet declare a schema change, so such a release
  must not be published through this path until integration adds that field and a
  backward-compatibility policy.
- Multiple services (Stage 1F) need a versioned manifest/compatibility schema and
  per-service evidence. Agent credentials need separate least-privilege mounts.
  Application authentication needs the gateway changes described above.
- An interruption between creating the reservation and writing `candidate.json`
  predates replacement but is not resolved by `recover`; it needs manual
  inspection.
- State is local to one host and is not signed. Write-once records protect
  against the tool's own mistakes, not against a privileged host user.

The operational Milestone 1 and digest workflows share an Actions concurrency
group, but operators must also avoid running the legacy mechanism manually while
a digest reservation exists. The unchanged legacy workflow does not understand
Stage 1C state and could otherwise bypass it. Retiring that workflow is a later,
explicit production decision.

## Stage 1C controlled recovery evidence

`python scripts/demo_rollback.py --confirm-local-demo` used two distinct existing
`linux/amd64` application images, a loopback-only disposable registry, unique
Compose projects/ports, synthetic runtime configuration and no provider or GHCR
credentials. In both scenarios the registry was stopped and confirmed
unreachable before rollback began. The machine-readable record is
`docs/evidence/stage1c-local-recovery.json`.

| Scenario | Actual result |
| --- | --- |
| Registry release A, failed release B | A `sha256:48e8c1...d00e` was established known-good; B `sha256:ba1e10...c4406` failed deterministically after replacement. With the registry stopped, A was restored from the verified local digest reference. Root/health passed. Host recovery took **5.106 s**. |
| Legacy local release A, failed digest release B | The legacy container's identity and environment were verified and its image preserved under a backup tag; B failed deterministically; with the registry stopped the tag was revalidated and restored without a build. Root/health passed. Host recovery took **4.820 s**. |
| Cleanup | No `docstore-*` demonstration containers, rollback tags or local-registry references remained. |

These measurements are local observations, not an SLO and not evidence of an
OCI or GHCR deployment. The demo calls `finalize` directly: public TLS/gateway
verification was not exercised and remains the protected workflow's
responsibility.

Final Stage 1C.1 validation results:

| Command/check | Actual result |
| --- | --- |
| Full regression in Linux with required Nginx (`REQUIRE_GATEWAY_TESTS=1`), non-root uid 10001, no network | `1128 passed, 1 skipped in 70.80s`. The skip is the Docker-daemon context test, run on the host below. |
| Earlier run of the same suite | `3 failed, 1125 passed, 1 skipped`: three `test_nginx_gateway.py` cases reported `certificate is not yet valid`. The unchanged gateway file then passed 193/193 three times and the full rerun passed. A container clock step is the suspected, unproven cause. |
| Rollback, interrupted-finalization, deployment and workflow tests in Linux | `201 passed in 81.11s`. |
| Docker context behavior on the host daemon | `1 passed in 3.74s` with `REQUIRE_DOCKER_CONTEXT_TESTS=1`. |
| Ruff and full mypy (Linux and Windows) | Ruff: `All checks passed!`; mypy: `Success: no issues found in 116 source files`. Linux mypy first failed on the `msvcrt` calls already present in Stage 1B; their type-ignores were added. |
| actionlint 1.7.7 and ShellCheck 0.10.0 | All four workflows passed, including embedded ShellCheck; the deployment wrapper and Certbot hook passed. |
| Windows deployment tests | Three older workflow cases fail on this Windows host because their fake `gh` script is written with CRLF; they failed before these changes and pass in Linux. |
| `demo_digest_deployment.py` | Passed. Its default source image changed, because redeploying the rollback target's own image is now rejected. |
| Registry/OCI activity | No GHCR publication, OCI connection or production deployment occurred. |

Stage 1C is implementation-complete locally. Production use remains blocked on
the Stage 1A publication and the repository-owner/environment configuration
listed above. Controlled deployment and rollback testing (1D) and disposable
environment recovery (1E) are covered only in part, by the local tests and
demonstrations above; their cloud evidence is pending. Multi-service deployment,
database migration compatibility and authorized re-baselining belong to Stage 1F.
See [the stage status](HW3-M2-INFRASTRUCTURE-AUDIT.md#12-stage-1-status).
