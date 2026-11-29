# HW3 Milestone 1: verification evidence

The composed operation is `POST /workflows/meeting`: it creates a calendar event (calendar vertical), saves a notes document for it (storage vertical, ours), and opens a follow-up issue (issue tracker vertical). Design: [DESIGN.md](../DESIGN.md).

## What kind of evidence is where

Four kinds of result are in this file, and they prove different things. Do not read one as another.

1. **Sections 1–4: development runs on Nov 18, 2026.** Run directly against the application (not through Nginx) from a development machine, with real Dropbox and, in 1b and 1c, the real Calendar and Trello.
2. **Section 5a: what was observed from outside the VM on Nov 28, 2026**, on the *older* deployment, before the changes in this revision. It shows that HTTPS access worked. It does not show that this revision works or is deployed.
3. **Section 5b: local tests of this revision.** Automated tests on a development machine, including a real Nginx with a throwaway certificate and made-up logins. They show that the committed configuration behaves as intended. They say nothing about the live VM, and no live provider was called.
4. **Sections 5c and 5d: verification of the deployed revision.** The procedure and the fields to fill in. **Nothing in 5c or 5d has happened yet.** Every field is `PENDING` until someone runs the procedure on the live service and writes down what they saw.

Sections 1–4 ran on Nov 18, 2026: sections 1–4 on branch `shini/hw3-workflow` (on top of `hw3-milestone1` at `8af9112`); sections 1b and 1c on `hw3-milestone1` at `b9a6547` after it merged. Storage was **real Dropbox** in every run; section 1c uses the real calendar and issue tracker too. Ids are from test data that was deleted afterwards; no credentials appear here.

## How to run it

### Against the deployed API

The API is at `https://129.80.227.209` (setup and operation in [DEPLOYMENT.md](DEPLOYMENT.md)). Use HTTPS with certificate checking on, never `curl -k`. `/`, `/health`, `/docs` and `/openapi.json` are open; **everything else needs a login** (HTTP Basic, from the team; see "Granting access" in DEPLOYMENT.md). `-u <your login name>` makes curl ask for the password, so it stays out of your shell history and out of this file.

```bash
API=https://129.80.227.209
curl -i "$API/"
curl -i "$API/health"
curl -i -u <your login name> "$API/health/provider"
curl -i -u <your login name> -X POST "$API/workflows/meeting" \
  -H "Content-Type: application/json" \
  -d '{"title": "HW3 deployed test", "start": "2026-12-01T15:00:00-05:00", "end": "2026-12-01T15:30:00-05:00"}'
```

The workflow creates a real Google Calendar event, Dropbox document and Trello card for our test accounts. Delete them afterwards: `curl -u <your login name> -X DELETE "$API/files?path=/meetings/<event id>.md"`, and the event and card in Google Calendar and Trello. The full procedure with expected results is section 5c.

### Locally

```bash
# Python 3.14, from the repo root
pip install -r requirements.txt
# .env: DROPBOX_APP_KEY, DROPBOX_APP_SECRET, DROPBOX_REFRESH_TOKEN
# Choose the implementations (default: fake for both):
#   CALENDAR_IMPL=fake | team5   (team5 needs TEAM5_TOKEN_FILE)
#   TRACKER_IMPL=fake  | team4   (team4 needs TRELLO_API_KEY, TRELLO_TOKEN, TRELLO_LIST_ID)
uvicorn app.main:app --port 8000

curl -i -X POST http://127.0.0.1:8000/workflows/meeting \
  -H "Content-Type: application/json" \
  -d '{"title": "Design review", "start": "2026-11-20T15:00:00-05:00", "end": "2026-11-20T15:30:00-05:00"}'
```

`start` and `end` must be RFC 3339 with an offset; the title can be at most 245 characters so the issue title `Follow up: <title>` fits Team 4's 256-character limit.

## 1. Workflow across all three verticals

`CALENDAR_IMPL=fake`, `TRACKER_IMPL=fake`, real Dropbox:

```
HTTP/1.1 201 Created
{"event":{"id":"792f07d875d540208db1098ef6990515","title":"HW3 test meeting","start":"2026-11-20T15:00:00-05:00","end":"2026-11-20T15:30:00-05:00"},
 "document":{"id":"id:QqRAUO3-OU4AAAAAAAAGKA","name":"792f07d875d540208db1098ef6990515.md","path":"/meetings/792f07d875d540208db1098ef6990515.md","size":150,"modified_at":"2026-11-18T20:58:16Z","etag":"0166093451cf55e0000000391630f83","type":null},
 "issue":{"id":"b9aa4603d2a641eeadb1edb59a5ea8f5","title":"Follow up: HW3 test meeting"}}
```

The document really is in Dropbox (`GET /files/download?path=/meetings/792f07d8….md`):

```
# HW3 test meeting

- Start: 2026-11-20T15:00:00-05:00
- End: 2026-11-20T15:30:00-05:00
- Calendar event: 792f07d875d540208db1098ef6990515
```

Bad input is refused before any provider is called (time without an offset):

```
HTTP/1.1 400 Bad Request
{"error":{"code":"invalid_request","message":"title, start and end must be a non-empty title and RFC 3339 times with an offset, with end after start"}}
```

### 1b. With Team 4's real Trello implementation

Same request on `hw3-milestone1` at `b9a6547`, with `TRACKER_IMPL=team4` and valid Trello settings for our test board (`CALENDAR_IMPL=fake`, real Dropbox):

```
HTTP/1.1 201 Created
{"event":{"id":"5ea6353ac0564767a27972bd96128f5a","title":"HW3 live test","start":"2026-11-20T15:00:00-05:00","end":"2026-11-20T15:30:00-05:00"},
 "document":{"id":"id:QqRAUO3-OU4AAAAAAAAINA","name":"5ea6353ac0564767a27972bd96128f5a.md","path":"/meetings/5ea6353ac0564767a27972bd96128f5a.md","size":147,"modified_at":"2026-11-18T22:08:01Z","etag":"01660943e8f91070000000391630f83","type":null},
 "issue":{"id":"6afe21c1da6f219b72798d76","title":"Follow up: HW3 live test"}}
```

The issue id is a real Trello card id. Reading it back through Team 4's provider (`get_issue`) returned the title `Follow up: HW3 live test`. The card and the Dropbox document were then deleted.

### 1c. All three real implementations

Same request on `hw3-milestone1` at `b9a6547` with **every vertical real**: `CALENDAR_IMPL=team5` (Team 5's package, Google Calendar, our own test Google account authorized with `python -m team5_calendar.authorize`), `TRACKER_IMPL=team4` (Team 4's package, our Trello board) and our Dropbox:

```
HTTP/1.1 201 Created
{"event":{"id":"35s47dnsl44qchkmds3ob6c44c","title":"HW3 full live test","start":"2026-11-20T15:00:00-05:00","end":"2026-11-20T15:30:00-05:00"},
 "document":{"id":"id:QqRAUO3-OU4AAAAAAAAINg","name":"35s47dnsl44qchkmds3ob6c44c.md","path":"/meetings/35s47dnsl44qchkmds3ob6c44c.md","size":146,"modified_at":"2026-11-18T22:26:34Z","etag":"016609480e970320000000391630f83","type":null},
 "issue":{"id":"6afe261a4d1389917f8cac45","title":"Follow up: HW3 full live test"}}
```

Each item was then read back through its own provider:

```
Google Calendar event: HW3 full live test 2026-11-20T15:00:00-05:00   (Team 5 calendar.get)
Trello card: Follow up: HW3 full live test                            (Team 4 get_issue)
Dropbox doc first line: # HW3 full live test                          (Dropbox files_download)
```

The same three items as they appeared in each service before cleanup (cropped to the item):

| Google Calendar (Team 5) | Trello (Team 4) | Dropbox (ours) |
| --- | --- | --- |
| ![Event in Google Calendar](images/hw3-m1-calendar.png) | ![Card on the Trello board](images/hw3-m1-trello.png) | ![Notes document in Dropbox](images/hw3-m1-dropbox.png) |

All three were deleted afterwards. The credentials (Google token file, Trello key and token) live outside the repository and are not shown here.

## 2. Switching implementations through configuration

Same code, same request; only environment variables change. With a real implementation selected but not configured, the request fails with `503` **before any step runs** (nothing in Dropbox afterwards):

```
TRACKER_IMPL=team4, Trello settings empty
HTTP/1.1 503 Service Unavailable
{"error":{"code":"provider_not_configured","message":"Required when TRACKER_IMPL=team4: TRELLO_API_KEY, TRELLO_TOKEN, TRELLO_LIST_ID"}}

CALENDAR_IMPL=team5, TEAM5_TOKEN_FILE empty
HTTP/1.1 503 Service Unavailable
{"error":{"code":"provider_not_configured","message":"TEAM5_TOKEN_FILE is required when CALENDAR_IMPL=team5"}}
```

Run 3 below also uses `TRACKER_IMPL=team4`: Team 4's real Trello package, selected only by configuration.

## 3. Handling a dependency failure

`CALENDAR_IMPL=fake`, `TRACKER_IMPL=team4` with an **invalid** Trello key and token, real Dropbox. The calendar event and the Dropbox document were created, then Team 4's package called Trello, which refused:

```
HTTP/1.1 403 Forbidden
{"error":{"code":"permission_denied","message":"Issue tracker create_issue failed; earlier steps were undone"}}
```

Afterwards `GET /files?path=/meetings` returned `[]`: the document that had been written to Dropbox was deleted again. The event was deleted too (the fake calendar lives in memory, so that part is checked by `test_issue_tracker_refusal_undoes_event_and_document`). The server log has one line, with no title or path:

```
request_failed operation=create_meeting error=permission_denied status=403 provider=yes request_id=96dca6fc24c64285a737bac8c884ddda
```

## 4. Automated tests

`tests/test_workflow_meeting.py` (17 tests, no network) covers: success across all three, the 245-character title edge, five kinds of bad input creating nothing, each step failing (calendar unavailable, storage refused, issue tracker refused), an unknown issue-tracker outcome reported as "may have completed", an undo that itself fails being named in the error, implementation selection by configuration, and no title in the failure log.

```
pytest      580 passed
ruff check  All checks passed
mypy app    no issues found in 41 source files
```

## 5. Deployed run

### 5a. Observed from outside on Nov 28, 2026 (older deployment, not this revision)

These four requests were made from a Windows laptop outside the VM, with TLS certificate verification on. They were made against the deployment that was running before this revision (commit `1067a2f`), so they show that Nginx and the certificate worked, and nothing about PR #57 or the changes after it:

| Request | Result |
| --- | --- |
| `GET https://129.80.227.209/health` | 200, `{"status":"ok"}` |
| `GET https://129.80.227.209/health/provider` | 200, `{"status":"ok"}` |
| `GET https://129.80.227.209/docs` | 200 |
| `GET https://129.80.227.209/` | 404, a structured API error |

On the same day the VM was also checked directly: Nginx listens on 80 and 443 and forwards to `127.0.0.1:8000`, the container was bound to `127.0.0.1:8000`, and the Let's Encrypt certificate `docstore-ip` for the IP address expires on Dec 5, 2026 (see [DESIGN.md](../DESIGN.md), Deployment). Note what changes once this revision is deployed: `/health/provider` stops being open (it will answer 401 without a login) and `/` answers 200.

### 5b. Local tests of this revision (no live service, no provider)

Run on a development machine on Nov 28, 2026, on branch `yashwanth-hw3-secure-deployment`. They need no Dropbox, Calendar or Trello credentials.

```
Windows, Python 3.14 virtualenv (no Nginx on this machine, so the gateway tests skip here):
  python -m pytest -q          686 passed, 196 skipped in 11.63s
                               skips: 193 need nginx/openssl, 1 needs a POSIX sh,
                               1 runs only when REQUIRE_GATEWAY_TESTS=1,
                               1 needs a non-root POSIX user
  ruff check .                 All checks passed
  mypy app                     Success: no issues found in 43 source files
  mypy .   (what CI runs)      Success: no issues found in 105 source files

Ubuntu 24.04 (WSL), Nginx 1.24.0, REQUIRE_GATEWAY_TESTS=1 as the CI job sets it:
  pytest tests/test_nginx_gateway.py tests/test_infra_files.py tests/test_deploy_workflow.py
    run as root              268 passed, 1 skipped in 16.38s
                             (git, as root, will not read this Windows-owned repo, so the
                             executable-bit check skips)
    run as an ordinary user  269 passed in 9.50s
                             (what a CI runner is; the executable-bit check ran)

Other checks, same day, still with no provider credentials:
  docker compose config   exit 0, using a temporary copy of .env.example that was deleted
                          afterwards. Port 8000 published on host_ip 127.0.0.1, /app/secrets
                          mounted read-only, mem_limit 681574400 (650 MiB), pids_limit 128.
                          The service is not read-only.
  docker build            document-storage-api:smoke
                          sha256:9d2379064df9be46d70824b713c16908b03687f7f75eb925abb1b83f24a51a32
                          built 2026-11-28T22:33:11Z. Engine 29.7.2.
  container smoke         one offline container, then removed. It is not a deploy.
                          GET / 200 with the four root fields; GET /health 200 {"status":"ok"};
                          HEAD /health 200 with an empty body; a download of a named document
                          returned 503 and the access line recorded route=/files/download,
                          method, status, duration_ms and request_id, with no document name
                          and no token. Process uid 10001 (appuser). Port publish
                          127.0.0.1:18080 only. The synthetic token file was readable.
                          Calendar and tracker were the fakes. No Dropbox call.
  shellcheck + dash -n    clean on infra/certbot/reload-nginx.sh (no CR bytes)
  shellcheck + bash -n    clean on all three deploy-oci.yml steps and the remote script
  Secret permissions      tried on Linux in a throwaway directory with real user ids: a root-owned 0711
                          directory with a 10001-owned 0400 file is readable by 10001 and by no other
                          user; a mode-700 directory owned by the deploy user is refused to 10001
```

What they cover, and what they do not:

- **Gateway** (`tests/test_nginx_gateway.py`): the committed `infra/nginx/document-storage.conf` started in a real Nginx on loopback with a temporary certificate, a stub in place of the API, and made-up logins. Public URLs open; `HEAD` is open only for `/` and `/health`; every protected route refused without a login (401) and allowed with one; spelling variants of the public URLs (`//health`, `/health/`, `/%68ealth`, `/health/../files`, upper case) still need a login; the `Authorization` header never reaches the API; the access log records the path and not the query string or the password; the certificate challenge is served on port 80; HTTP redirects to HTTPS; TLS 1.2 and 1.3; a body over 151 MiB is refused and a body over the old 50 MiB is not; a missing password file refuses every protected request; adding and removing a login works without a reload.
- **Routes** (`tests/test_gateway_routes.py`): every route the application has is classified as open or protected on purpose.
- **Root endpoint** (`tests/test_root.py`): 200, the four fields, listed in OpenAPI, and no provider is touched.
- **Files** (`tests/test_infra_files.py`, `tests/test_secret_mount.py`, `tests/test_deploy_workflow.py`): Compose publishes 8000 on `127.0.0.1` only; the ignore files exclude `.env` and `secrets`; the cron line and hook are exactly as verified; the hook is LF, executable and valid shell; the secret directory is mounted read-only; Team 5's loader reads a made-up token file; the deploy workflow reports success only after its checks and does not weaken SSH host checking or touch Nginx, the firewall or certificates.
- **Not covered here:** Nginx or Certbot on the actual VM, the real certificate, real logins, the real firewall rules, any provider, and the deploy workflow running on GitHub. The local container smoke used a throwaway image and fake providers. These are what 5c is for. A one-time check that eight broken copies of an earlier gateway config were caught was not repeated after the logging and body-limit edits.

### 5c. Verifying the deployed revision (procedure)

Run it from a machine **outside** the VM, after the deploy. Record what you saw in 5d. Use `API=https://129.80.227.209`, and `-u <your login name>` where a login is needed.

1. **Root endpoint.** `curl -i "$API/"`. Expect 200 and `{"service":...,"status":"ok","docs":"/docs","health":"/health"}`. `curl -I "$API/"` expects 200 and an empty body.
2. **Public health.** `curl -i "$API/health"`. Expect 200 and `{"status":"ok"}`. `curl -I "$API/health"` expects 200 and an empty body.
3. **Swagger.** Open `$API/docs` in a browser. The page loads without a login; `$API/openapi.json` returns 200 and lists `/` and `/workflows/meeting`.
4. **Protected routes refuse an unauthenticated caller.**
   ```bash
   curl -i "$API/health/provider"
   curl -I "$API/health/provider"
   curl -i "$API/files?path=/"
   curl -i -X POST "$API/workflows/meeting" -H "Content-Type: application/json" -d '{}'
   ```
   Expect `401` each time, with `WWW-Authenticate: Basic realm="Document Storage API"`. None of these reaches the providers.
5. **Authenticated provider health.** `curl -i -u <your login name> "$API/health/provider"`. Expect 200 and `{"status":"ok"}`.
6. **Authenticated composed workflow.** The `POST /workflows/meeting` command above. Expect `201` with an `event`, a `document` and an `issue`. Write down the three ids (ids only).
7. **The Dropbox document exists.** `curl -u <your login name> "$API/files/download?path=/meetings/<event id>.md"` prints the notes (title, times, event id).
8. **The Google Calendar event exists.** In the Calendar test account, find the event titled `HW3 deployed test` on 2026-12-01 at the given time.
9. **The Trello card exists.** On the test board's list, find the card `Follow up: HW3 deployed test`.
10. **Network exposure.** `curl -m 5 http://129.80.227.209:8000/health` fails (refused or timed out), and `curl -i http://129.80.227.209/health` returns a 301 to `https://`.
11. **Clean up everything the run created, and check.**
    ```bash
    curl -i -u <your login name> -X DELETE "$API/files?path=/meetings/<event id>.md"     # 204
    curl -i -u <your login name> "$API/files/metadata?path=/meetings/<event id>.md"       # 404
    ```
    Delete the event in Google Calendar and the card in Trello, and look again to confirm both are gone.

### 5d. Results for the deployed revision

**Pending: nothing below has been done.** Each field stays `PENDING` until the person who did it fills it in with what they actually saw. Do not copy results from sections 1–4 or 5a here.

- Final deployment tag: `PENDING`
- Deployed commit SHA: `PENDING`
- GitHub Actions workflow run (URL and result): `PENDING`
- Deployment timestamp: `PENDING`
- Procedure results, steps 1–11 (status and the ids): `PENDING`
- Consumer test results (which consumer, which calls, what came back): `PENDING`
- Independent teammate verification (who, when, which steps, what they saw): `PENDING`
- Test artifact cleanup confirmation (Dropbox document, Calendar event, Trello card, each checked gone): `PENDING`
