# HW3 Milestone 2 release engineering (Stages 1A.2 and 1B)

## Scope and baseline

This work starts from the production-verified commit
`483e58ca934857cd6d615632a0aec3dab0b7be92`. Stage 1A adds the local-to-GHCR
release path; Stage 1B adds a separate digest-consumption mechanism. Local
implementation does not deploy, change the OCI VM, change the `deploy-oci-*`
trigger, publish a package, or implement authentication, databases, agents,
clients or automatic rollback. The existing OCI workflow remains unchanged.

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
provider credentials or broaden this API runtime. Those changes belong to later
stages.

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
reviewer or the host remains outside this mechanism. Future signing or GitHub
artifact attestations could strengthen that boundary.

## Deployment lifecycle and verification

The host script uses a short-lived OS file mutex plus a durable reservation:

1. Reject an unresolved reservation, then validate the manifest, trusted origin
   and authorized repository and durably reserve the exact deployment ID,
   manifest identity and image configuration.
2. Validate runtime configuration, provider settings, secret directory, memory,
   release-state filesystem and Docker's actual storage filesystem. The latter
   is identified by `docker info` and probed read-only through the already
   running application image before the candidate pull.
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

- `known-good.json` is the only rollback-authoritative release identity;
- `observed.json` is merely what was running when the latest attempt began;
- `previous.json` snapshots known-good for compatibility, never arbitrary
  observed state;
- `candidate.json` describes the selected release and verification phase;
- `history/<deployment-id>/attempt.json` records every durable transition, while
  `observed-before.json` and the non-secret Compose interpolation file retain
  deployment-specific evidence;
- `reservation.json` spans preparation, replacement, host readiness, external
  verification and finalization/failure;
- `current.json` mirrors known-good and changes only on successful finalization;
- `last-outcome.json` records the latest result and safe failure phase;
- `deployment.lock` is an OS lock whose ownership is released on process exit;
  the reservation, not a stale lock directory, carries interruption evidence.

Malformed evidence, missing runtime configuration, resource shortage, pull
failure, image mismatch and Compose validation failure occur before `compose up`;
the existing service remains untouched and the outcome says so explicitly. Once
replacement starts, identity or readiness failure is recorded but Stage 1B does
not automatically restore known-good. A handled failure releases the reservation
and a later deployment may replace the failed candidate without promoting it.
An abrupt interruption leaves the durable reservation and last attempt phase in
place, so another deployment or future rollback is refused. After confirming no
deployment process is active and reviewing the attempt/container identity, an
operator records `workflow_interrupted` through the same bound `fail` entry point;
there is no force-clear option. External HTTPS, gateway, public-port and
finalization failures use that operation as well. An Actions cancellation
handler is best-effort and is not guaranteed to run, which is why the host
reservation remains authoritative. State and errors redact runtime credential
values.

Stage 1C can restore the legacy baseline without rebuilding: read the applicable
history entry's `known_good_before.local_backup_tag` and `image_id`, verify the
tag still resolves to that exact ID, remove only the failed expected owner, and
create the service from that local tag using the recorded runtime configuration.
Stage 1B deliberately records the material but does not perform this rollback.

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

## Stage 1C and service-integration boundary

Stage 1C must turn `known-good.json` and per-deployment history into a carefully
authorized rollback action, verify that a prior digest or legacy local backup tag
is still available and compatible, serialize rollback
with deployment, re-run identity/readiness/public checks, and record rollback as
a new outcome. It must define behavior for a failed candidate that is already
running; Stage 1B intentionally makes no automatic decision.

The upcoming API authentication, agent and database work must not smuggle builds
or migrations into this host script. Each new service needs its own digest,
config identity, non-root/runtime checks and manifest entry. Database migrations
need an explicit compatibility and rollback policy before application
replacement. Agent provider credentials need separate mounts and scopes. A
future multi-service Compose file can extend this verified-digest mechanism, but
atomic cross-service release semantics require a reviewed schema version rather
than optional fields added to version 1.

The local Stage 1B mechanism is implementation-complete but not production-ready
to execute until the owner configuration above is complete and a real protected
Stage 1A run supplies the first GHCR manifest. Stage 1C is not implemented.
