# Signed requests: test run (Dec 8, 2026)

Branch `annie/signed-requests` on top of `5182f7d`, Python 3.14, run from the repository root and from `clients/slack`:

```
python -m pytest -v tests/auth/test_slack_bot_token.py tests/test_slack_bot_peer_restriction.py
cd clients/slack && python -m pytest -v tests/test_bot.py -k "unsigned_or_old or tampered_button or someone_else_cannot or without_dev_sign_in"
```

```
tests/auth/test_slack_bot_token.py::test_a_signed_request_gets_a_short_token_for_that_slack_user PASSED
tests/auth/test_slack_bot_token.py::test_the_token_expires_after_five_minutes PASSED
tests/auth/test_slack_bot_token.py::test_a_wrong_signature_is_refused PASSED
tests/auth/test_slack_bot_token.py::test_a_changed_body_breaks_the_signature PASSED
tests/auth/test_slack_bot_token.py::test_an_old_request_is_refused PASSED
tests/auth/test_slack_bot_token.py::test_a_replayed_request_is_refused PASSED
tests/auth/test_slack_bot_token.py::test_the_bot_must_present_its_own_secret PASSED
tests/auth/test_slack_bot_token.py::test_another_workspace_is_refused PASSED
tests/auth/test_slack_bot_token.py::test_a_slack_user_who_never_signed_in_gets_a_sign_in_link PASSED
tests/auth/test_slack_bot_token.py::test_a_button_click_is_mapped_from_its_signed_payload PASSED
tests/auth/test_slack_bot_token.py::test_a_request_without_team_or_user_is_refused PASSED
tests/auth/test_slack_bot_token.py::test_a_request_missing_its_signature_or_timestamp_is_refused[X-Slack-Signature] PASSED
tests/auth/test_slack_bot_token.py::test_a_request_missing_its_signature_or_timestamp_is_refused[X-Slack-Request-Timestamp] PASSED
tests/auth/test_slack_bot_token.py::test_a_timestamp_from_the_future_is_refused_like_an_old_one PASSED
tests/auth/test_slack_bot_token.py::test_a_replay_is_still_refused_after_the_api_restarts PASSED
tests/test_slack_bot_peer_restriction.py::test_the_bots_address_reaches_nothing_but_the_token_exchange[GET-/health] PASSED
tests/test_slack_bot_peer_restriction.py::test_the_bots_address_reaches_nothing_but_the_token_exchange[GET-/files?path=/projects] PASSED
tests/test_slack_bot_peer_restriction.py::test_the_bots_address_reaches_nothing_but_the_token_exchange[POST-/workflows/meeting] PASSED
tests/test_slack_bot_peer_restriction.py::test_the_bots_address_reaches_nothing_but_the_token_exchange[GET-/health/provider] PASSED
tests/test_slack_bot_peer_restriction.py::test_the_bots_address_reaches_nothing_but_the_token_exchange[GET-/v1/whoami] PASSED
tests/test_slack_bot_peer_restriction.py::test_the_bots_address_reaches_nothing_but_the_token_exchange[GET-/v1/auth/slack/bot-token] PASSED
tests/test_slack_bot_peer_restriction.py::test_the_bots_address_reaches_nothing_but_the_token_exchange[POST-/v1/auth/slack/bot-token/] PASSED
tests/test_slack_bot_peer_restriction.py::test_the_bots_address_reaches_nothing_but_the_token_exchange[POST-/v1/auth/slack/bot-token/../../../files] PASSED
tests/test_slack_bot_peer_restriction.py::test_the_token_exchange_itself_is_not_refused_by_the_address_rule PASSED
tests/test_slack_bot_peer_restriction.py::test_other_addresses_are_unaffected PASSED
tests/test_slack_bot_peer_restriction.py::test_without_the_setting_there_is_no_restriction PASSED
tests/test_slack_bot_peer_restriction.py::test_only_exact_addresses_are_accepted[10.254.254.0/29] PASSED
tests/test_slack_bot_peer_restriction.py::test_only_exact_addresses_are_accepted[slack] PASSED
tests/test_slack_bot_peer_restriction.py::test_only_exact_addresses_are_accepted[*] PASSED
tests/test_slack_bot_peer_restriction.py::test_only_exact_addresses_are_accepted[10.254.254.11,] PASSED
============================== 30 passed in 2.64s ==============================
tests/test_bot.py::test_unsigned_or_old_requests_are_refused_before_any_work PASSED
tests/test_bot.py::test_a_tampered_button_is_refused_by_the_api PASSED
tests/test_bot.py::test_someone_else_cannot_approve_my_proposal PASSED
tests/test_bot.py::test_without_dev_sign_in_the_api_decides_who_the_user_is PASSED
======================= 4 passed, 16 deselected in 0.32s =======================
```
