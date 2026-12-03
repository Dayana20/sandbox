# Gateway authentication for Milestone 2

Written 2026-12-02 on branch `yashwanth-hw3-m2-gateway-auth`, from `hw3-milestone2` at `14c9c9c` (PRs #87, #88, #98 and #92
merged) with the domain gateway of PR #100 merged in, because the two Nginx files have to change together. **Nothing here has
been deployed or run on a VM.** The lab and production were not contacted. Every command in the checklist is written, not
run, and is marked so.

| | State |
| --- | --- |
| Gateway: one authentication map, Bearer forwarding on the routes that use it, cookie and CSRF pass-through, both names | **Done**, tested in a real Nginx 1.24.0 (the production version) |
| Trusted proxy: `FORWARDED_ALLOW_IPS` as an explicit setting, wildcard refused at release time | **Done**; the address itself is a lab fact, found and proved by the checklist |
| Lab configuration templates, secure handling, checklist, rollback, verification script | **Done** |
| API sign-in through the gateway (browser session, terminal-client Bearer token) | **Ready for the disposable lab**, behind the gates in section 6 |
| Agent runs in production mode | **Built** (section 4, "The change"): tested through the real Nginx, API and agent; not yet run on the lab |
| Real Slack, Dropbox, Trello and Google sign-in | **Not tested anywhere.** Hand checks on the lab (section 6, stage C) |

## 1. What the gateway does now

`infra/nginx/document-storage.conf` has **one** map of who is asked for the gateway's Basic login, and two more that
depend on it. The former opt-in `slack-auth-map.conf` was a *replacement* for the one map, so it is folded into the
config rather than installed beside it (two maps of one variable is a startup error); Dayana's route list is kept
exactly and the five agent run routes are added.

| Kind | Routes | Who answers an anonymous caller |
| --- | --- | --- |
| **Public** | `GET` `/`, `/health`, `/docs`, `/openapi.json`; `HEAD` `/` and `/health` | Anyone is served |
| **Signed in by the application** (no gateway login asked) | Slack sign-in and logout, `/v1/me`, `/v1/whoami`, `/v1/projects`, the terminal client's login and credential routes, the provider connection and callback routes, the list picker, `/v1/workflows...`, `/v1/proposals...`, and the five agent run routes | The **API** (or the **agent**) refuses with `401` JSON, or `403` for a missing CSRF token or the wrong origin |
| **Gateway login** (Basic) | Everything else: `/files...`, `/health/provider`, `/health/storage`, `/health/ready`, `/metrics`, `/redoc`, the legacy `/workflows/meeting`, the agent's own `/health`, `/metrics` and `/docs`, and any route added later | The **gateway** (`401` with `WWW-Authenticate: Basic`) |

The match is on the request exactly as sent (`$request_method:$request_uri`), not on Nginx's cleaned-up path, so `//v1/me`,
`/v1/me/`, `/%76%31/me`, `/v1/workflows/../files`, `/v1/workflows/abc%2f..%2ffiles` and the like are not the exempt route and
get the login box. An id in a path is limited to letters, digits, `_` and `-`. `tests/test_nginx_gateway_auth.py` runs 63
spellings of the application routes, with and without a Bearer token or a cookie, on both names.

### What reaches the application

| Header | Rule |
| --- | --- |
| `Authorization: Basic ...` (the gateway login) | **Never forwarded**, on any route, even when it is valid |
| `Authorization: Bearer sfcli_<43 characters>` | Forwarded **only** on the routes that use a Bearer token: `/v1/whoami`, `/v1/projects`, `GET /v1/connections/trello/lists`, `POST /v1/workflows`, `GET` workflow, workflow cancel, `GET` proposal, proposal decision, `POST /v1/auth/cli/logout`, and the five agent run routes. These are the routes whose handler uses `get_api_user`; a test checks it against the code. Anywhere else the header is dropped |
| `Authorization: Bearer dev:...`, a malformed or longer or shorter token, another scheme | **Dropped at the gateway**, so production cannot be offered development sign-in |
| `Cookie`, `X-CSRF-Token` | Passed as sent (the session cookie is `local_slack_session`, `Path=/`, `HttpOnly`, `Secure`, `SameSite=Lax`). Reads need no token; every write needs the session's |
| `X-Forwarded-Proto` | **Set** to the connection's own scheme; the client's copies (even several) are replaced |
| `Forwarded`, `X-Forwarded-Host`, `X-Forwarded-Port` | **Removed**. Nothing reads them, and a client's copy must not reach anything that might |
| `X-Real-IP`, `X-Forwarded-For` | Set from the address Nginx saw; a client's own `X-Forwarded-For` stays in the chain but never as its last entry |
| `Host` | The name the client asked for. The API refuses a host that is not its production origin |

Plain HTTP on port 80 is answered by a redirect before any of this: a token, cookie or claim of HTTPS sent over HTTP is
not forwarded (tested).

### The address and the domain

Both 443 servers use the same three maps and the same location blocks; `tests/test_infra_files.py` fails if they differ in
anything but the name and the two certificate paths, and `tests/test_nginx_gateway_auth.py` runs every check on both
names against one Nginx running both files. The gateway behaves identically. The **application** does not: its production
origin is one exact HTTPS origin (`PRODUCTION_AUTH_ORIGIN`), so a sign-in, session or workflow request that arrives under
the other name is refused by the API with `403` (tested). On the lab that origin is the lab domain; the address keeps serving
everything behind the gateway login.

### Adding a route

Decide who authenticates it, then: `tests/gateway_routes.py` (`PUBLIC_ROUTES`, `APP_AUTH_ROUTES` or `PROTECTED_ROUTES`, and
`BEARER_ROUTES` if a terminal client sends it a token), the map in `infra/nginx/document-storage.conf`, and a reason in the
PR. `tests/test_gateway_routes.py` walks the application as a production start builds it (all sign-in and provider routes
mounted) and fails on a route nobody classified; it also checks that every route the gateway exempts really answers an
anonymous caller with `401` or `400` and never a `2xx`.

## 2. Trusted proxy

**What was inspected.** `Dockerfile` starts `uvicorn app.main:app ... --workers 1 --no-access-log` with no
`--forwarded-allow-ips`, so Uvicorn 0.54 reads the `FORWARDED_ALLOW_IPS` environment variable and, without it, trusts only
`127.0.0.1,::1`. It believes `X-Forwarded-Proto` only from a trusted peer and only if the value is exactly `http` or
`https`, and takes the client address from `X-Forwarded-For`. `compose.production.yaml` publishes the API on
`127.0.0.1:8000` and the agent on `127.0.0.1:8001`; both containers join the project's default network and
`docstore-backend`. The API's check (`app/main.py`, `require_production_slack_https`) refuses a sign-in, session,
provider, workflow or proposal request unless the scheme is `https` and the host is the production origin's host.

**Consequence.** Nginx runs on the host, not in a container, so the API container never sees it as `127.0.0.1`: it sees the
Docker network's gateway address. With the default list the API believes nobody, and every request to those routes is
refused as "not HTTPS". That is safe and also useless, so the deployment must name the gateway's address.

**The setting.** `FORWARDED_ALLOW_IPS` in the API's runtime environment file (`infra/lab/runtime.env.example`), exact addresses
only, comma-separated. It is deliberately not in `compose.production.yaml`: it is a fact about the host. The release tool
(`scripts/deploy_release.py`) now **refuses** a file whose list holds `*`, a name, a network (even `/32`), an unspecified or
multicast address or an empty entry, in either environment file, and refuses `PRODUCTION_SLACK_SIGN_IN=1` without it. 18
refused values and four accepted ones are tested, and a wildcard is refused before any container is touched.

**Proof against the real thing** (`tests/test_gateway_end_to_end.py`, real Uvicorn processes behind the real Nginx config,
`FORWARDED_ALLOW_IPS` from the environment and nothing else):

- through the gateway, a client's `X-Forwarded-Proto: http`, duplicate headers, `X-Forwarded-Host`, `Forwarded` and
  `X-Forwarded-For` change nothing: the API sees `https` and the right host;
- straight to the API, the same claim from the trusted address passes the origin check, and from another address
  (127.0.0.2) is refused (`403 Production HTTPS origin required`); without the header, or with another host, or with any of
  `Forwarded`, `X-Forwarded-Ssl`, `X-Forwarded-Scheme`, `X-Url-Scheme`, `Front-End-Https`, it is refused even from the trusted address;
- an API whose list does not hold the gateway's address refuses everything (fail closed).

**Finding the address on the lab (not run).** Section 6, stage B. The Docker network's gateway is the candidate, and the
proof is a request from the host that mimics Nginx: `401` means the API believed the header, `403` means it did not.

## 3. Credentials: who checks what

- **Browser.** Session cookie plus `X-CSRF-Token`. The API checks the session (database-backed, 8-hour expiry, workspace on the
  allow list) on every request and the CSRF token on every write. Tested through the gateway: made-up, expired, wrong-workspace
  and logged-out sessions are `401`; a write without the token is `403`.
- **Terminal client.** `Authorization: Bearer sfcli_...` issued by `POST /v1/auth/cli/credentials` (needs a session and CSRF).
  Tested through the gateway: it works on the routes in section 1, is refused (`401`) on a route that does not take one, and a
  made-up, expired or revoked token is `401`.
- **Gateway login.** Only for the third kind of route. It is not a credential for the API, and a valid one on an
  application route still gets `401` from the API (tested).

No shared privileged credential, no development-token fallback and no forwarding of the gateway login exist anywhere in this
change, and the tests check that each is refused.

## 4. The agent

**What Annie built, inspected, and what holds.** `services/agent/auth.py` takes the caller's `Authorization` header, or only the
API's session cookie with its CSRF token, and `HttpExecutionApi` forwards exactly that to the execution API, which answers
`GET /v1/whoami` on every request; the agent never decides who the caller is. Through the real gateway and agent, tested:
no credential is `401`, a development token is `401` (dropped at the gateway), a cookie `POST` without the CSRF token is
`403 csrf_failed` before any work, and the agent's own pages keep the gateway login. `tests/agent/test_cookie_auth.py` already
covers the unit behaviour and is unchanged.

**Finding A, blocks every agent run in production mode.** The agent calls the API at `http://api:8000`. The API's production
origin check refuses that on two counts (plain HTTP, and `Host: api:8000` is not the production host), `403`, so the agent
answers `502 execution_api_error: The execution API failed (forbidden)`. Reproduced end to end:
`test_an_agent_run_succeeds_with_a_cli_token_through_the_gateway` and the session variant are **strict `xfail`**, so the
suite fails the day Annie's change makes them pass and the marks must be removed. `test_the_api_refuses_the_agents_plain_http_call...`
pins the part that must stay true: the API keeps refusing an un-forwarded plain-HTTP call.

*Not fixed here, because it is Annie's code and the gateway cannot fix it.* The options:

| | What changes | Verdict |
| --- | --- | --- |
| **A. The agent says which request it is acting for** (recommended) | In `caller_api` (`services/agent/app.py`), if the agent's own request was `https` (its server must trust only the gateway's address, `FORWARDED_ALLOW_IPS` in `agent.env`), `HttpExecutionApi` sends `Host: <the host it received>` and `X-Forwarded-Proto: https` on its calls. The API's list then also needs the **agent container's** address | Keeps the API's check intact: it still needs HTTPS, the right host and a credential. A compromised agent could claim HTTPS for a request it relays, but still has no credential of its own and can act only as the caller. **Open:** the agent's address must be exact and stable; the Compose network and agent address would have to be pinned (a change to `compose.production.yaml` and to what the release tool writes), which is a decision for the owner, not made here |
| B. Send the agent's calls through the public gateway | `EXECUTION_API_URL=https://<domain>` | **Rejected.** The agent's readiness probe calls `/health/ready` and its `list_projects` calls `/files`, both behind the gateway login the agent does not have |
| C. Let the API skip the check for the Docker network | A private bypass in `app/main.py` | **Rejected.** Weakens the check |

**Finding B.** `HttpExecutionApi.list_projects` calls `GET /files?path=/projects`: the legacy, unauthenticated route on the
**shared** Dropbox account, which the gateway protects with its Basic login. Dayana's `GET /v1/projects` lists the same folders
from the **signed-in user's own** Dropbox connection, and production workflows are meant never to fall back to the shared
account. The agent should call `/v1/projects`; until it does, a find-projects tool uses the wrong account and cannot go through
the gateway. Annie's change.

**Ownership.** Annie: findings A and B, plus a signed-in agent run on the lab as evidence. Nothing in `services/agent/` was
changed here.

### The change (Annie, option A)

- **The agent says which request it acts for, only when it has one.** For each request that reached the agent over HTTPS
  (its Uvicorn believes `X-Forwarded-Proto` only from the gateway, `FORWARDED_ALLOW_IPS` in `agent.env`), every call it
  makes to the API carries `Host: <the host it was asked for>`, `X-Forwarded-Proto: https` and `X-Forwarded-For: <the
  caller's address>` (`services/agent/auth.py`, `ForwardedOrigin`; `services/agent/api_client.py`). A plain-HTTP request
  to the agent claims nothing. The caller's own credential is forwarded as before; the agent still has none.
- **The agent's address is exact.** `compose.production.yaml` adds an internal network, `agent-api` (`10.254.254.0/29`),
  with only the API (`10.254.254.2`, name `execution-api`) and the agent (`10.254.254.3`) on it, both fixed. The agent calls
  `http://execution-api:8000`, so the API always sees it from `10.254.254.3`. The API's `FORWARDED_ALLOW_IPS` lists the
  gateway address and `10.254.254.3`, nothing broader; the release tool's rules are unchanged.
- **The API's check is unchanged.** It still needs `https`, the production host and a valid credential. Only the agent's
  fixed address can claim HTTPS, and the agent only relays a claim its own gateway made. A plain call from anywhere else on
  the Docker networks, including the agent's other addresses, is still refused (step 9 checks it on the lab;
  `test_the_api_refuses_the_agents_plain_http_call_to_the_container_address` checks a call that claims nothing).
- **Projects come from the user's own Dropbox.** `list_projects` calls `GET /v1/projects`. A user who has not connected
  Dropbox gets the API's `provider_not_connected`, never the shared account's list. Only local and evaluation stacks
  (`ENV` other than `production`) still read `GET /files`; Compose forces `ENV=production`.
- **The Trello list (found in the final integration audit).** In production the API refuses a workflow without
  `inputs.trello_list_id`. The agent now chooses it in code, from the signed-in user's own lists
  (`GET /v1/connections/trello/lists`, their own Trello connection), before any workflow starts
  (`choose_trello_list` in `services/agent/tools.py`): a user with one list gets it; a user with several is asked which one
  (`trello_list_required`, then `ask_user`), and the loop refuses a list the model picks itself before the user answers
  (`trello_list_not_chosen`); an id that is not one of the user's lists is refused (`unknown_trello_list`), and a malformed
  one never reaches the API. The API then reads that list with the user's own token. A new tool, `find_trello_lists`, lists
  them. Local and evaluation stacks need no list and are unchanged.
- **Tests.** The two `xfail` marks are removed and both runs pass through the real gateway.
  `tests/test_agent_production_workflow.py` runs one request end to end in production mode: the real agent asked over
  HTTPS, real HTTP to a production-mode API trusting only the forwarded origin, the user's own Dropbox, Trello and calendar
  connections, the list question and answer, the proposal, the user's approval, and the review document read back from
  that user's storage, with the chosen list's issue in it and nothing from the other list or the other user.
  `tests/agent/test_trello_list.py` covers each selection rule. `tests/agent/test_forwarded_origin.py`
  covers the headers, the plain-HTTP case, `/v1/projects`, the missing-connection error and the production setting.

## 5. The lab configuration

| Template | For | Where it goes |
| --- | --- | --- |
| `infra/lab/runtime.env.example` | the API (`--runtime-env`, today `~/sandbox/.env`) | copied on the VM, mode 600, filled in there |
| `infra/lab/agent.env.example` | the agent (`--agent-env`, today `~/sandbox/agent.env`) | same |

Names come from `app/core/config.py` (a test fails on a name the code does not read). Values set by the template, for the
lab origin `https://syncflow-m2-lab-61202.duckdns.org`:

| Setting | Value | Note |
| --- | --- | --- |
| `ENV`, `AUTH_MODE` | `production`, `session` | Compose forces both; the release tool refuses a file that disagrees |
| `PRODUCTION_SLACK_SIGN_IN` | `1` | Needs PostgreSQL, the settings below, and the migrations |
| `PRODUCTION_AUTH_ORIGIN` | the lab origin | One origin, no path |
| `PRODUCTION_USER_DROPBOX_OAUTH`, `_TRELLO_`, `_CALENDAR_` | `1` each | **The target. See the staging in section 6: they stay `0` until each callback is registered.** Calendar needs a host name |
| `SLACK_REDIRECT_URI`, `DROPBOX_USER_REDIRECT_URI`, `TRELLO_USER_REDIRECT_URI`, `GOOGLE_CALENDAR_REDIRECT_URI` | origin plus `/v1/auth/{slack,dropbox,trello,calendar}/callback` | Register these exact URLs with each provider |
| `FORWARDED_ALLOW_IPS` | empty in the template | Required; section 2. For agent runs, also the agent's fixed address `10.254.254.3` (section 4) |
| `agent.env`: `FORWARDED_ALLOW_IPS` | empty in the template | The gateway address as the agent sees it, found the same way; never the agent's or the API's address |
| `SLACK_CLIENT_ID`, `SLACK_CLIENT_SECRET`, `SLACK_SESSION_SECRET` (32+ characters), `SLACK_ALLOWED_WORKSPACE_IDS` | empty | `T...` ids, not names |
| `TOKEN_ENCRYPTION_KEY` | empty | A Fernet key; encrypts stored provider tokens |
| `DROPBOX_APP_KEY`; `TRELLO_API_KEY`, `TRELLO_APP_SECRET`; `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | empty | The three provider apps' credentials |
| `DATABASE_URL` | `postgresql+psycopg://docstore_app:...@db:5432/docstore` | The API's own role |

**Every secret is empty, and that is a safety property:** with a flag set to `1`, an empty credential makes the API refuse
to start (tested), so a copy that was not filled in cannot run half-configured.

### Setting credentials on the VM without leaking them

1. Work on the VM only. Never type, paste or send a value into a chat, ticket, commit or clone. Anything that was pasted
   somewhere is rotated.
2. Create the file with its mode first, then edit it: `umask 077; install -m 600 /dev/null ~/sandbox/.env.new` and
   `nano ~/sandbox/.env.new` (start `set +o history` first). The release tool refuses a group- or world-readable file.
3. Generate secrets on the VM and write them straight into the file, so they are never on a command line or the screen:

   ```bash
   printf 'SLACK_SESSION_SECRET=%s\n' "$(openssl rand -base64 48 | tr -d '\n=+/')" >> ~/sandbox/.env.new
   printf 'TOKEN_ENCRYPTION_KEY=%s\n' "$(sudo docker run --rm --pull=never --entrypoint python \
     <release image reference> -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')" >> ~/sandbox/.env.new
   ```

   Slack, Dropbox, Trello and Google values come from each provider's console, typed into the editor from the team's
   password manager.
4. Check without printing: `stat -c '%a %U' ~/sandbox/.env.new` is `600 ubuntu`, and
   `grep -c '^SLACK_SESSION_SECRET=.\{32,\}' ~/sandbox/.env.new` is `1`. Never `cat` the file.
5. Keep `TOKEN_ENCRYPTION_KEY` in the team's password manager as well: without it every stored provider connection is
   unreadable. To rotate, put the new key first, comma-separated.
6. Move the finished file into place (`mv`, same mode), delete the `.new` leftovers, `history -c`.

## 6. Lab deployment checklist

**For the lab VM `dsa-m2-lab`, `https://syncflow-m2-lab-61202.duckdns.org`. Not run.** Stop at the first step whose result
differs from what is written, and go to section 7.

### Gates (all before anything is touched)

- [ ] The lab's independent recovery exercise is complete and the owner has said so in writing. **Until then the lab's
  deployment is not touched**, and neither is its Nginx. (Nothing in this PR touches either VM.)
- [ ] This PR is merged into `hw3-milestone2`, or its exact commit is named.
- [ ] The lab's release image contains the sign-in code and its database is migrated. On the VM:
  `sudo docker exec document-storage-api python -c "import app.auth.cli_oauth_routes, app.auth.database_slack_store; print('ok')"`
  prints `ok`, and `sudo docker exec document-storage-api alembic current` shows the head that `alembic heads` shows. If not, the lab
  needs a newer image first (rehearsal runbook, steps 4 to 8); this checklist does not build or publish one.
- [ ] **Do not run Terraform for the disposable environment.** `infra/terraform/envs/disposable` embeds `document-storage.conf`
  in the instance's `user_data`, and a changed `user_data` replaces the instance (`HW3-M2-TERRAFORM.md`, risk table). This PR
  changes that file, so a `terraform apply` from this commit would destroy the lab. The Nginx files are installed by hand.

### Stage A: the gateway only (the application is unchanged)

Safe on its own: with the current API the new exemptions reach an application that refuses every caller (`401`), and nothing
is forwarded that it could use.

1. Read-only look at what the VM serves and which certificate names exist:

   ```bash
   sudo nginx -T 2>/dev/null | grep -nE 'server_name|listen|ssl_certificate |include'
   sudo ls -l /etc/nginx/sites-enabled/ /etc/letsencrypt/live/
   ```

   Note the lab domain's Certbot name, and whether a certificate for the address exists (decides `--domain-only`).
2. Back up (rollback depends on it):

   ```bash
   d=$(date +%Y%m%d-%H%M); install -d -m 700 ~/pre-gateway-auth-$d
   sudo cp -a /etc/nginx/sites-available /etc/nginx/sites-enabled ~/pre-gateway-auth-$d/
   cp -p ~/sandbox/.env ~/sandbox/agent.env ~/pre-gateway-auth-$d/
   python3 -c "import json;print(json.load(open('$HOME/sandbox/.release-state/known-good.json'))['compatibility']['compatibility_id'])"
   ```

   Write the compatibility id down: rollback needs it. Record the containers too, so step 5 can show they were not recreated:
   `sudo docker inspect -f '{{.Name}} {{.Id}}' document-storage-api document-storage-agent`.
3. On your machine, at the PR commit, render the two files for the lab (no certificate or key is read):

   ```bash
   python scripts/render_gateway_config.py --domain syncflow-m2-lab-61202.duckdns.org --domain-cert-name <lab domain's name> \
     --domain-only --out lab-gateway
   # with an address certificate as well: replace --domain-only with --address <lab address> --address-cert-name <its name>
   scp lab-gateway/*.conf ubuntu@<lab address>:~/
   ```

4. On the VM, install, test, reload. `nginx -t` must say `syntax is ok` and `test is successful` before the reload:

   ```bash
   sudo install -m 0644 -o root -g root ~/document-storage.conf /etc/nginx/sites-available/document-storage.conf
   sudo install -m 0644 -o root -g root ~/document-storage-domain.conf /etc/nginx/sites-available/document-storage-domain.conf
   sudo ln -sfn /etc/nginx/sites-available/document-storage-domain.conf /etc/nginx/sites-enabled/document-storage-domain.conf
   sudo nginx -t && sudo systemctl reload nginx
   ```

   A second file naming the same server (an older hand-made one in `sites-enabled`) is a conflict: step 1 shows it, remove the old one.
5. From your machine: `bash scripts/lab_gateway_checks.sh syncflow-m2-lab-61202.duckdns.org`. Every line must say `PASS`, and the last
   `ALL LAB GATEWAY CHECKS PASSED`. Then `sudo docker ps` on the VM: both containers `Up` and unchanged, `docker inspect -f '{{.Id}}'`
   the same as before.

### Stage B: production sign-in with Slack only (provider flags stay `0`)

6. The gateway's address as the API sees it. On the VM:

   ```bash
   sudo docker inspect -f '{{range $n, $net := .NetworkSettings.Networks}}{{$n}} gateway={{$net.Gateway}} ip={{$net.IPAddress}}{{"\n"}}{{end}}' document-storage-api
   ```

   Nginx reaches `127.0.0.1:8000`, which Docker forwards from the gateway address of one of the two networks. Put **those
   exact gateway addresses** in `FORWARDED_ALLOW_IPS` (they are the host's own addresses on the bridges, nothing broader). Step 9
   proves which one is used; narrow the list to it afterwards.
7. Build `~/sandbox/.env.new` and `~/sandbox/agent.env.new` from the templates (section 5), with `PRODUCTION_USER_*_OAUTH=0`
   for now, and the Slack app's callback registered first. Keep the old files from step 2.
8. Apply it. This is the release tool's authorized way to change settings; use the same options the lab's last release used
   (its record in `~/sandbox/.release-state`) and the compatibility id from step 2:

   ```bash
   cd ~/sandbox && mv ~/sandbox/.env.new ~/sandbox/.env && mv ~/sandbox/agent.env.new ~/sandbox/agent.env
   python3 -m scripts.deploy_release rebaseline --rehearsal --compose-file compose.production.yaml \
     --runtime-env ~/sandbox/.env --agent-env ~/sandbox/agent.env --secrets-dir ~/sandbox/secrets \
     --state-dir ~/sandbox/.release-state --authorized-image-repository localhost:5000/rehearsal/document-storage \
     --deployment-id rebaseline-gateway-auth-$(date +%Y%m%d) --confirm <compatibility id> --docker-sudo
   ```

   A wildcard or an empty list stops it before anything is replaced. It does not roll back by itself: if it fails, section 7.
9. Prove the trust, from the VM (no credential involved). The first mimics Nginx; the second is a container that is not the gateway:

   ```bash
   L=syncflow-m2-lab-61202.duckdns.org
   curl -s -o /dev/null -w '%{http_code}\n' -H "Host: $L" -H 'X-Forwarded-Proto: https' http://127.0.0.1:8000/v1/whoami   # 401: believed
   curl -s -o /dev/null -w '%{http_code}\n' -H "Host: $L" http://127.0.0.1:8000/v1/whoami                                # 403: plain HTTP
   sudo docker exec document-storage-api python -c "import urllib.request as u, urllib.error as e
   r = u.Request('http://127.0.0.1:8000/v1/whoami', headers={'Host': '$L', 'X-Forwarded-Proto': 'https'})
   try: u.urlopen(r)
   except e.HTTPError as x: print(x.code)"                                                                           # 403: not trusted
   sudo docker exec document-storage-agent python -c "import urllib.request as u, urllib.error as e
   r = u.Request('http://execution-api:8000/v1/whoami', headers={'Host': '$L', 'X-Forwarded-Proto': 'https'})
   try: u.urlopen(r)
   except e.HTTPError as x: print(x.code)"                                                                           # 401: the agent, believed
   ```

   `401`, `403`, `403`, `401`. If the first prints `403`, the list does not hold the address Nginx comes from: add the other
   network's gateway and apply again. If the third prints `401`, the list is too broad: stop. The last is `403` until
   `10.254.254.3` is in the list (section 4); it must never be `401` through any other name or address.
10. From your machine: `bash scripts/lab_gateway_checks.sh syncflow-m2-lab-61202.duckdns.org` again, all `PASS`.
11. By hand, in a browser, with real Slack: sign in at `https://syncflow-m2-lab-61202.duckdns.org/v1/auth/slack/start` with an allowed workspace
    and see `/v1/me`; with a workspace **not** on the list and see it refused; sign out and see `/v1/whoami` become `401`; restart the API container and
    see the session survive. Then open `/v1/auth/cli`, generate a terminal credential, and use it from the terminal client
    (`DOCUMENTAGENT_API_URL=https://syncflow-m2-lab-61202.duckdns.org documentagent`, then `/login --token`, paste it, `whoami`).
    **This is the only evidence of real Slack sign-in.** (The client's browser PKCE login is not built yet; section 9.)

### Stage C: the three providers, one at a time

12. **First the privilege check (read-only; section 9, "Shini and Dayana").** On the VM:

    ```bash
    sudo docker exec -i document-storage-db sh -c 'psql -XAtq -U docstore_owner -d "$DOCSTORE_DB"'       <<< "SELECT has_table_privilege('docstore_app','provider_oauth_transactions','DELETE');"
    ```

    It must print `t`. On a database made from the repository's roles it prints `f`, and every provider connect and disconnect then fails with a
    database error. Do not go on until it is `t` (the owner's decision how: a migration, or one `GRANT` by the schema owner).
13. For each of Dropbox, Trello, Google Calendar: register its exact callback (section 5) with the provider, set its flag to `1`
    and its credentials, `rebaseline` as in step 8, connect from the signed-in browser, run a workflow that uses it, disconnect.
    Not before the callback is registered and not all at once.

### Stage D: the agent

14. Annie's change (section 4) must be in the lab's image. Add `10.254.254.3` to the API's `FORWARDED_ALLOW_IPS` and the
    gateway address to `agent.env`, `rebaseline` as in step 8, and repeat step 9 (all four). Then a signed-in agent run
    with the terminal client (`DOCUMENTAGENT_AGENT_URL=https://syncflow-m2-lab-61202.duckdns.org/agent`) and one from the
    signed-in browser session, each answering `201` and `completed`. Then a real workflow: a user with Dropbox and Trello
    connected asks to prepare a review, answers which Trello list, approves in the CLI, and the document appears in their
    own Dropbox.

## 7. Rollback

In this order, stopping at the first that restores the expected behaviour. None needs a database change: this change adds no
migration, and the sessions and encrypted connections already written stay valid and unused.

1. **The gateway alone** (seconds; also the quickest way to put the Basic login back in front of everything):

   ```bash
   d=<the folder from step 2>
   sudo cp -a ~/pre-gateway-auth-$d/sites-available/. /etc/nginx/sites-available/
   sudo rm -f /etc/nginx/sites-enabled/document-storage-domain.conf    # only if it did not exist before
   sudo nginx -t && sudo systemctl reload nginx
   ```

   With the old gateway, every `/v1` and agent request needs the gateway login again and no Bearer token passes (the state
   before this change).
2. **The application's settings.** Put the files from step 2 back, set `PRODUCTION_SLACK_SIGN_IN=0` and every
   `PRODUCTION_USER_*_OAUTH=0` if you keep the new files, and run the `rebaseline` of step 8 again with the same
   `--confirm <id>`. The release tool says the service is down while it fails; it does not roll back by itself.
3. **Verify it is back.** `scripts/lab_gateway_checks.sh` describes the new gateway and is expected to fail on the old one
   (its `/v1` checks), so it is not the rollback test. For the old gateway: `curl -s -o /dev/null -w '%{http_code}'` on `/health`
   is `200`; on `/v1/whoami`, `/files` and `/agent/health` it is `401` **with** `WWW-Authenticate: Basic`; both containers are `Up` and,
   after step 1 alone, have the ids recorded in step 2.

## 8. What the tests prove and what they do not

| Suite | Proves |
| --- | --- |
| `test_nginx_gateway.py`, `test_nginx_slack_gateway.py` | The committed config, in a real Nginx: public routes, login, odd spellings, body limit, redirect, agent routes |
| `test_nginx_gateway_auth.py` | Both names: which routes skip the login, what is forwarded and what is not, spoofing, plain HTTP, path tricks |
| `test_nginx_domain_gateway.py` | Both files in one Nginx; each name gets its certificate; one map serves both |
| `test_gateway_routes.py` | Every route of a production-mode application is classified; every exempt route refuses an anonymous caller; Bearer routes are the ones whose handler takes a Bearer token |
| `test_gateway_end_to_end.py` | Real Nginx, real production-mode API and real agent: sessions, CSRF, tokens (made up, expired, revoked), spoofing against Uvicorn, trust from the environment |
| `test_render_gateway_config.py`, `test_lab_env_templates.py`, `test_lab_gateway_checks.py` | The renderer, the templates, the verification script |
| `test_multi_service_release.py` | The release tool refuses a wildcard, a name or a network, and sign-in without the setting |

Last run 2026-12-02 under Linux with Python 3.14.10, Uvicorn 0.54.0 and Nginx 1.24.0: the whole suite, **2897 passed, 93 skipped, 2 xfailed** (the two agent `xfail`s of section 4); `ruff check .` and `mypy app` clean. The skips are tests that need real Dropbox, Terraform or another host. Without `nginx` (a plain Windows machine) the Nginx tests skip; CI installs it.

I also broke the gateway on purpose in 16 ways (forward every header, forward Basic, accept a development token, drop the end
anchor of the token pattern, exempt `/files`, loosen an id, let any method skip the login, drift the domain server, accept a
wildcard, and others) and each was caught by a test.

**Not proven, and not claimed:** a real Slack, Dropbox, Trello or Google sign-in (the settings in the tests are made up, the
sessions are written straight into the database, and no provider is contacted); anything on a VM; the Docker network's
behaviour (the address Nginx is seen from, the proof in step 9); Nginx versions other than 1.24.0; and a signed-in agent run.

## 9. Open items

| Owner | Item |
| --- | --- |
| **Annie** | Findings A and B: built (section 4, "The change"), the two `xfail` marks removed. Left: a signed-in agent run on the lab (step 14) |
| **Shini and Dayana** | **The API's database role cannot do what the provider connection code does.** `infra/db/init/10-roles.sh` gives `docstore_app` `SELECT, INSERT, UPDATE` on new tables and says "the API never deletes rows", but `app/auth/database_connection_store.py` deletes from `provider_oauth_transactions` when a connection completes and when one is disconnected, and no migration grants `DELETE` (migration 0004 grants only the agent role). The tests run as the schema owner or on SQLite, so none catches it. Fix: a migration with `GRANT DELETE ON provider_oauth_transactions TO docstore_app` (the way 0004 grants the agent's), or an owner decision to widen the role. Not made here: it is a database change in someone else's area. Check: step 12 |
| **Laya** (with Shini) | *Resolved (#105 and #137 merged): the token exchange stays internal, only `/slack/commands` and `/slack/interactions` are public, and `0011` has its own guarded `GRANT DELETE`.* PR #105 (Slack bot) added `POST /v1/auth/slack/bot-token`, which the gateway answers with the **Basic login** because the map does not list it. Decide whether the bot calls it internally (nothing to do) or through the gateway (then it must be added to the map, `APP_AUTH_ROUTES`; `tests/test_gateway_routes.py` fails on the unclassified route until someone decides). Its migration `0010` is marked a draft for Shini, and its replay-table cleanup `DELETE`s rows, which has the same privilege problem as above |
| **Dayana** | Review the folded map (her route list is unchanged; five agent routes added; `slack-auth-map.conf` removed). Register the lab callbacks with Slack, Dropbox, Trello and Google; supply the workspace ids; run the real sign-in checks in stage B and C. Rate limiting is hers and is not in this change |
| **Laya** | The terminal client has no browser (PKCE) login yet: the server side exists (`/v1/auth/cli/authorize`, `/token`, `/revoke`; `authentication.md`) and the gateway lets it through, but the client only takes a pasted token. Point it at the lab (`DOCUMENTAGENT_API_URL`, `DOCUMENTAGENT_AGENT_URL=.../agent`) and run step 11. The Slack bot's own authentication is hers and is not in this change |
| **Owner / Yashwanth** | The recovery exercise finishing and saying so; the lab image with the sign-in code; the lab's Certbot names; the gateway address (step 6); review of the fixed `agent-api` network and its subnet (section 4), which must not overlap a network on the VM |

## 10. Risks of this change

1. **A wider exempt list.** 19 request patterns (34 API routes and the 5 agent run routes) no longer ask for the gateway
   login. Each is a route the application refuses anonymously (tested against the real application, with a `2xx` as a failure), but they now rest on the
   application's own check alone. If a future route is added to the map and its handler forgets its dependency, it is public;
   the route walk, the count in `test_infra_files.py` and `AGENTS.md` are the guard.
2. **Terraform.** The disposable environment would be replaced by an apply from this commit (gate above). The production
   environment does not embed this file.
3. **A coupled token shape.** The gateway forwards only `Bearer sfcli_` plus 43 characters, the shape `app/auth/deps.py`
   accepts. If the token format changes, the gateway must change with it, or terminal-client requests arrive without a credential
   (a visible `401`, not a bypass).
4. **Trust is by address.** Anything that can connect to the API from a trusted address can claim HTTPS. That is the
   host itself, which already has the same access, and the agent container on its fixed `agent-api` address, which holds no
   credential and acts only with the caller's own; the list is exact addresses and the release tool refuses anything broader.
5. **Removed `slack-auth-map.conf`.** Anything outside this repository that copied it by name finds it gone.
