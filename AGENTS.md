# AGENTS.md

Guide for anyone (teammate or AI coding tool) changing this repo. Setup and endpoint docs are in [README.md](README.md).

## What this service is

A FastAPI service for storing documents. Callers upload, read, move and delete files. Dropbox is the provider, but the app only talks to Dropbox through one interface.

## Code map

- `app/main.py` - creates the FastAPI app, maps our errors to JSON responses (`ERRORS`), adds `X-Request-ID` and logs every failed request
- `app/api/router.py` - includes every route module
- `app/api/routes/` - one file per feature: `upload.py`, `replace.py`, `read.py`, `update.py`, `delete.py`, `health.py`, `root.py` (`GET /`, a static answer that calls no provider)
- `app/providers/base.py` - `DocumentStorage`, the interface routes depend on
- `app/providers/dropbox/` - the Dropbox implementation:
  - `client.py` creates the Dropbox SDK client from `.env`, preferring the refresh token over a short-lived access token
  - `storage.py` has `DropboxStorage`, one method per operation
  - `error_mapping.py` turns Dropbox errors into our errors and logs the original Dropbox error (`@logs_dropbox_errors`)
- `app/cache/` - `CachedDocumentStorage`, a Redis metadata cache that wraps any `DocumentStorage`, and the Redis client factory
- `app/idempotency/` - upload `Idempotency-Key` support, independent of the provider: `IdempotencyService` (state machine), `RedisIdempotencyStore`, and the Redis client factory
- `app/dependencies.py` - `get_document_storage()`, which hands a `DropboxStorage` (wrapped in `CachedDocumentStorage` when `REDIS_URL` is set) to the routes, and `get_idempotency_service()`. The Dropbox client is created once and shared (`get_dropbox_client()`)
- `app/validation.py` - `validate_path()`, the path check every route uses
- `app/errors.py` - our errors (`FileNotFoundError`, `FileConflictError`, `InvalidRequestError`, `PermissionDeniedError`, `ProviderError`) and the `Idempotency*` errors for upload keys, which are not storage errors and have their own handler in `app/main.py`
- `app/models/file.py` - `FileResource`, the response returned by file endpoints
- `infra/nginx/document-storage.conf` - the Nginx gateway on the VM: TLS, the Basic login for everything except four public GETs and the routes the application signs in itself, which headers reach the API and the agent, and the proxy to `127.0.0.1:8000` and `:8001`. `infra/nginx/document-storage-domain.conf` is the same server under the domain name; the two must stay in step `infra/certbot/` has the certificate renewal cron file and reload hook. Operators install these by hand ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)); the deploy workflow never touches them
- `tests/fakes.py` - `FakeDocumentStorage`, an in-memory stand-in for Dropbox
- `app/observability/` - metrics (`catalog.py` is the metric dictionary, served on `GET /metrics`), JSON events with an allow list of fields (`events.py`), provider call timing, and the operator stop switches (`controls.py`). See [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md)
- `scripts/observability/` - the operations view (`status.py`), the alert checker (`alerts.py`), the load test (`load_test.py`) and a fake stack for load tests (`fake_stack.py`)
- `tests/gateway_routes.py` - which routes the gateway leaves open. `tests/test_gateway_routes.py` fails when the app has a route that is not listed here
- `tests/test_nginx_gateway.py` - runs the real `infra/nginx` config in a real Nginx with a throwaway certificate (needs `nginx` and `openssl`; skipped without them, but CI requires them)
- `tests/integration/` - tests that call real Dropbox

## Rules

- Routes only use `DocumentStorage`. They never import `dropbox` or `DropboxStorage`.
- Routes check every path with `validate_path` from `app/validation.py` before calling storage. Don't write a route-specific path check.
- Routes get storage with `Depends(get_document_storage)`. Don't create a Dropbox client inside a route.
- Only code in `app/providers/dropbox/` calls the Dropbox SDK.
- Dropbox errors must be turned into `app/errors.py` errors before they leave `DropboxStorage`, raised `from` the Dropbox exception. Put `@logs_dropbox_errors` on every `DropboxStorage` method.
- Idempotency lives in `app/idempotency/`, never in `DropboxStorage` or the `DocumentStorage` interface. It fails closed: with an `Idempotency-Key` and no usable Redis, the upload must not run.
- Keep the API's port private. `compose.yaml` publishes it on `127.0.0.1:8000` only; public traffic comes through Nginx on 443, which holds the login. Never publish it as `8000:8000` and never open port 8000 in OCI or the VM firewall. The API has no caller authentication of its own.
- A new route is protected by the gateway login by default. If it must be public, add it to `PUBLIC_ROUTES` in `tests/gateway_routes.py` and to the `map` in `infra/nginx/document-storage.conf`. If the application signs the caller in itself (session cookie plus CSRF, or a Bearer token), add it to `APP_AUTH_ROUTES` and to the same `map`, make the handler refuse an anonymous caller, and add it to `BEARER_ROUTES` and the second map only if a terminal client sends a Bearer token to it. Say why in the PR. Otherwise add it to `PROTECTED_ROUTES`. `tests/test_gateway_routes.py` walks the application as a production start builds it and fails on a route nobody classified.
- Never log file paths, tokens, file contents, Dropbox's free-text messages or raw idempotency keys. The access line (`app.access`) records the method, route template, status, duration and request id, not the query string. Uvicorn's access log stays disabled (`uvicorn.access`, and `--no-access-log` in the image) because it prints the raw URL. Nginx's `log_format docstore` follows the same rule. Do not log `$request` or `$request_uri`.
- Metric labels take fixed values only: a route template, an outcome, a provider or tool name. Never an id, user, path, URL or message; correlation ids go in log events (`app/observability/events.py`), whose fields are on an allow list.
- Telemetry never fails a request and never calls a provider. A new route is counted by the middleware automatically; a new provider call in a workflow should be timed with `app/observability/providers.py`.
- File endpoints return `FileResource`, never raw Dropbox objects.
- Don't overwrite or auto-rename files. Uploads and moves onto an existing path return `409`.
- Never commit `.env`, tokens or keys.

## Commands

    pip install -r requirements.txt
    uvicorn app.main:app --reload       # API at http://127.0.0.1:8000/docs
    pytest                              # fast tests, no Dropbox needed
    pytest tests/integration -v         # real Dropbox, needs .env
    ruff check .                        # lint
    mypy app                            # type check

## Tests

- Route tests replace Dropbox with `FakeDocumentStorage` using `app.dependency_overrides[get_document_storage]`.
- `DropboxStorage` is tested with a mocked Dropbox client, so no network is needed.
- Integration tests skip themselves when no Dropbox credentials are set, write under `/integration-tests/`, and delete what they create.

## Adding an endpoint

1. Add the method to `DocumentStorage` in `app/providers/base.py` if it is new.
2. Implement it in `DropboxStorage` and `FakeDocumentStorage`.
3. Add a route file in `app/api/routes/` and include it in `app/api/router.py`. List the errors it can return with `responses=error_responses(...)` from `app/api/responses.py`, so `/docs` matches the README.
4. Add route tests, a mocked Dropbox test and an integration test.
5. Document the endpoint in README.md.

## Contributing

The full workflow (review, merge, releases) is in [docs/WORKFLOW.md](docs/WORKFLOW.md).

- Branch off `milestone-3`, open a PR into `milestone-3`. Don't push to it directly. Don't merge anything into `main`, `yashwanth` or the `milestone-*-base` branches; they hold the submitted milestones.
- A teammate reviews and someone other than the author merges.
- Keep each PR to one feature. Don't mix in unrelated changes.
- `pytest`, `ruff check .` and `mypy app` must pass before merging. CI runs all three.
- Say in the PR description if you used AI help.
