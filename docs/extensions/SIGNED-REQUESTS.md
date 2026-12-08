# Signed requests between clients and the API (extension: Security and access control)

The Slack bot is a client that runs outside our interfaces and holds no user session. It calls the API only with a
request Slack signed, and the API, not the bot, decides who the user is. Code: `app/auth/slack_bot.py` (API route
`POST /v1/auth/slack/bot-token`) and `clients/slack` (the bot). Written Dec 8, 2026. Owner: Annie; the bot and the
route are Laya's (#105), deployed in `hw3-m2-1.1.0`.

**Scope and limits.** The signature is Slack's (v0, HMAC-SHA256 over the timestamp and the exact body, with the app's
signing secret); the team built the API's check of it, the replay store, the bot's own secret and the mapping to a user.
It signs the exchange of a Slack request for a short credential, not every API call after it (section 3).

## 1. How a request is checked

```
Slack ──signed request──► bot ──same bytes + headers + X-Bot-Secret──► API  POST /v1/auth/slack/bot-token
                                                                         1. X-Bot-Secret matches          else 401
                                                                         2. signature and timestamp present else 401
                                                                         3. timestamp within 5 minutes     else 401
                                                                         4. HMAC over v0:timestamp:body    else 401
                                                                         5. workspace allowed              else 403
                                                                         6. signature not seen before      else 409
                                                                         7. Slack user linked to an account else 403 + sign-in link
                                           ◄──── 5-minute bearer credential for that user ────┘
```

The bot checks Slack's signature too, so unsigned traffic is refused before it reaches the API. At the gateway the
token route is closed to the outside, and the bot's network address can reach nothing on the API except that route.

## 2. How the API decides who the user is

Only from the signed body: the `team_id` and `user_id` of a slash command, or `team.id` and `user.id` of a button
click. The pair must match a `SlackIdentity` row, which exists only after that person signed in once with "Sign in with
Slack" (OpenID Connect) on the web, and the account must not be disabled. Nothing the bot adds, and no header, can name
a user. The credential issued is the same kind the CLI receives, so every later call goes through the same per-user
checks: Bob's button on Alice's proposal is refused like any other cross-user request.

## 3. What the signature proves, and what it does not

| Proves | Does not prove |
| --- | --- |
| Slack produced this exact body at this time, less than 5 minutes ago (step 4 fails on any changed byte) | The HTTP method or path: Slack does not sign them. The API accepts the signature at one `POST` route only, which the gateway does not expose; the bot reaches it on the internal network |
| The request comes through our bot (step 1) | That the bot is uncompromised: whoever holds both the signing secret and the bot secret can obtain a credential for any linked user in the allowed workspace |
| It is used once: the signature is stored as a hash for 10 minutes, twice the 5-minute window, in the database, so a replay is refused after a restart too | Anything about calls made later with the 5-minute credential: those are bearer requests, not signed ones |

The nonce the extension describes is the signature itself: it is unique per Slack request and is recorded on first use.

## 4. Demonstration and checks

Test run: [signed-requests-tests-2026-12-08.md](../evidence/security/signed-requests-tests-2026-12-08.md), 34 passed.

| Case | Expected | Test |
| --- | --- | --- |
| Valid signed command | `200`, a 5-minute credential for that Slack user's account | `test_a_signed_request_gets_a_short_token_for_that_slack_user` |
| Valid signed button click | `200`, mapped from the signed payload | `test_a_button_click_is_mapped_from_its_signed_payload` |
| Missing signature or timestamp | `401` | `test_a_request_missing_its_signature_or_timestamp_is_refused` (added with this page) |
| Stale: 301 s old, or 301 s in the future | `401` | `test_an_old_request_is_refused`, `test_a_timestamp_from_the_future_is_refused_like_an_old_one` (added) |
| Replayed | `409`; one replay row | `test_a_replayed_request_is_refused` |
| Replayed after the API restarts | `409` | `test_a_replay_is_still_refused_after_the_api_restarts` (added) |
| Altered: body changed to another user, signature kept | `401` | `test_a_changed_body_breaks_the_signature` |
| Wrong signature | `401` | `test_a_wrong_signature_is_refused` |
| Not from our bot | `401` | `test_the_bot_must_present_its_own_secret` |
| Another workspace | `403` | `test_another_workspace_is_refused` |
| Slack user never signed in | `403` with a sign-in link | `test_a_slack_user_who_never_signed_in_gets_a_sign_in_link` |
| The bot forwards Slack's bytes unchanged, with its secret | the API verifies the same bytes | `clients/slack/tests/test_bot.py::test_without_dev_sign_in_the_api_decides_who_the_user_is` |
| An altered approval button, or another user's click | refused by the API; nothing saved | `test_a_tampered_button_is_refused_by_the_api`, `test_someone_else_cannot_approve_my_proposal` |
| The bot's address reaches only the token route | every other route refused | `tests/test_slack_bot_peer_restriction.py` |

All of these run in CI on every pull request (the main test job and the Slack bot job).
