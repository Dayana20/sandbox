# Deployment: setup, operation and teardown

How the Document Storage API is run on Oracle Cloud (OCI), how to deploy a new version, how to find out what went wrong, and how to take everything down again.

## Status of this document

- **What runs today (Dec 8, 2026):** the Milestone 2 release [`hw3-m2-1.1.0`](https://github.com/Dayana20/sandbox/releases/tag/hw3-m2-1.1.0) (commit `b24857a`, deployed Dec 7): the API, the agent, PostgreSQL and the Slack bot in four containers, behind the Nginx gateway at `https://syncflow.duckdns.org`, with Slack sign-in and each user's own provider connections. The first Milestone 2 release ([`hw3-m2-1.0.0`](https://github.com/Dayana20/sandbox/releases/tag/hw3-m2-1.0.0)) went live on Dec 3 at 05:08 UTC. Releases are deployed by image digest and rolled back to a recorded digest: [HW3-M2-RELEASE-ENGINEERING.md](HW3-M2-RELEASE-ENGINEERING.md#stage-1f-the-api-and-agent-release-current-contract).
- **Infrastructure as code:** the production VM, its network and its boot volume are in Terraform (`infra/terraform/envs/production`, imported Dec 1 with no change), and a disposable lab environment is created and destroyed from `infra/terraform/envs/disposable` ([HW3-M2-TERRAFORM.md](HW3-M2-TERRAFORM.md)). The Nginx files, the password file and certificate renewal are still installed by hand.
- **Observability:** metrics on both services, structured logs with a request id, and an alert checker on the VM ([OBSERVABILITY.md](OBSERVABILITY.md), [runbook](runbooks/observability.md)); there is no distributed tracing system.
- **The rest of this file,** from [Setup (once)](#setup-once) on, is the single-container Milestone 1 setup, verified on Nov 28. It is kept for setting up a new host and for teardown; the Milestone 2 release and rollback follow the release-engineering document above.

## Quick answers

**Where is the service running?** On one OCI VM named `document-storage-api` (Ubuntu 24.04, VM.Standard.E2.1.Micro, 1 GB of memory, public IP `129.80.227.209`). Nginx runs on the VM itself. The containers are `document-storage-api`, `document-storage-agent`, `document-storage-db` and `document-storage-slack`, run from `~/sandbox` on the VM by the release tool.

**How do I access it?** Over HTTPS at `https://syncflow.duckdns.org` (trusted Let's Encrypt certificate). `https://129.80.227.209` keeps working during the move and is served by the same gateway ([Domain name](HW3-M2-DOMAIN-HTTPS.md)). A few URLs are open; everything else needs a login ([Public and protected endpoints](#public-and-protected-endpoints), [Calling the API](#calling-the-api)). Port 8000 is not reachable from outside the VM.

**How do I deploy it?** Merge a reviewed PR into `hw3-milestone2`; publish the image from the branch tip with the *Publish immutable API image* workflow (a teammate approves it); then run *Deploy verified image digest to OCI* with that SHA and the publication run id ([release engineering](HW3-M2-RELEASE-ENGINEERING.md#every-release)). The tag-based Milestone 1 workflow ([Deploy a new version](#deploy-a-new-version)) is no longer used for releases.

**Where are the logs?** Each container: `sudo docker logs document-storage-api` (or `-agent`, `-db`, `-slack`); what to search for is in the [observability runbook](runbooks/observability.md). Nginx: `/var/log/nginx/`. Alerts fired and cleared: `/home/ubuntu/.docstore/alerts.jsonl`. Certificate renewal: `/var/log/letsencrypt/letsencrypt.log` and the cron journal ([Logs and diagnosis](#logs-and-diagnosis)).

**How do I investigate a failure?** Work from the outside in: the public health check, then the listening ports, Nginx, the container, and last the logs ([Investigating a failure](#investigating-a-failure)).

**How do I roll back or tear it down?** Milestone 2: back to the previous release's recorded image digest with `scripts/deploy_release.py` ([rollback](HW3-M2-RELEASE-ENGINEERING.md#stage-1c-rollback-architecture)); [Teardown](#teardown). A rollback does not undo documents, events or cards that were already created.

## Milestone 2 (deployed Dec 3)

Production moved from the single Milestone 1 container to the Milestone 2 release on Dec 3, 2026, 05:08 UTC (deploy
run 47039934235), to `hw3-m2-1.1.0` on Dec 7, to `hw3-m2-1.2.0` on Dec 9 and to `hw3-m2-1.2.1` on Dec 15 (current). Milestone 2 adds the agent, PostgreSQL and the Slack bot and is
released by image digest. Its procedure, including the one-way move from the setup below, is in
[HW3-M2-RELEASE-ENGINEERING.md](HW3-M2-RELEASE-ENGINEERING.md#stage-1f-the-api-and-agent-release-current-contract);
how the first release was blocked and then deployed is in the
[postmortem](https://github.com/Dayana20/sandbox/pull/152).

## How it fits together

```
Consumer ──HTTPS :443──> OCI network rules ──> VM firewall ──> Nginx ──HTTP, localhost──> API container
                                                                 |                         127.0.0.1:8000
                                                       TLS, login check                    non-root user 10001
                                                                                                |
                                                                          Dropbox, Google Calendar (Team 5), Trello (Team 4)
```

| Piece | Where | File |
| --- | --- | --- |
| API image | Built on the VM from this repo | `Dockerfile` (Python 3.14, runs as user `10001`, not root) |
| Service definition | The VM | `compose.yaml` (one `api` service, restarts unless stopped, 650 MB memory limit, 128 processes, port published on `127.0.0.1` only) |
| TLS and login | Nginx on the VM | `infra/nginx/document-storage.conf`, installed by hand |
| Certificate renewal | cron and a hook on the VM | `infra/certbot/docstore-certbot`, `infra/certbot/reload-nginx.sh`, installed by hand |
| Dropbox, Trello and implementation settings | `.env` on the VM only | never in the image (`.dockerignore` excludes `.env`) or in git |
| Team 5 Google Calendar token | `~/sandbox/secrets/` on the VM, mounted read-only into the container at `/app/secrets` | never in the image (`.dockerignore` excludes `secrets`) or in git (`.gitignore`) |
| Login passwords | `/etc/nginx/.htpasswd` on the VM | never in git |
| TLS certificate and key | `/etc/letsencrypt/` on the VM | never in git |
| Deploy pipeline | GitHub Actions | Milestone 2 on (production now): `.github/workflows/publish-image.yml` builds and tests the image once and publishes it by digest; `.github/workflows/deploy-image-oci.yml` deploys that digest after an approval and rolls back on a failed check. `.github/workflows/deploy-oci.yml` is the Milestone 1 deployment (rebuild on the VM from a `deploy-oci-*` tag) and is no longer used for production |
| Test pipeline | GitHub Actions | `.github/workflows/ci.yml` (tests, lint, types, Docker build, shared conformance suite) |

The default deployment relies on Nginx Basic authentication. The gateway also
lets the application's own sign-in routes (selected `/v1` routes and the agent's
run routes) through without it; they work only when the API runs with production
sign-in enabled, and it is not a complete production flow until verified on the
lab ([HW3-M2-GATEWAY-AUTH.md](HW3-M2-GATEWAY-AUTH.md),
[authentication.md](../authentication.md)).
Legacy provider routes remain behind the Nginx login; use test accounts only.

## Public and protected endpoints

Base URL: `https://syncflow.duckdns.org`. The older `https://129.80.227.209` answers the same routes with the same rules until every client has moved ([HW3-M2-DOMAIN-HTTPS.md](HW3-M2-DOMAIN-HTTPS.md)). The examples below that still use the address work as written.

**Open, no login:**

- `GET` and `HEAD /`: a small JSON answer saying the service is up, with links to `/docs` and `/health`. It calls no provider. `HEAD` returns the headers and an empty body.
- `GET` and `HEAD /health`: liveness. It never calls Dropbox, so a Dropbox outage does not make the container look dead.
- `GET /docs`: the Swagger page.
- `GET /openapi.json`: the API description.
- `/.well-known/acme-challenge/...` on **port 80** only, so Let's Encrypt can check the certificate.

`HEAD` on anything else, including `/health/provider` and `/docs`, needs a login. This repository has no Grafana dashboard or probe definition. A monitor that uses `GET` or `HEAD` on `/` or `/health` keeps working. Point it at those, not at `/health/provider`: that URL calls Dropbox and answers 401 until the caller sends a login.

**Login required, everything else**, including:

- `/health/provider` and `/health/storage`: they call Dropbox.
- `/files` (upload, list, replace, rename or move, delete), `/files/metadata`, `/files/download`.
- `/workflows/meeting`: creates a calendar event, a Dropbox document and a Trello card.
- Any route added to the API later. The rule is "protected unless listed", so a new route is safe without anyone remembering to protect it.
- Every method other than GET on the open URLs, and any other spelling of them (`//health`, `/health/`, `/docs/`, `/%68ealth`). Only the exact plain URL is open.

Plain HTTP on port 80 only redirects to HTTPS (and serves the certificate challenge). No password is ever asked for over HTTP.

## Setup (once)

This is for building a new VM, or for checking that the existing one matches. The existing VM was set up along these lines before this revision (Nginx, the certificate, Docker); the gateway login and the files in `infra/` are what this revision adds.

### 1. OCI instance prerequisites

- A compute instance running Ubuntu 24.04 with a public IPv4 address. The current shape has 1 GB of memory; the container limit is 650 MB (see [Upload size](#upload-size)).
- Your SSH public key added to the instance, and a deploy user that can run `sudo`.
- Know the public IP: it appears in the Nginx config and in the certificate.

### 2. OCI networking and the VM firewall

Allow exactly three inbound TCP ports from the internet, and no others:

| Port | For |
| --- | --- |
| 22 | SSH |
| 80 | The redirect to HTTPS and Let's Encrypt's check |
| 443 | HTTPS |

**Do not open port 8000.** It is not needed and the API would be reachable without a login.

- **OCI:** Networking, Virtual cloud networks, the VM's VCN, its subnet's security list (or network security group): one ingress rule each for TCP 22, 80 and 443 with source `0.0.0.0/0`. Port 22 can be narrowed to your own addresses.
- **The VM's firewall:** OCI's Ubuntu images block incoming ports with iptables by default. Look at the rules, then insert the accept rules **before** the final reject rule:
  ```bash
  sudo iptables -L INPUT -n --line-numbers
  sudo iptables -I INPUT <line number of the REJECT rule> -m state --state NEW -p tcp --dport 80 -j ACCEPT
  sudo iptables -I INPUT <line number of the REJECT rule> -m state --state NEW -p tcp --dport 443 -j ACCEPT
  sudo netfilter-persistent save
  ```
  Port 22 is already open on these images. Add nothing for 8000.

### 3. Docker and Docker Compose

```bash
sudo apt-get update
sudo apt-get install -y git docker.io docker-compose-v2
```

Let the deploy user run Docker Compose with `sudo` without a password: the pipeline runs `sudo -n docker compose ...`.

### 4. The code, and the private API port

```bash
git clone https://github.com/Dayana20/sandbox.git ~/sandbox
cd ~/sandbox
git switch hw3-milestone1
```

`compose.yaml` publishes the container's port as `"127.0.0.1:8000:8000"`. That binds it to the VM's loopback address, so the only program that can reach it is Nginx on the same machine. Inside the container the API still listens on all addresses; the isolation comes from the published port, not from the application. Do not change this to `"8000:8000"`.

### 5. Dropbox credentials

```bash
cd ~/sandbox
cp .env.example .env
chmod 600 .env
# fill in DROPBOX_APP_KEY, DROPBOX_APP_SECRET, DROPBOX_REFRESH_TOKEN
```

Leave `REDIS_URL` empty: the cache and idempotency are optional and not deployed. Docker reads `.env` through `sudo`, so it can stay readable by the deploy user only.

### 6. Google Calendar token (Team 5)

In `.env`, next to the Dropbox values, choose the partner implementations. The names must stay exactly as they are:

```bash
CALENDAR_IMPL=team5
TEAM5_TOKEN_FILE=/app/secrets/team5-token.json   # a path inside the container
TRACKER_IMPL=team4
```

The token file is made by a teammate with `python -m team5_calendar.authorize` and is handed over separately. This repository never contains it.

**Permissions.** The container runs as user `10001`, which does not exist on the host. Whatever the host says about `10001` is what the container sees, because the mount is a plain bind mount. The directory therefore has to be traversable by `10001`, which a directory that is mode `700` and owned by the deploy user is not. Use this instead:

```bash
sudo install -d -o root -g root -m 0711 ~/sandbox/secrets
sudo install -o 10001 -g 10001 -m 0400 /path/to/team5-token.json ~/sandbox/secrets/team5-token.json
```

| What | Result |
| --- | --- |
| Directory `secrets/`, owned by root, mode `0711` | Anyone can pass through it to a file whose name they know. Only root can list it or add files. |
| File `team5-token.json`, owned by `10001`, mode `0400` | Only user `10001` (the container) and root can read it. Nobody can write to it, including `10001`. |
| Mount `./secrets:/app/secrets:ro` | The container cannot change it either. |

These permissions were tried on Ubuntu 24.04 with real user ids: `10001` could read the file by name but not list the directory or write; the deploy user and an unrelated user could neither read nor replace it; and the mode-700 directory owned by the deploy user was refused to `10001`. There is no `chmod 777` and nothing is world-readable. `tests/test_secret_mount.py` checks the parts that need no Linux account: that `compose.yaml` mounts the directory read-only, that the ignore files exclude it, and that Team 5's loader works with a synthetic token file.

Create the directory before the first `docker compose up`; otherwise Docker creates it as `root:root` mode `0755`, which also works but is looser.

**Replacing the token** (for example after revoking and re-authorizing). Doing it as root is the point: the deploy user cannot, on purpose. The container picks up the new file on the next request, with no restart, because Team 5's package only reads the file and keeps refreshed access tokens in memory.

```bash
# On the VM, with the new file already there:
sudo install -o 10001 -g 10001 -m 0400 /path/to/new-token.json ~/sandbox/secrets/team5-token.json
shred -u /path/to/new-token.json   # best effort; do not leave copies in /tmp

# Or stream it from your own machine without leaving a copy on the VM
# (use the full path: sudo runs the shell as root, so ~ would be root's home):
ssh <user>@129.80.227.209 "sudo sh -c 'umask 077 && cat > /home/<user>/sandbox/secrets/team5-token.json.new && chown 10001:10001 /home/<user>/sandbox/secrets/team5-token.json.new && chmod 0400 /home/<user>/sandbox/secrets/team5-token.json.new && mv -f /home/<user>/sandbox/secrets/team5-token.json.new /home/<user>/sandbox/secrets/team5-token.json'" < team5-token.json
```

**Check it from inside the container** (after the container is running), without printing the token:

```bash
cd ~/sandbox
ls -ld secrets; sudo ls -l secrets/team5-token.json        # drwx--x--x root root, then -r-------- 10001 10001
sudo docker compose exec api sh -c 'id -u; test -r /app/secrets/team5-token.json && echo "token readable"'
sudo docker compose exec api ls /app/secrets               # expected to fail: permission denied
```

Without the token and the Trello settings the storage routes still work, and `POST /workflows/meeting` returns `503 provider_not_configured` before any step runs.

### 7. Trello credentials (Team 4)

Also in `.env`, from the test account's Trello board. They are handed over separately, like the Google token:

```bash
TRELLO_API_KEY=...
TRELLO_TOKEN=...
TRELLO_LIST_ID=...
```

### 8. Nginx gateway

Nginx terminates TLS, asks for the login, and forwards to the container. The whole configuration is `infra/nginx/document-storage.conf`; read its comments, they explain each decision.

An optional, not-yet-deployed Slack session authentication map and its
prerequisites are documented in [authentication.md](../authentication.md#production-slack-sign-in-deployed-dec-3).
It replaces the existing map only after production session authentication and
trusted proxy handling have been configured and tested; the default gateway
continues to require its shared login.

**Install.** The commands below use Ubuntu's `sites-available` and `sites-enabled` layout. The config needs the TLS certificate to exist already, so on a **new** VM do the next section first.

```bash
sudo apt-get install -y nginx apache2-utils

# Find the file that serves the address today (existing VM), and keep a copy:
sudo nginx -T 2>/dev/null | grep -E '^# configuration file|server_name 129.80.227.209'
sudo cp -aL <that file> ~/nginx-site-before-gateway.conf

# Get the new file from the repo. Before the PR is merged use the PR's branch instead of hw3-milestone1.
cd ~/sandbox && git fetch origin
git show origin/hw3-milestone1:infra/nginx/document-storage.conf | sudo tee /etc/nginx/sites-available/document-storage.conf > /dev/null
sudo ln -sfn /etc/nginx/sites-available/document-storage.conf /etc/nginx/sites-enabled/document-storage.conf
# Switch off the old file for this address, or Nginx will ignore one of the two. Keep your copy.
sudo rm /etc/nginx/sites-enabled/<the old link, if it has another name>
```

`git fetch` and `git show` do not touch the checked-out files, so they do not upset the deploy pipeline's "clean working tree" check.

**Another IP address.** Change the two `server_name 129.80.227.209;` lines to the new address. If the certificate has a different name than `docstore-ip`, change the two `/etc/letsencrypt/live/docstore-ip/` lines as well. Nothing else in the file depends on the address. Then update the address in this document, `docs/HW3-M1-EVIDENCE.md` and the GitHub `OCI_HOST` secret.

**The domain name.** `infra/nginx/document-storage-domain.conf` adds `syncflow.duckdns.org` as a second 443 server, with its own certificate, next to the file above. It needs that certificate first, and it is not part of the bootstrap script: a VM without the certificate is unaffected. Install it, issue the certificate and verify it as in [HW3-M2-DOMAIN-HTTPS.md](HW3-M2-DOMAIN-HTTPS.md).

**The login (password file).** The file must exist before Nginx reloads, or no protected request can succeed (they get 401, or 403 if a login is sent; nothing reaches the API). Passwords are typed at a prompt, never on the command line and never in git:

```bash
# First person only: -c creates the file (and wipes an existing one)
sudo htpasswd -c -B /etc/nginx/.htpasswd <login name>
# Everyone else: no -c
sudo htpasswd -B /etc/nginx/.htpasswd <another login name>
# Nginx's worker processes (user www-data) must be able to read it; nobody else needs to
sudo chown root:www-data /etc/nginx/.htpasswd
sudo chmod 0640 /etc/nginx/.htpasswd
```

**Check and apply.** A failed `nginx -t` changes nothing: Nginx keeps running the old configuration until the file is fixed.

```bash
sudo nginx -t
sudo systemctl reload nginx
```

**Granting access.** Give each teammate or grader their own login name and have them choose their own password: either run `sudo htpasswd -B /etc/nginx/.htpasswd <their name>` while they type it (screen share, or have them SSH in), or send them a one-time password through a channel you trust and ask them to tell you when they are done. Do not share one login. Per-person logins are what let you revoke one person. No usernames or passwords belong in this repository, a script or a chat log.

**Revoking access.** Takes effect on the next request; no reload is needed (this is tested):

```bash
sudo htpasswd -D /etc/nginx/.htpasswd <login name>
sudo cut -d: -f1 /etc/nginx/.htpasswd        # who still has access (names only)
```

**Rotating a password:** run `sudo htpasswd -B /etc/nginx/.htpasswd <login name>` again for the same name.

**Accounts and the log.** Nginx records the login name of each request in `/var/log/nginx/access.log`, so you can see who called what.

### 9. TLS certificate prerequisites

The certificate is a Let's Encrypt certificate for the VM's IP address, issued with Certbot's webroot method. Nginx will not start with the 443 block in place until the certificate files exist.

What has to be in place before a certificate can be issued:

- Port 80 reachable from the internet (steps 2 and 8), served by the first `server` block of the config.
- The folder `/var/www/acme` exists and Nginx can read it: `sudo mkdir -p /var/www/acme`.
- Certbot installed. On the existing VM it is `/opt/certbot/bin/certbot` (version 5.10.0 on Nov 28; `sudo /opt/certbot/bin/certbot --version` shows what is there now). The path matches Certbot's own virtualenv layout, but this repository does not record how it was installed.
- The certificate named `docstore-ip`, so the files end up in `/etc/letsencrypt/live/docstore-ip/`.

**The command that issues the certificate is not given here.** Issuing a certificate for an IP address has not been validated from this repository against the installed Certbot version, so no command is written down that might not work (or might use up a rate limit). Use Let's Encrypt's current documentation for IP address certificates together with the installed Certbot, the `webroot` method, the webroot `/var/www/acme` and the certificate name `docstore-ip`, and check the result with the commands under [Certificate renewal](#certificate-renewal).

**How the challenge works.** Let's Encrypt sends a request to `http://129.80.227.209/.well-known/acme-challenge/<random name>`. Certbot has put a file with that name under `/var/www/acme`, and the port 80 block serves that path as a static file (`root /var/www/acme`, with nothing forwarded to the API and no login). If the file is there, the address is proven. Everything else on port 80 redirects to HTTPS.

To start Nginx on a new VM before any certificate exists, install a copy of the config with only the first (port 80) `server` block; put the full file in place once the certificate exists.

## Certificate renewal

Two files in `infra/certbot/` do this. Install them as root:

```bash
cd ~/sandbox && git fetch origin
git show origin/hw3-milestone1:infra/certbot/docstore-certbot | sudo tee /etc/cron.d/docstore-certbot > /dev/null
sudo chown root:root /etc/cron.d/docstore-certbot && sudo chmod 0644 /etc/cron.d/docstore-certbot
git show origin/hw3-milestone1:infra/certbot/reload-nginx.sh | sudo tee /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh > /dev/null
sudo chown root:root /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh && sudo chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh
```

| Repository file | Installed at |
| --- | --- |
| `infra/certbot/docstore-certbot` | `/etc/cron.d/docstore-certbot` |
| `infra/certbot/reload-nginx.sh` | `/etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh` |

Both are plain LF text (`.gitattributes` keeps them so; a CRLF in the hook would stop it working). The hook is committed with the executable bit.

**How renewal works.** There are two certificates: `docstore-ip` (the address, a short-lived certificate of about a week, renewed from the window Let's Encrypt suggests) and `docstore-domain` (`syncflow.duckdns.org`, 90 days). The cron file has one line for each, as root, three times a day: `certbot renew --cert-name docstore-ip --quiet` at 01:17, 09:17 and 17:17, and the same for `docstore-domain` at 01:47, 09:47 and 17:47. Each names its certificate, so the expired test certificate `docstore-ip-stage` is never touched, and the two runs are 30 minutes apart so they do not hold Certbot's lock together. When run without a terminal, Certbot waits a random time of up to about eight minutes before it starts, so a run takes several minutes. Certbot only renews a certificate that is close to its end, so most runs do nothing. The certificate inspected on Nov 28 expires on Dec 5, a week later, so there is little slack: a renewal that stops working shows up as an expired certificate within days. **Verified:** the address certificate was renewed by the scheduled job on 2026-12-02 (valid 2026-12-02 00:25 to 2026-12-08 16:25 UTC, read-only host inspection); check `certbot certificates` again before 2026-12-08. Running the check three times a day means a failed attempt is retried within hours. After a real renewal, Certbot runs every script in `renewal-hooks/deploy/`. This one runs `nginx -t`, then `systemctl reload nginx`: the reload is skipped if the configuration is invalid (`set -e`), and a reload does not drop connections. Nginx never restarts or stops.

**Is it set up and running?**

```bash
ls -l /etc/cron.d/docstore-certbot /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh
cat /etc/cron.d/docstore-certbot
systemctl is-active cron                                   # active
sudo journalctl -u cron --since "2 days ago" | grep certbot   # a line for each run
sudo /opt/certbot/bin/certbot certificates                 # name, domains, expiry, certificate path
sudo tail -n 50 /var/log/letsencrypt/letsencrypt.log       # what Certbot did on its last runs
```

**Is the certificate good?** All of these only read:

```bash
CERT=/etc/letsencrypt/live/docstore-ip/fullchain.pem
sudo openssl x509 -in $CERT -noout -subject -issuer -dates   # who issued it, valid from and until
sudo openssl x509 -in $CERT -noout -ext subjectAltName       # the SAN: should be "IP Address:129.80.227.209"
sudo openssl x509 -in $CERT -noout -checkip 129.80.227.209   # read the message: it prints "does NOT match" but still exits 0
sudo openssl x509 -in $CERT -noout -checkend 86400           # exit code 1 if it ends within 24 hours
```

What the **public** side serves can differ from the file if Nginx has not been reloaded; check that too, from any machine:

```bash
echo | openssl s_client -connect 129.80.227.209:443 2>/dev/null | openssl x509 -noout -dates -ext subjectAltName
```

**Testing renewal safely.** Never test by forcing a real renewal; that uses Let's Encrypt's rate limits and replaces the live certificate.

- Check the hook on its own. It validates the config and does a graceful reload, which changes no certificate: `sudo sh /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh`.
- A dry run talks to Let's Encrypt's **staging** server and does not replace the live certificate: `sudo /opt/certbot/bin/certbot renew --cert-name docstore-domain --dry-run --run-deploy-hooks` (and the same with `docstore-ip`). Without `--run-deploy-hooks` a dry run skips the deploy hooks, so it says nothing about the reload; with it, the hook runs `nginx -t` and a graceful reload. Both certificates passed a dry run on Dec 1 ([record](HW3-M2-DOMAIN-HTTPS.md#verification-results)). If one fails, read `/var/log/letsencrypt/letsencrypt.log` before concluding that the real renewal is broken. Expect it to sit for several minutes at the start: that is the random delay above.
- The best evidence is the real thing: after a renewal, `certbot certificates` shows a new expiry, the public check above shows the same date, and the log shows the hook ran.

**If the certificate expired or is about to.** Clients will see a certificate error; do not ask them to turn verification off. Work through this list:

1. Dates and SAN, as above. Is it really expired, or is Nginx still serving an old copy? (Compare the file with the public check; if they differ, `sudo nginx -t && sudo systemctl reload nginx`.)
2. Is cron running, and did it run? (`systemctl is-active cron`, the journal line above, and the file in `/etc/cron.d/`: a file name with a dot, wrong owner or write permission for others is silently ignored.)
3. What did Certbot say? `/var/log/letsencrypt/letsencrypt.log`.
4. Can Let's Encrypt reach port 80? Test from outside the VM: put a test file in the webroot and fetch it:
   ```bash
   sudo mkdir -p /var/www/acme/.well-known/acme-challenge && echo ok | sudo tee /var/www/acme/.well-known/acme-challenge/test > /dev/null
   curl -i http://129.80.227.209/.well-known/acme-challenge/test       # from another machine: 200, "ok"
   sudo rm /var/www/acme/.well-known/acme-challenge/test
   ```
   A timeout points at the OCI security list or the VM's firewall; a redirect or an API error at the Nginx config (the port 80 block must be the one from `infra/nginx/document-storage.conf`).
5. Once the cause is fixed, an operator renews for real: `sudo /opt/certbot/bin/certbot renew --cert-name docstore-ip`. The hook then reloads Nginx. Check the result with the commands above.

## Credentials: where they live

- **Dropbox, Trello, partner settings:** `~/sandbox/.env` on the VM, mode `600`.
- **Google token:** `~/sandbox/secrets/team5-token.json`, owner `10001`, mode `0400`, in a root-owned `0711` directory.
- **Gateway passwords:** `/etc/nginx/.htpasswd`, hashed with bcrypt, group `www-data`, mode `0640`.
- **TLS key:** `/etc/letsencrypt/` (managed by Certbot).
- **GitHub:** the `production` environment's four `OCI_*` secrets, and the Dropbox secrets for CI.

None of these is in git, in the Docker image or in the Docker build context (`.gitignore` and `.dockerignore` exclude `.env` and `secrets/`). The workflow never prints a secret. The login is removed from the request before it reaches the API (`proxy_set_header Authorization ""`), so the API and its logs never see it.

## GitHub Actions

In the repo's **Settings, Environments**, create an environment named `production` with these secrets:

| Secret | Value |
| --- | --- |
| `OCI_HOST` | The VM's public IP or hostname (the certificate covers the IP, so use the IP) |
| `OCI_USER` | The deploy user on the VM |
| `OCI_SSH_PRIVATE_KEY` | A private key whose public key is in that user's `~/.ssh/authorized_keys`. Use a key made only for deploys |
| `OCI_KNOWN_HOSTS` | The VM's host key line, from `ssh-keyscan <OCI_HOST>` |

For the conformance job in CI, add these under **Settings, Secrets and variables, Actions**: `DROPBOX_APP_KEY`, `DROPBOX_APP_SECRET`, `DROPBOX_REFRESH_TOKEN`.

## Deploy a new version

1. Merge the change into `hw3-milestone1` through a reviewed PR, and wait for CI to pass.
2. If the change touches `infra/` or this document's setup, an operator installs it first ([Operator checklist](#operator-checklist-for-this-revision)). The workflow never installs or changes Nginx, the firewall or certificates.
3. Tag that commit with a **new** name and push the tag. A tag that already exists will not trigger anything.
   ```bash
   git switch hw3-milestone1 && git pull
   git tag deploy-oci-$(date +%Y%m%d-%H%M)
   git push origin deploy-oci-<the tag you made>
   ```
4. The **Deploy Document Storage API to OCI** workflow then connects to the VM (SSH host key checked against `OCI_KNOWN_HOSTS`) and:
   - refuses to run if the VM's checkout has local changes, `.env` is missing, or `hw3-milestone1` moved since the tag
   - fast-forwards the VM to that commit, rebuilds the image and restarts only the `api` container
   - waits up to 90 seconds for `GET /health` on `127.0.0.1:8000`
   - checks that Docker publishes port 8000 on `127.0.0.1` only, that nothing listens on it on any other address, and that `GET /` answers
   - then, from the GitHub runner and through the public address with certificate verification on: `GET /health` and `GET /` over HTTPS, a protected URL (`/health/provider`) answers **401** without a login, `http://` redirects to HTTPS, and port 8000 does not answer from the internet
   - prints "Deployment verified" only when every one of those passed

   It uses no login and writes to no provider: the protected request is refused by Nginx before it reaches the API.
5. If a check fails, the run is red, but **the new container is already running**: the workflow does not roll back. See [Investigating a failure](#investigating-a-failure) and [Roll back](#roll-back).
6. The checks above do not log in. Do the authenticated check yourself ([Calling the API](#calling-the-api)) and record it in [HW3-M1-EVIDENCE.md](HW3-M1-EVIDENCE.md).

## Calling the API

Use HTTPS with certificate verification on (never `curl -k`). For a person at a terminal, `-u <name>` makes curl ask for the password, so it is not in the command or the shell history.

For a script, put the login in the environment (`DOCSTORE_BASIC_USER` and `DOCSTORE_BASIC_PASSWORD`), not in the URL and not after `-u`. curl then reads them from a config on its standard input, so the password is not in the process list either:

```bash
curl --config - "$API/health/provider" <<EOF
user = "${DOCSTORE_BASIC_USER}:${DOCSTORE_BASIC_PASSWORD}"
EOF
```

A Python client does the same with `scripts/gateway_auth.py`. With the two variables unset, `optional_basic_auth()` returns `None` and the request carries no login, which is what a local server expects:

```python
import os
import requests
from scripts.gateway_auth import optional_basic_auth

requests.post(
    os.environ.get("DOCSTORE_BASE_URL", "http://127.0.0.1:8000") + "/workflows/meeting",
    json={"title": "HW3 deployed test", "start": "2026-12-01T15:00:00-05:00", "end": "2026-12-01T15:30:00-05:00"},
    auth=optional_basic_auth(),
    timeout=30,
)
```

The in-process scripts (`scripts/demo_idempotency.py`, `scripts/demo_metadata_cache.py`, `scripts/verify_dropbox.py`, and the two smoke scripts) call the app or a provider directly. They do not go through Nginx, so they take no gateway login. The shared conformance suite is the same: CI points it at `http://127.0.0.1:8000`. It has no place to send a gateway login, so do not point it at the public address.

```bash
API=https://129.80.227.209
curl -i "$API/"                                        # 200, no login
curl -i "$API/health"                                  # 200, no login
curl -i "$API/health/provider"                         # 401 without a login
curl -i -u <your login name> "$API/health/provider"    # 200 {"status":"ok"} if Dropbox works

curl -i -u <your login name> -X POST "$API/workflows/meeting" \
  -H "Content-Type: application/json" \
  -d '{"title": "HW3 deployed test", "start": "2026-12-01T15:00:00-05:00", "end": "2026-12-01T15:30:00-05:00"}'
```

To avoid typing the password each time, `curl --netrc` reads it from `~/.netrc` (mode `600`, line `machine 129.80.227.209 login <name> password <password>`). Keep that file out of any repository.

Endpoint behavior, request bodies and errors are unchanged; the login is added in front. A request with a missing or wrong login gets `401` from Nginx with `WWW-Authenticate: Basic realm="Document Storage API"` and a body that is Nginx's, not the API's JSON error envelope.

**Scripts and clients.** Any client of the deployed API must send a Basic `Authorization` header (most HTTP libraries do this when given a username and password). The shared conformance suite, `scripts/` and the examples in the README all talk to a local server at `http://127.0.0.1:8000`, which has no gateway, and CI runs the suite that way. Run them locally; do not point them at the public address unless you know the client can send a login, because their error handling expects the API's JSON.

**Swagger UI** (`https://129.80.227.209/docs`). The page and `openapi.json` are open, so the page loads without a login. The OpenAPI document does not declare a login and has no **Authorize** button: the login is not part of the API contract, and a local server does not ask for one.

The page has a **Gateway login** box above the operations. Type the login, click **Use for Try it out**, and the following Try it out calls send it. The password is held in the page only: it is cleared out of the field, not written to `localStorage` or `sessionStorage`, and not put in the address bar. **Clear** drops it. Leave both fields blank when the API is on `127.0.0.1`, where there is no gateway.

This was checked in a browser on the page the app serves: after **Use for Try it out**, Swagger's own request for `/health/provider` carried the login, the password field was empty, and the password was not in the page. Separately, the same gateway configuration accepted that kind of login and answered 401 without one. Those were two checks, not one browser session: the throwaway gateway certificate is not one a browser trusts. Large file uploads are still easier with `curl`.

## Verify a deployment from outside

Run these from a machine that is **not** the VM (not on its network, and not through a tunnel), in this order. The full procedure, with fields to fill in, is [HW3-M1-EVIDENCE.md](HW3-M1-EVIDENCE.md).

```bash
API=https://129.80.227.209
curl -i "$API/"                          # 200 {"service":...,"status":"ok","docs":"/docs","health":"/health"}
curl -I "$API/"                          # 200, empty body (HEAD stays public)
curl -i "$API/health"                    # 200 {"status":"ok"}
curl -I "$API/health"                    # 200, empty body
curl -i "$API/docs"                      # 200, the Swagger page
curl -i "$API/health/provider"           # 401: the gateway login is on
curl -I "$API/health/provider"           # 401: HEAD does not open the provider check
curl -i -u <your login name> "$API/health/provider"   # 200
curl -m 5 -i http://129.80.227.209:8000/health        # must fail: connection refused or timed out
curl -i http://129.80.227.209/health                  # 301 to https://...
```

Then the composed workflow with a login, as in [Calling the API](#calling-the-api).

## Clean up test artifacts

The composed workflow creates three real things. Delete all of them when you have looked:

- **Dropbox:** `curl -u <your login name> -X DELETE "https://129.80.227.209/files?path=/meetings/<event id>.md"`. The event id is in the workflow's response. If a run was interrupted, also look for folders named `/conformance-<random>` and `/integration-tests/...`.
- **Google Calendar:** delete the event in the test account's calendar.
- **Trello:** delete (or archive and delete) the card "Follow up: <title>" on the list.

## Logs and diagnosis

Run these on the VM, in `~/sandbox` for the Compose ones.

| What | Command |
| --- | --- |
| Application log (follow) | `sudo docker compose logs --tail 100 -f api` |
| Application log, one container | `sudo docker logs --tail 100 document-storage-api` |
| Is the container up, and for how long | `sudo docker compose ps` |
| Memory and process use | `sudo docker stats --no-stream document-storage-api` |
| Nginx: who called what | `sudo tail -n 50 /var/log/nginx/access.log` |
| Nginx: errors and refused logins | `sudo tail -n 50 /var/log/nginx/error.log` and `sudo journalctl -u nginx --since "1 hour ago"` |
| Nginx configuration is valid | `sudo nginx -t` (and `sudo nginx -T` to print what is really loaded) |
| Certbot renewals | `sudo tail -n 50 /var/log/letsencrypt/letsencrypt.log` and `sudo journalctl -u cron --since "2 days ago" \| grep certbot` |
| Certificate dates and SAN | see [Certificate renewal](#certificate-renewal) |
| What is listening, and where | `sudo ss -ltnp` |
| Is 8000 loopback-only | `ss -ltn 'sport = :8000'`: the only address must be `127.0.0.1:8000`; and `sudo docker compose port api 8000` prints `127.0.0.1:8000` |
| Is it healthy, from the VM | `curl -fsS http://127.0.0.1:8000/health` |
| Is it healthy, as users see it | `curl -fsS https://129.80.227.209/health` (from a different machine) |

`sudo ss -ltnp` should show SSH (22) and Nginx (80 and 443) on all addresses, and 8000 on `127.0.0.1` only.

**Application log format.** The application logs one line for each failed request, for example `request_failed operation=create_meeting error=permission_denied status=403 provider=yes request_id=<id>`. Those lines never contain file paths, tokens, file contents or Dropbox's own messages. Every response carries an `X-Request-ID` header: ask a user for it and search the log for it (`sudo docker compose logs api | grep <id>`). A caller can send its own id. One that is not letters, digits, `-` and `_` (a path, for example) is replaced, so it cannot be written into the log.

Every request, including a successful one, also writes one access line: `request method=GET route=/files/download status=200 duration_ms=12 request_id=<id>`. `route` is the matched template, or `unmatched`. The query string is not in it, so a document path, a token or a request body is not either. Uvicorn's own access log, which prints the raw URL, is turned off in the application and the image is started with `--no-access-log`. `compose.yaml` does not configure log rotation, so Docker keeps a container's log until the container is removed (each deploy replaces the container).

**Nginx access log.** `/var/log/nginx/access.log` uses `log_format docstore`: the client address, the login name, the time, the method, the path with no query string, the status, the size, the duration and the request id. A download of `/files/download?path=/meetings/notes.md` is logged as `GET /files/download`. The password is not logged. Keep the file readable by operators only.

**Nginx error log.** A failed login is logged at info, and that line quotes the raw request, query string included. The config sets `error_log` to the `error` level, so ordinary 401s are not written. Keep it there: do not switch this file to `info` or `debug`. A line that is an error (the upstream timed out, the body was over the limit) still quotes the raw request, so a timeout on a download can put the document path in `/var/log/nginx/error.log`. Treat that file as sensitive. Search the access log for ordinary requests.

**No metrics or tracing.** There is no Prometheus, no distributed tracing and no alerting in this repository. The health checks, the logs above and the deploy workflow's checks are all there is.

### Investigating a failure

From the outside in. Stop at the first step that fails.

1. **Does the public health check answer?** `curl -i https://129.80.227.209/health` from another machine. A certificate error: [Certificate renewal](#certificate-renewal). A timeout: OCI security list or VM firewall for 443 ([step 2](#2-oci-networking-and-the-vm-firewall)). A `502` from Nginx: the container is down or not on 8000. A `401` or `403` on a protected URL is the gateway working; check the login, and `/etc/nginx/.htpasswd` exists and is readable by `www-data` (with a missing file every login fails).
2. **Is Nginx up and the config valid?** `sudo systemctl status nginx`, `sudo nginx -t`, then the Nginx error log.
3. **Is the container up?** `sudo docker compose ps`. If it is restarting or exited, read `sudo docker compose logs --tail 200 api`. A usual cause is a bad `.env` or a bind-mount problem. If `.env` is missing, the deploy workflow stops before doing anything.
4. **Does the API answer locally?** `curl -fsS http://127.0.0.1:8000/health`. If this works and the public one does not, the fault is between Nginx and the outside.
5. **Is it Dropbox, Calendar or Trello rather than us?** `/health` never calls a provider and `/health/provider` calls Dropbox. A `503 provider_not_configured` from the workflow means a Calendar or Trello setting is empty. A `403` or `502` with `provider=yes` in the log line means the provider refused or failed. Check the token for that provider.
6. **Did the last deploy cause it?** `git -C ~/sandbox log -1 --oneline` shows the deployed commit. If it is the new one and the old one worked, [Roll back](#roll-back).
7. **The deploy workflow failed.** The run's log says which check. `Expected 401` on `/health/provider` means the gateway login is not on yet (Nginx still has the old config): finish the Nginx steps. `port 8000 answers from the public internet` means a firewall or security rule still allows 8000, or the Compose file was changed back to `"8000:8000"`.

## Operator checklist for this revision

Do these in order, on the VM, **before** tagging the deploy. Steps 1 to 4 are safe to do first: Nginx forwards to the container that is already running on `127.0.0.1:8000`, and the only visible change is that protected URLs ask for a login. Tell everyone who calls the API, and give them a login, before step 3.

1. **Install the Nginx configuration** ([Nginx gateway](#8-nginx-gateway)): back up the current file, install `infra/nginx/document-storage.conf` into `sites-available`, link it into `sites-enabled`, remove the old link.
2. **Create the password file**, one login per person, with `sudo htpasswd -c -B ...` for the first and `sudo htpasswd -B ...` for the rest; `chown root:www-data`, `chmod 0640`.
3. **Check and reload Nginx:** `sudo nginx -t && sudo systemctl reload nginx`.
4. **Check the certificate renewal setup** ([Certificate renewal](#certificate-renewal)): the cron file and hook are installed with the right owner and mode and match `infra/certbot/`; `certbot certificates` shows `docstore-ip` and a future expiry.
5. **Configure Google Calendar and Trello:** add the `CALENDAR_IMPL`, `TEAM5_TOKEN_FILE`, `TRACKER_IMPL` and `TRELLO_*` values to `~/sandbox/.env`; install the token as in [step 6](#6-google-calendar-token-team-5), which uses `install -d -o root -g root -m 0711` and `install -o 10001 -g 10001 -m 0400`. Both credentials come from teammates; do not generate them here.
6. **Check the secret permissions:** the four commands under "Check it from inside the container" (the container must be running; do this after the deploy if it is the first time).
7. **Confirm port 8000 is not public:** `curl -m 5 -i http://129.80.227.209:8000/health` from another machine fails, and on the VM `ss -ltn 'sport = :8000'` shows only `127.0.0.1:8000`. Also check that the OCI security list and the VM firewall have no rule for 8000.
8. **Deploy** after the PR is approved and merged: tag `deploy-oci-<new, unique name>` and push that tag ([Deploy a new version](#deploy-a-new-version)).
9. **Verify the external API** from another machine ([Verify a deployment from outside](#verify-a-deployment-from-outside)).
10. **Ask a second person** to repeat the external checks and the composed workflow with their own login, and to confirm what they saw.
11. **Record the evidence** in [HW3-M1-EVIDENCE.md](HW3-M1-EVIDENCE.md): the tag, the commit, the workflow run, the time, the results, and that the test artifacts were deleted.

## Upload size

The API accepts a file of **150 MiB** (157,286,400 bytes), Dropbox's single-call limit, and answers `413 file_too_large` above it.

Nginx measures the whole request body, not the file alone. A multipart upload adds a boundary, the part headers and the `path` field: a few kilobytes for any normal name. `client_max_body_size` is **151m** (158,334,976 bytes), which is 150 MiB plus 1 MiB for that framing. A file the API accepts therefore gets through, and a body more than 1 MiB over the API's limit is refused by Nginx with its own HTML `413` and never reaches the container. A file that is over 150 MiB but still inside 151m reaches the API, which answers with the JSON `413`.

The body is not buffered in memory. `client_body_buffer_size` is 16k and `proxy_request_buffering` is on, so Nginx writes the rest to a temporary file and then streams it. The container has one worker and a 650 MB limit. It reads one upload into memory, about 157 MB at the limit (`docs/COST.md`). The VM has 1 GB, which covers the container, Nginx and the operating system for a single upload of that size. Two uploads at once are not possible: there is one worker. A larger file than 150 MiB would need a different upload design, not a higher gateway number. The configuration verified on the VM said `50m`. That was below the API's contract, so this revision raises it. The operator has to install the new file before the larger uploads will pass.

## Limits of this setup

- **The gateway login is not the final authentication.** It is one shared kind of gate in front of an API that has no concept of a user: everyone with a login can read, replace and delete every file, and run the composed workflow with the team's Calendar and Trello accounts. It does not replace the final milestone's per-user authentication, authorization, provider OAuth (each user acting with their own Dropbox, Calendar and Trello accounts) or tenant isolation. Use test accounts only.
- **Basic authentication has no lockout or rate limit** here, and passwords are only as good as the people who choose them. The login is protected in transit by TLS, and the plain HTTP port never asks for one.
- **One VM, one container.** A restart or an update causes a short outage. There is no second instance, no load balancer and no automatic failover.
- **Little slack in the certificate.** The one inspected on Nov 28 expired a week later, and renewal depends on cron, Certbot and port 80 staying open. Check it ([Certificate renewal](#certificate-renewal)) after any firewall or Nginx change.
- **The Nginx error log can contain a document path.** Its access log and the application's access line do not. The error log quotes the raw request on some failures, and Nginx does not let us change that text. See [Logs and diagnosis](#logs-and-diagnosis).
- **Swagger's scripts come from a CDN.** The page HTML is served by the API. The Swagger UI assets are the ones FastAPI loads from jsDelivr. A browser that cannot reach that CDN still gets the gateway login box, but not the operations. `curl` does not need the CDN.
- **Not in this repository:** the VM, network and firewall are made by hand in the OCI console (no Terraform), and the Nginx configuration and Certbot files in `infra/` are installed by hand, not by the deploy workflow.

## Roll back

Rolling back replaces the **software**. It cannot undo what the software already did: Dropbox files that were uploaded or changed, Google Calendar events and Trello cards that the workflow created stay where they are until someone deletes them ([Clean up test artifacts](#clean-up-test-artifacts)). The workflow has no automatic rollback; a failed check leaves the new container running.

**The application.** The workflow only deploys the commit `hw3-milestone1` currently points at, so the cleanest rollback is a revert PR followed by a new tag. In an emergency, on the VM:

```bash
cd ~/sandbox
git switch --detach <good-commit>
sudo docker compose up -d --build api
curl -fsS http://127.0.0.1:8000/health
```

The next workflow run switches back to `hw3-milestone1` by itself.

**Nginx.** Put back the file you saved in step 1 of the checklist, then `sudo nginx -t && sudo systemctl reload nginx`. Doing that also removes the login, so the API's unprotected routes are public again; do it only to get out of a broken gateway, and add the login back as soon as possible.

**The Google token or the passwords.** Put the previous file back the same way you replaced it ([step 6](#6-google-calendar-token-team-5)) or run `htpasswd` again.

## Teardown

1. **Stop and remove the service** on the VM:
   ```bash
   cd ~/sandbox
   sudo docker compose down --rmi local
   ```
2. **Remove the gateway and renewal setup:**
   ```bash
   sudo rm /etc/nginx/sites-enabled/document-storage.conf /etc/nginx/sites-available/document-storage.conf
   sudo rm /etc/nginx/.htpasswd
   sudo rm /etc/cron.d/docstore-certbot /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh
   sudo nginx -t && sudo systemctl reload nginx
   ```
   If the certificate is no longer needed, remove it with Certbot, and revoke it first if the key may have been exposed: `sudo /opt/certbot/bin/certbot revoke --cert-name docstore-ip`, then `sudo /opt/certbot/bin/certbot delete --cert-name docstore-ip`.
3. **Remove the credentials** from the VM: `rm ~/sandbox/.env` and `sudo rm -r ~/sandbox/secrets`.
4. **Delete the VM** (and its boot volume) in the OCI console: Compute, Instances, the instance, Terminate, with "Permanently delete the attached boot volume" ticked. Delete the public IP, VCN and security list rules created only for it, including the rules for ports 80 and 443.
5. **Remove access from GitHub:** delete the `production` environment secrets (`OCI_HOST`, `OCI_USER`, `OCI_SSH_PRIVATE_KEY`, `OCI_KNOWN_HOSTS`), and delete the deploy key's public half from anywhere else it was added.
6. **Revoke the provider access** if this deployment had its own credentials: Dropbox App Console, the app, revoke the refresh token (or remove the app from the account), then delete the Dropbox repo secrets used by CI if the conformance job is no longer needed. Revoke the Trello token (Trello, Settings, Applications) and the Google token for the calendar test account (Google Account, Security, Third-party access).
7. **Clean up test files** left in the Dropbox app folder, if any run was interrupted: folders named `/conformance-<random>` and `/integration-tests/...`, and `/meetings/` from the workflow. Normal runs delete their own.
