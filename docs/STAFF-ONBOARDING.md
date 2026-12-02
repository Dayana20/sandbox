# Restricted-launch staff onboarding

This is the five-minute start guide for the HW3 Milestone 2 Project Review Agent at
`https://syncflow.duckdns.org`. The service is a restricted course launch, not a general production service. Start only after
the launch coordinator confirms that the release is open.

## Before you start

The launch coordinator must confirm all of these:

- your Slack account is in the allowed test workspace;
- you are using dedicated Dropbox, Trello and Google test accounts, not personal or production accounts;
- your Dropbox has `/projects/<TESTKEY>/`, and your Trello test board has at least one open list for that key;
- the provider you need is enabled. Providers are activated one at a time during rollout, so a missing connection may be
  intentional.

Never send anyone a cookie, token, password, OAuth code or provider data. The team will never ask for one in chat.

## Install and sign in

From a repository clone with Python 3.14:

```bash
python -m pip install -e "clients/cli"
export DOCUMENTAGENT_API_URL=https://syncflow.duckdns.org
export DOCUMENTAGENT_AGENT_URL=https://syncflow.duckdns.org/agent
documentagent login
documentagent whoami
```

`login` opens Slack in the browser and returns through a loopback callback. Approve only if the browser shows the exact
`syncflow.duckdns.org` origin and your test workspace. `whoami` must show your own test identity. If it shows anyone else, stop
without running a workflow and contact the team.

Provider connection consent also happens in the browser. Connect only the test accounts assigned to you and never paste a
provider token into the CLI. The launch coordinator will tell you when each provider is ready.

## Safe first tasks

Replace `<TESTKEY>` and `<list-id>` with the test project and Trello list assigned to you.

```bash
documentagent readiness <TESTKEY> --list <list-id>
documentagent ask "Which projects do I have?"
documentagent review <TESTKEY> <YYYY-MM-DD> --list <list-id>
```

`readiness` is read-only. The review command shows the complete proposed document before anything is saved. Choose reject or
later for the first run. On a later run, approve only a proposal whose project, path and contents you recognize. After approval,
check that the document exists only in your test Dropbox.

Finish with:

```bash
documentagent logout
documentagent whoami
```

The second command must report that you are signed out. For a lost device, sign in from a trusted browser at
`https://syncflow.duckdns.org/v1/auth/cli` and choose **Sign out other devices**.

Full CLI commands and status words are in the [CLI guide](../clients/cli/README.md). A failed provider step may be expected while
rollout is staged; the output must name the failed step and must not silently use another user's or the shared account.

## Launch limits and stop conditions

- Test accounts only; at most 10 simultaneous active users.
- Keep files at 10 MiB or less. Coordinate one larger upload at a time, and upload nothing above 50 MiB while others are using
  the service.
- Work only under your assigned `/projects/<TESTKEY>/`. Do not load-test, run an overload scenario or use real team data.
- Approval is mandatory before every write. Rejecting a proposal must write nothing.
- Stop immediately if you see another user's project, connection, workflow, proposal, agent run or file; if a revoked login
  still works; if a write happens without approval; or if the service reports an uncertain write. Record the time and run id,
  but do not copy provider contents or credentials.

Use the course team channel for help. Contact Dayana for access and provider connections, Laya for CLI behavior, Yashwanth for
deployment or availability, Shini for database recovery, and Annie for metrics or alerts. For a security stop, tag the whole
team and do not retry until an owner clears it.
