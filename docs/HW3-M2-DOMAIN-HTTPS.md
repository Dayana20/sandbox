# Domain name and HTTPS: syncflow.duckdns.org

2026-12-01. Production now answers on a domain name with a trusted Let's Encrypt
certificate, **next to** the existing IP address endpoint. Nothing was
redeployed, no container was restarted, and nothing in OCI, Terraform, SSH or
the firewall was changed. The application, its image and its commit are the
ones from before ([the checks](#production-host-checks)).

**Update, 2026-12-02** (this branch was rebased onto the integration branch and finished):
* **The IP certificate renewed.** Read-only inspection of the host on 2026-12-02 (01:43 and 03:02 UTC) shows a new `docstore-ip`
  certificate valid **2026-12-02 00:25:23 to 2026-12-08 16:25:22 UTC**, replacing the one that ended 2026-12-05 08:19 UTC. The
  scheduled job did it; no certificate was requested by hand. The domain certificate is unchanged (to 2027-03-01 18:41:42 UTC) and
  the cron file still has its two lines ([details](#certificate-renewal)).
* **The authenticated domain health check passed.** `GET /health/provider` with the gateway login through
  `https://syncflow.duckdns.org` answered 200, and 401 without it ([result](#the-authenticated-check)). The 200 is **reported by
  the operator**: the assistant has no gateway login. The 401 was observed from outside.
* **Dayana's production authentication is merged** (#87, #88, #98). It does not conflict with this gateway file
  ([compatibility](#for-dayana-authentication-and-the-oauth-callbacks)).
* The Docker image store problem below has a reviewed plan and a rehearsal in PR #99; it has not been executed.

## Use this

| | |
| --- | --- |
| **New base URL** | `https://syncflow.duckdns.org` |
| Old base URL | `https://129.80.227.209`. Still works, same gateway, same login. Keep it until every client has moved |
| Certificate | Let's Encrypt, ECDSA, only the name `syncflow.duckdns.org`, valid until 2027-03-01 (certbot name `docstore-domain`) |
| Login | Unchanged: the same HTTP Basic gateway login, the same four public GETs (`/`, `/health`, `/docs`, `/openapi.json`) and `HEAD` on `/` and `/health` |
| Port 8000 | Still private (`127.0.0.1:8000`); not reachable from outside on either name |

The name comes from DuckDNS and is an A record for the VM's **ephemeral** public
IP. It does not follow the VM if the IP changes ([risks](#risks)).

## What changed on production

Only these, all on the VM, none in the repository's deploy path:

| Where | Change |
| --- | --- |
| `/etc/letsencrypt/live/docstore-domain/` | New certificate, issued with the existing Certbot (5.10.0), `webroot` method, webroot `/var/www/acme`, key type ECDSA, one request to the production CA after a staging dry run |
| `/etc/nginx/sites-available/document-storage-domain` (linked in `sites-enabled`) | New file, one extra 443 server for `syncflow.duckdns.org`. A copy of the IP server with only `server_name` and the two certificate paths different |
| `/etc/cron.d/docstore-certbot` | One line became two: `docstore-ip` as before, plus `docstore-domain` 30 minutes later |
| Nginx | Reloaded gracefully (`nginx -t`, then `systemctl reload`) four times: by the deploy hook on issuance, after the first config install, by the hook in the domain dry run, and after the final two-file layout. No connection was dropped and the process was never restarted |

Not changed: `/etc/nginx/sites-available/document-storage` (byte for byte the
file from before), `/etc/nginx/nginx.conf`, the password file, the deploy hook,
the IP certificate and its renewal settings, the application, Docker, SSH, the
firewall, OCI and Terraform.

The port 80 server was not changed either. It is the only server on port 80, so
it answers for every `Host`: the ACME challenge path and the redirect to HTTPS
work for the domain without a line about it. A test keeps that true
(`test_the_main_file_stays_the_only_port_80_server`).

**Backup, before any change.** On the VM, root only, mode `0700`, nothing copied
off it because it holds private keys:
`/var/backups/syncflow-domain-20261201T193946Z/` with `etc-nginx.tar.gz`,
`etc-letsencrypt.tar.gz`, the old cron file and `SHA256SUMS` (all three checked).
The older encrypted host backup on the operator's laptop
(`~/.docstore/host-backups`) predates this and does not contain the domain
certificate.

**Undo.**

```bash
sudo rm /etc/nginx/sites-enabled/document-storage-domain
sudo nginx -t && sudo systemctl reload nginx            # the domain stops answering; the IP does not notice
sudo cp -p /var/backups/syncflow-domain-20261201T193946Z/docstore-certbot.cron /etc/cron.d/docstore-certbot
sudo /opt/certbot/bin/certbot delete --cert-name docstore-domain   # only if the certificate itself should go
```

## Certificate renewal

Two certificates, two cron lines in `/etc/cron.d/docstore-certbot`
(`infra/certbot/docstore-certbot`), root, three times a day:

```
17 1,9,17 * * * root /opt/certbot/bin/certbot renew --cert-name docstore-ip --quiet
47 1,9,17 * * * root /opt/certbot/bin/certbot renew --cert-name docstore-domain --quiet
```

- Each names its certificate. A bare `certbot renew` would also try the expired
  staging certificate `docstore-ip-stage` and fail every time. It is left alone.
- The lines are 30 minutes apart so two runs never hold Certbot's lock together.
- Run without a terminal, Certbot sleeps a random time of up to about eight
  minutes before it starts. A run therefore takes minutes. That is normal.
- **Deploy hook.** `/etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh`
  (`infra/certbot/reload-nginx.sh`) runs after any real renewal of either
  certificate: `nginx -t`, then `systemctl reload nginx`. It lives in the
  directory Certbot runs for every certificate, so the new certificate needed no
  hook of its own. It ran after the issuance and after the dry run
  ([results](#verification-results)). If `nginx -t` fails, the reload is skipped
  and the old certificate stays loaded.
- **The IP certificate** is a short-lived one (about a week). **Renewal verified on 2026-12-02.** On 2026-12-01 the certificate
  ended 2026-12-05 08:19 UTC. At 17:17 UTC on Dec 1 Certbot said "not yet due" and stored Let's Encrypt's suggested renewal
  window, **2026-12-01 23:13 to 2026-12-02 02:24 UTC**. The scheduled run that fell inside it renewed the certificate: read-only
  inspection of the host at 01:43 and again at 03:02 UTC on Dec 2 shows `docstore-ip` valid from **2026-12-02 00:25:23** to
  **2026-12-08 16:25:22 UTC**, the domain certificate untouched, the cron file unchanged (two lines) and Nginx valid and active.
  Because the certificate lasts about a week, the job has to keep working: look at `certbot certificates` again before
  2026-12-08 ([recovery](#if-a-certificate-is-not-renewed)) and expect the next renewal inside Let's Encrypt's window, not at the
  end.
- **The domain certificate** has about 89 days. Certbot renews it when Let's
  Encrypt's suggested window opens or 30 days before the end, whichever comes
  first: late January 2027. The cron runs check this three times a day until then.

Preserve the IP certificate until every client has moved: do not delete it, do
not remove its cron line, and do not remove the first 443 server.

### If a certificate is not renewed

Start with [DEPLOYMENT.md, "Certificate renewal"](DEPLOYMENT.md#certificate-renewal).
It applies to both certificates; use `--cert-name docstore-domain` for this one.
The short version:

```bash
sudo /opt/certbot/bin/certbot certificates                  # both names, expiry, VALID or not
systemctl is-active cron; ls -l /etc/cron.d/docstore-certbot   # a name with a dot, or write access for others, is ignored
sudo tail -n 60 /var/log/letsencrypt/letsencrypt.log        # what the last run said
curl -i http://syncflow.duckdns.org/.well-known/acme-challenge/x   # from another machine: 404 from Nginx, not a timeout
dig +short syncflow.duckdns.org                              # must be the VM's current IP
sudo /opt/certbot/bin/certbot renew --cert-name docstore-domain  # a real renewal, once the cause is fixed
```

The domain certificate needs DNS to point at the VM and port 80 to be open. The
IP certificate needs only the second. If the VM's IP changed, the IP certificate
is gone with it (it names the old address) and the domain needs its DuckDNS
record updated first.

## Verification results

Run from a machine outside the VM, 2026-12-01, with certificate and hostname
checking on, against the Mozilla CA bundle. 25 of 25 checks passed, plus the upload-limit probes, and the same set was run again after the final Nginx layout.

| Check | Result |
| --- | --- |
| DNS, 1.1.1.1 / 8.8.8.8 / 9.9.9.9 | all `129.80.227.209`; no AAAA record |
| TLS | TLS 1.3; chain `syncflow.duckdns.org` ← Let's Encrypt `YE2` ← `Root YE` ← ISRG Root X2 ← ISRG Root X1; SAN is only `syncflow.duckdns.org`; verifies |
| Hostname validation | the same connection with another name is refused |
| `http://` → `https://` | 301, to the same path and query, on both names; ACME path on port 80 answers 404 from Nginx (no redirect) |
| `GET` and `HEAD /health` | 200, with an `X-Request-ID` |
| `GET /`, `/docs`, `/openapi.json` | 200 |
| Protected, no login | 401 with `WWW-Authenticate: Basic realm="Document Storage API"`: `GET`/`HEAD /health/provider`, `HEAD /docs`, `GET /files/download`, `POST /files/upload`, `DELETE /files`, `GET /health/`, `GET //health`, `GET /%68ealth/provider` |
| Upload limit | a request announcing 151 MiB + 1 byte: 413; exactly 150 MiB: reaches the login (401). Same on both names |
| Request ids, logging | present; the access log has no query strings |
| Port 8000 | no connection on either name |
| IP endpoint | `https://129.80.227.209`: verified TLS against the IP certificate, 200 on `/health`, 401 on a protected route, 301 from `http://` |
| Provider health, on the VM | `GET http://127.0.0.1:8000/health/provider` returns 200 `{"status":"ok"}` (the Dropbox call works) |
| Provider health through the gateway, with a login | **200, reported by the operator after this was first written** ([below](#the-authenticated-check)). The assistant has no gateway login and does not read the password file, so it did not run this check; it did observe the 401 without a login on both names |
| Renewal dry runs (Let's Encrypt staging) | `docstore-domain`: succeeded, deploy hook ran (`--run-deploy-hooks`). `docstore-ip`: succeeded (staging accepts the IP certificate). Neither run issued a certificate or changed a renewal file |

### The authenticated check

```bash
curl -i -u <your login name> https://syncflow.duckdns.org/health/provider    # 200 {"status":"ok"}
curl -i https://syncflow.duckdns.org/health/provider                         # 401
```

**Result: done.** The operator ran the first command and it answered 200 (provider health works through the gateway on the
domain, with the login). **This is the operator's report**: the assistant cannot run it. The second command's 401 was observed
from outside on both names on 2026-12-02 with certificate verification on.

### A client problem seen on Windows

Python's standard `ssl` on Windows (`urllib`, `http.client`) fails with
`certificate verify failed: certificate has expired` against the domain. The
server is fine: Windows' *Intermediate CA* store (`CurrentUser\CA`) holds an
old cross-signed "ISRG Root X2" that expired on 2025-09-15, and Python picks it
over the valid one the server sends. `curl.exe`, Git's curl, and Python
`requests` (which uses `certifi`) all verify. Do not turn verification off.
Either use `requests`/`certifi`, or remove the expired "ISRG Root X2" entry from
the Intermediate store on that machine.

## Production host checks

Read-only, 2026-12-01 19:38 to 19:50 UTC.

| Check | Result |
| --- | --- |
| **Docker image store** (`docker info -f '{{.Driver}} {{.DriverStatus}}'`) | `overlayfs [[driver-type io.containerd.snapshotter.v1]]`: **the containerd image store**. Docker 29.9.3. Not changed |
| Application | One container `document-storage-api`, image `sha256:8a6aa002949eb2f51166af1089f092399469461a54e0357e7835093d8e9c2972`, created 2026-11-29 03:28 UTC, up 2 days, **0 restarts**, not OOM-killed, restart policy `unless-stopped`. Identical before and after this work |
| Deployed commit | `483e58ca934857cd6d615632a0aec3dab0b7be92` (PR #58, Milestone 1, branch `hw3-milestone1`), clean working tree. Unchanged |
| Listeners | 22, 80 and 443 on all addresses; 8000 on `127.0.0.1` only |
| Firewall (read only) | `iptables`: accepts established, ICMP, loopback, new TCP 22, 80, 443 and rejects the rest. No rule for 8000 |
| Disk, memory | 40 GB free of 48; 644 MiB available of 952 |

### The image store

Production uses the containerd image store, the same one that made the release
tooling refuse every release on the disposable VM until it was switched to the
classic store ([HW3-M2-DISPOSABLE-RUNBOOK.md](HW3-M2-DISPOSABLE-RUNBOOK.md)).
**An official release to this host will fail its image identity checks as it
is.** It was not switched. Nothing needs to be decided today: production keeps
running the Milestone 1 container that was already built here. A reviewed
migration plan with an isolated rehearsal and a rollback is in PR #99; it has
not been executed, and this branch does not depend on it.

If it must change, do it in a window, as a plan reviewed first, not as a
side effect of a release:

1. Back up the VM's boot volume (OCI) and `~/sandbox/.env`, `secrets/`.
2. Record what is there: `docker ps`, `docker image ls --no-trunc`, `docker info`.
3. `docker save sandbox-api:latest | gzip > ~/sandbox-api.tar.gz` and keep it
   off the Docker root, with its checksum.
4. Set `{"features": {"containerd-snapshotter": false}}` in
   `/etc/docker/daemon.json`; `systemctl restart docker`. This stops the API
   container for the restart (the Nginx gateway keeps answering with 502).
   Images and containers from the old store are not visible afterwards.
5. `docker load` the archive, `docker compose up -d` from `~/sandbox`, and check
   `/health`, the container's image id, and port 8000.
6. **Rollback:** remove the setting, restart Docker; the old store's data is
   still on disk and the container returns. If not, `docker load` the archive.

The release tooling's own `--rehearsal` run on the disposable VM is the
rehearsal for steps 4 to 6.

### SSH (effective configuration, `sshd -T`; nothing changed)

| Setting | Value | |
| --- | --- | --- |
| `passwordauthentication` | `no` | good |
| `kbdinteractiveauthentication` | `no` | good |
| `pubkeyauthentication` | `yes` | |
| `permitrootlogin` | `without-password` (key only) | see below |
| `permitemptypasswords` | `no` | |
| `authenticationmethods` | `any` | with both password methods off, that is key only |
| `maxauthtries`, `logingracetime` | 6, 120 s | defaults |
| `x11forwarding`, `allowtcpforwarding` | `yes`, `yes` | defaults, more than needed |

- **Root can log in with a key.** `/root/.ssh/authorized_keys` has one key and no
  forced command; `ubuntu` has two. This is a choice to make on purpose:
  `PermitRootLogin no` unless something needs it. Do it in a session that stays
  open, since a wrong change locks the VM.
- About 590 failed or invalid-user attempts in the last 24 hours, all rejected:
  ordinary internet scanning against a password-less server.
- Settings come from `/etc/ssh/sshd_config` and
  `sshd_config.d/60-cloudimg-settings.conf` (`PasswordAuthentication no`).

## Where the IP address is still the application URL

Nothing below was changed. None of it breaks while the IP endpoint stays.

| Where | What it does with the IP | Recommendation |
| --- | --- | --- |
| GitHub secret `OCI_HOST` (value: the IP) | The deploy workflows use it as the SSH host and as `https://$OCI_HOST` for post-deploy checks and the port 8000 probe | Leave. It works because the IP endpoint stays. If it moves to the name, SSH then depends on DuckDNS. Decide after PR #68 |
| `infra/nginx/document-storage.conf` and `infra/terraform/bootstrap/docstore-enable-gateway.sh` | The IP gateway; the script rewrites the IP for other VMs | Keep. The domain is a separate file so other VMs are unaffected |
| `docs/DEPLOYMENT.md` examples (`API=https://129.80.227.209`, the `curl` blocks) | Examples and certificate commands for the IP certificate | The base URL line and quick answers now name the domain. Update the examples when the IP endpoint is retired |
| `docs/HW3-M1-EVIDENCE.md` | Milestone 1 evidence | Leave: it records what was true then |
| `docs/HW3-M2-INFRASTRUCTURE-AUDIT.md`, `HW3-M2-TERRAFORM.md`, `infra/terraform/**` | The VM's ephemeral address as an inventory fact | Leave |
| `infra/terraform/scripts/adoption/*` (`health-check.ps1`, `host-check.sh`) | Public checks and SSH by IP from `adoption.json` | Leave |
| `tests/test_infra_files.py`, `test_terraform_infra.py`, `test_nginx_gateway.py`, `test_load_report.py` | Pin the IP in the gateway file or use it as a fixture | Unchanged |
| The agent service | None: it calls the API at `http://api:8000` on the Compose network | Nothing to do |

## For Dayana: authentication and the OAuth callbacks

**Compatibility with the merged authentication work (checked 2026-12-02 against `hw3-milestone2` at `f5ed53b`).** Nothing in
this branch changes `infra/nginx/document-storage.conf`, `infra/nginx/slack-auth-map.conf`, the gateway route lists or any
application code, and it implements no bearer forwarding. Specifically:

* **Her map applies to both names without a change here.** `$docstore_auth_realm` is defined **once**, by the `map` in
  `document-storage.conf`; the domain file defines no map and its server block only uses the variable. Her opt-in
  `slack-auth-map.conf` is a *replacement* for that one map, so installing it later changes the behaviour of the address and
  the domain together.
* **The two 443 blocks stay in step.** The domain server is a copy of the address server apart from the name and the two
  certificate paths, and a test fails if they differ. When bearer forwarding or any other change is made to the address server
  block (today both strip `Authorization` before the API, as `authentication.md` says), make the same change to the domain
  block in the same PR.
* **Forwarded headers are already right on both:** `X-Forwarded-Proto $scheme` is set on every proxied location of both servers,
  which her notes require Nginx to overwrite.
* **Origin.** `authentication.md` says to set `PRODUCTION_AUTH_ORIGIN` to the exact HTTPS origin and to move from the address to
  the team's domain once DNS and TLS exist. They now do: the origin to use is `https://syncflow.duckdns.org`.

The callbacks, from the code, for registration with each provider:

| Flow | Starts at | Callback path | Setting that holds the full URL | Production value to register |
| --- | --- | --- | --- | --- |
| Slack sign-in | `GET /v1/auth/slack/start` | `/v1/auth/slack/callback` | `SLACK_REDIRECT_URI` | `https://syncflow.duckdns.org/v1/auth/slack/callback` |
| Dropbox (per user) | `POST /v1/connections/dropbox/start` | `/v1/auth/dropbox/callback` | `DROPBOX_USER_REDIRECT_URI` | `https://syncflow.duckdns.org/v1/auth/dropbox/callback` |
| Google Calendar | `POST /v1/connections/calendar/start` | `/v1/auth/calendar/callback` | `GOOGLE_CALENDAR_REDIRECT_URI` | `https://syncflow.duckdns.org/v1/auth/calendar/callback` |
| Trello | `POST /v1/connections/trello/start` | `/v1/auth/trello/callback` | `TRELLO_USER_REDIRECT_URI` | `https://syncflow.duckdns.org/v1/auth/trello/callback` |

Register each in that provider's console and keep the `localhost` entries beside them for development. Nothing was registered here
and no credential was touched.

**What this branch does not do (and is not the place for):** install `slack-auth-map.conf` on production (it is opt-in and meant
for after production sign-in is enabled and verified, her call); forward a bearer `Authorization` header or a cookie to the API
or the agent; enable any authentication flag; register any callback. Production still runs the Milestone 1 application, whose
only protection is the gateway's Basic login, and the first M2 deployment with her authentication is a separate step.

## For other clients (Laya and anyone calling the API)

- Change the base URL to `https://syncflow.duckdns.org`. Nothing else changes:
  same routes, same login, same responses, same `X-Request-ID`.
- Keep certificate verification on. Do not use `curl -k` or `verify=False`. If a
  Windows Python script fails to verify, see
  [the Windows note](#a-client-problem-seen-on-windows).
- A monitor should use `GET /health` or `HEAD /health` on the name (public).
  `/health/provider` calls Dropbox and needs the login.
- Anything that pinned the IP certificate or the IP in a hostname check will
  fail on the domain, and the reverse. Do not pin either; both certificates
  renew.
- `OCI_HOST` for the deploy workflows stays the IP for now (above).

## Install on another VM

The domain file is not installed by the bootstrap script.

```bash
# on the VM, once, after DNS points here and port 80 is open
sudo /opt/certbot/bin/certbot certonly --webroot -w /var/www/acme \
  -d syncflow.duckdns.org --cert-name docstore-domain --key-type ecdsa
# add --dry-run first; it talks to the staging CA and issues nothing
sudo install -m 0644 infra/nginx/document-storage-domain.conf /etc/nginx/sites-available/document-storage-domain.conf
sudo ln -s /etc/nginx/sites-available/document-storage-domain.conf /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo install -m 0644 infra/certbot/docstore-certbot /etc/cron.d/docstore-certbot
```

**What is on production today is the Milestone 1 gateway.** Its two 443 servers
have no `/agent/` route. `infra/nginx/document-storage.conf` and
`document-storage-domain.conf` in this repository are the Milestone 2 pair, with
the `/agent/` location in both. Production's domain file was generated from the
file production already runs, so that the two names behave identically. When the
Milestone 2 gateway is installed, replace both files together from the same
release, never one of them.

## Risks

1. **The IP address is ephemeral.** The DuckDNS record and the IP certificate
   both name it. If the VM is stopped and started, replaced, or its address
   released, the domain stops resolving to the VM until DuckDNS is updated by
   hand (there is no update job), and the IP certificate stops matching.
   A reserved public IP would remove this; it is an OCI change and was not made.
2. **DuckDNS is a free third-party service** with no SLA; the domain is only as
   available as it is. Let's Encrypt validation also depends on it each renewal.
3. **The IP certificate is short-lived.** It renewed on 2026-12-02 ([verified](#certificate-renewal)) and now ends
   2026-12-08 16:25 UTC. If a renewal ever fails, it lapses within days: check `certbot certificates` before that date.
4. **Production's image store blocks an official release** until it is changed
   deliberately ([above](#the-image-store)).
5. **Root SSH login with a key is allowed.**
6. **No HSTS header** is sent on either name. Not added: it would pin browsers to
   HTTPS for a name that depends on a free DNS service.
7. **Authentication on production is still the gateway's Basic login only**, on both names (it runs the Milestone 1 application).
   The merged Milestone 2 authentication is opt-in and not deployed; see
   [the compatibility notes](#for-dayana-authentication-and-the-oauth-callbacks).
8. The two 443 server blocks are copies. A test fails if they differ in
   anything but the name and the certificate paths. A second test
   (`tests/test_nginx_domain_gateway.py`) runs both files together in one real Nginx, as on production, and checks that the
   address and the domain answer the same public and protected routes, each with its own certificate chosen by the name asked
   for, with the same 401, 413 and redirect behaviour, and that Dayana's opt-in `slack-auth-map.conf` applies to both. It is
   skipped where `nginx` and `openssl` are not installed (CI installs them). Last run: 2026-12-02 with Nginx 1.24.0 (the
   production version), 276 passed together with the existing gateway tests.
