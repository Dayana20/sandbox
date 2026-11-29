# HW3 Milestone 2 release engineering (Stage 1A.2)

## Scope and baseline

This work starts from the production-verified commit
`483e58ca934857cd6d615632a0aec3dab0b7be92`. It adds a local-to-GHCR release
path but does not deploy, change the OCI VM, change the `deploy-oci-*` trigger,
publish a package during development, or implement Stage 1B, authentication,
databases, agents, or clients. The existing OCI workflow remains unchanged.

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

Stage 1B must validate this schema, expected repository and commit, require
`registry_config_digest == image_id`, authenticate with read-only package access,
and deploy `image_reference`. It must not rebuild or deploy a tag.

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

## Stage 1B readiness

The local Stage 1A.2 implementation is ready for another code review. Stage 1B
is not ready to execute until the owner completes workflow registration and
environment/package configuration and an approved real run produces a validated
GHCR digest and manifest. The live deployment remains on the unchanged,
operational workflow in the meantime.
