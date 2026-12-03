# Contract inventory (HW3-01)

What the three shared contracts and the implementations we use can actually do, checked against the code on `hw3-milestone2` at `483e58c` on Nov 30, 2026. This is the capability gate in section 2.2 of the HW3 Project Review Agent design (v4, Nov 24): its scenarios S1 and S2 are only built on operations listed here.

## Summary

| Vertical | Contract (tag) | Implementation (tag) | Reads S1/S2 need | Available? | Credentials per user? |
| --- | --- | --- | --- | --- | --- |
| Storage | `cloud-storage-api` [`0.2.0`](https://github.com/Dayana20/ospsd26-cloud-storage/tree/0.2.0) | Ours, `app/providers/dropbox/` (Dropbox SDK `12.1.0`) | Find, read and save notes | ✅ `list_files`, `download`, `create` | ✅ Possible: `DropboxStorage(client)` takes a client per instance |
| Issue tracker | `issue-tracker-contract` [`v1.1.0`](https://github.com/Tyler-Arciniaga/OSPSD-Team-4/tree/issue-tracker-contract-v1.1.0) | Team 4 Trello `team-4-issue-tracker-trello-v1.2.0` (was v1.0.0) | Open issues for a project | ⚠️ `list_issues(limit)` returns open cards, newest first; no project field | ✅ Since v1.1.0 (Nov 25): `TrelloIssueProvider(api_key=, token=, list_id=)` per instance; used per user since Dec 2 |
| Calendar | `calendar-contract` [`v0.1.0`](https://github.com/Airbus-A330/OSPSD-Calendar/tree/v0.1.0) | Team 5 Google Calendar `team5-calendar-v0.2.0` (was v0.1.0) | Upcoming meetings | ❌ No list or search; only `get(event_id)` | ✅ Since v0.2.0 (Nov 29): `create_calendar_service(credentials=…)` in memory, no token file; used per user since Dec 2 |

## Operations per contract

| Contract | Operations | Data returned |
| --- | --- | --- |
| Storage `DocumentStorage` (0.2.0) | `create`, `replace`, `download`, `get_metadata`, `list_files` (one folder, every page, sorted), `move`, `delete`, `check_health` | `FileInfo`: `id`, `name`, `path`, `size`, `modified_at` (UTC `Z`), `etag`, `type` |
| Issue tracker `IssueProvider` (1.1.0) | `create_issue(title)`, `get_issue(id)`, `list_issues(limit)` (max 100), `update_issue(id, changes)`, `delete_issue(id)` | `Issue`: `id`, `title` only. Titles up to 256 characters |
| Calendar `CalendarService` (0.1.0) | `create(CreateEvent)`, `get(id)`, `replace(id, ReplaceEvent)`, `delete(id)` | `Event`: `id`, `title`, `start`, `end` (RFC 3339 with offset) |

Our service also exposes its own storage interface (`app/providers/base.py`), whose create method is still named `upload` rather than the contract's `create`. Other teams consume the contract-shaped standalone package (`packages/team1_dropbox`, #49) instead.

## What this means for S1 and S2

| Scenario step | Plan | Contract path |
| --- | --- | --- |
| Read project notes | `list_files("/projects/<key>")`, then `download` each note | Storage, ours |
| Read open issues | `list_issues(limit=100)`, keep issues whose title contains the project key (for example `[ATLAS]`) | Issue tracker, Team 4 |
| Read the review meeting | **Gap.** The calendar cannot be listed. **Proposed:** our database records every event our service creates (`workflow_steps` / proposals), and S1/S2 read those by id with `get` | Calendar, Team 5 |
| Save the review pack (after approval) | `create("/projects/<key>/reviews/<date>.md", …)`, then read back with `get_metadata` | Storage, ours |
| Schedule the next review (S3, optional, after approval) | `create(CreateEvent)`; its id is stored so later reads can `get` it | Calendar, Team 5 |

Consequences, stated in the product brief and DESIGN.md:

- The agent only knows about meetings our service scheduled. A meeting created directly in Google Calendar is invisible to it.
- Issue "belongs to project" is a title convention, not a field. Issues without the key in the title are missed.
- `list_issues` already returns only open (not archived) cards, so "open issues" needs no extra filter.

## Credential injection (for per-user connections, Dayana's HW3-08)

| Implementation | How credentials arrive today | Per-user possible without a contract change? |
| --- | --- | --- |
| Storage (ours) | `get_dropbox_client()` builds one cached client from `DROPBOX_*` in `.env` | Yes. Build `DropboxStorage(dropbox.Dropbox(oauth2_refresh_token=<user's>, app_key=…, app_secret=…))` per request. The cached global client must not be used for user requests |
| Calendar (Team 5) | `create_calendar_service(token_file=TEAM5_TOKEN_FILE)` | Yes. One service per user, bound to that user's token file (written from the decrypted connection, deleted after the request) |
| Issue tracker (Team 4) | `_credentials()` and `_target_list_id()` read `os.environ["TRELLO_API_KEY"]`, `["TRELLO_TOKEN"]`, `["TRELLO_LIST_ID"]` on every call | **No.** Every user shares the process's Trello account. Changing `os.environ` per request is unsafe under concurrent requests |

## Errors and ids

| Contract | Error type | Uncertain outcome signal | Our mapping |
| --- | --- | --- | --- |
| Storage | Our `StorageError` subclasses | `502 provider_error` | HW1/HW2 table in [DESIGN.md](../DESIGN.md) section 5 |
| Issue tracker | `ServiceError(code, message, provider_involved)`; Team 4 also sets `may_have_applied` on failed creates | `OUTCOME_UNKNOWN_CODES` = `provider_error`, `internal_error` | `app/integrations/issue_tracker.py` |
| Calendar | `CalendarError(code, message, retryable)` | `PROVIDER_ERROR` after the write started | `app/integrations/calendar.py` |

All ids are opaque strings owned by the provider: Dropbox `id:…` (survives move and replace), Trello card id (24 hex characters), Google event id.

## Verified so far

| Check | Result | Evidence |
| --- | --- | --- |
| Live run of all three real implementations | ✅ Nov 18 | [HW3-M1-EVIDENCE.md](HW3-M1-EVIDENCE.md) section 1c |
| Implementation swap by configuration (`CALENDAR_IMPL`, `TRACKER_IMPL`) | ✅ | Evidence section 2, `tests/test_workflow_meeting.py` |
| Forced dependency failure with undo | ✅ | Evidence section 3 |
| Test-account credentials (Google, Trello) through Team 4/5 packages | ✅ Nov 28 | Create, read back, delete each |
| Per-user credentials | ✅ Built | Each user's own Dropbox, Calendar and Trello connection (#69, #87); Calendar and Trello go through Team 5's and Team 4's implementations (Dec 2) |
| Deployed M1 endpoint | ✅ `483e58c` via `deploy-oci-hw3-secure-20261128-222048` | Deploy run succeeded; `/health` public, file routes behind gateway login |

## Mismatches to report to owners

| # | Owner | Mismatch | Reproduction | Asked for |
| --- | --- | --- | --- | --- |
| 1 | Calendar contract (OSPSD-Calendar), Team 5 | No way to list or search events | `[m for m in dir(calendar_contract.CalendarService) if not m.startswith("_")]` returns `create, delete, get, replace` | `list_events(start, end, limit)` in a new contract tag. Team 5's v0.2.0 implementation adds `list_upcoming(start, end)`, but the shared contract v0.1.0 still has no list, so S1 keeps reading only meetings it scheduled |
| 2 | Team 4 Trello implementation | Credentials and target list come only from process environment, so one process cannot act for several users | `team_4_issue_tracker_trello/provider.py`: `_credentials()` reads `os.environ` on every call; `TrelloIssueProvider()` takes no arguments | A constructor that accepts key, token and list id. **Resolved** by Team 4 in v1.1.0 (Nov 25); we adopted v1.2.0 on Dec 2 |
| 3 | Issue tracker contract | `Issue` has only `id` and `title`: no status, labels or project | `list(issue_tracker_contract.Issue.model_fields)` → `['id', 'title']` | Not blocking; noted for a future revision |

## Owners and next steps

| Item | Owner | Next step |
| --- | --- | --- |
| Report mismatches 1 and 2 | Shini | Open issues on the owners' repositories with the reproductions above |
| Calendar read via tracked events | Shini | Persist created event ids (HW3-05) and read them with `get` (HW3-04) |
| Per-user storage and calendar clients | Shini + Dayana | Build clients from the user's connection per request once #59 lands |
| Per-user Trello | Shini | Until Team 4 changes, one shared test Trello account; recorded as a launch restriction |
