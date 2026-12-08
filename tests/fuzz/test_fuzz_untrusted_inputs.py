"""Fuzzing the code that reads untrusted input (extra credit: Fuzzing).

Each target gets generated inputs, seeded with representative ones, and two kinds of check:

- an expected validation error is fine (our 400/401 errors); any other exception is a bug, because it becomes a 500;
- a security property must hold for every input the code accepts.

Hypothesis shrinks every failure to a minimal input. Those minimal inputs are kept below as plain regression tests.
The run budget is set by the profile: `ci` (default, fast) or `fuzz` (long run), e.g.
    HYPOTHESIS_PROFILE=fuzz pytest tests/fuzz -q
Results and gaps: docs/evidence/fuzzing/README.md.
"""

import hmac
import json
import os
import string
from datetime import date
from typing import Any
from urllib.parse import urlencode

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from app.auth.slack_bot import MAX_AGE_SECONDS, SlackRequestError, slack_ids, slack_signature, verify_slack_request
from app.errors import InvalidRequestError
from app.validation import validate_path
from app.workflows.review import notes_folder, review_path, validate_inputs

# database=None: no .hypothesis/ folder in the repository or the image's build context. Failures are kept as
# @example lines instead.
settings.register_profile("ci", max_examples=300, deadline=None, database=None,
                          suppress_health_check=[HealthCheck.too_slow])
settings.register_profile("fuzz", max_examples=200_000, deadline=None, database=None,
                          suppress_health_check=list(HealthCheck))
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))

SECRET = "fuzz-signing-secret"
NOW = 1_765_000_000.0

# Text that leans on the characters these parsers treat specially, plus anything else.
TRICKY = st.sampled_from(["/", ".", "..", "\\", "\x00", "\n", "\x7f", "%2e", "%2f", "~", " ", "²", "٣", "２", "-", "_"])
PIECES = st.lists(st.one_of(TRICKY, st.text(max_size=8)), max_size=12).map("".join)
JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=20),
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=10), inner, max_size=4),
    max_leaves=12,
)


# --- 1. Slack request signature (runs before any login, reachable by anyone) ---------------------------------------


TIMESTAMPS = st.one_of(
    st.none(),
    st.integers(min_value=0, max_value=10**12).map(str),
    st.just(str(int(NOW))),
    st.text(alphabet=string.digits + "²³¹٣２ -+", max_size=12),
    st.text(max_size=12),
)


@given(timestamp=TIMESTAMPS, signature=st.one_of(st.none(), st.text(max_size=80)), body=st.binary(max_size=200))
@example(timestamp="1765000000", signature="\x80", body=b"")  # found by the fuzzer: compare_digest refused non-ASCII, 500
@example(timestamp="²", signature="v0=x", body=b"")  # suspected in review, confirmed: isdigit() is True, int() failed
def test_an_unsigned_or_forged_slack_request_is_refused_with_401(timestamp, signature, body) -> None:
    try:
        verify_slack_request(SECRET, timestamp, signature, body, NOW)
    except SlackRequestError as error:
        assert error.status == 401
        return
    # Accepted: only if Slack's own signature over exactly this body, and fresh.
    assert timestamp is not None and signature is not None
    assert hmac.compare_digest(signature, slack_signature(SECRET, timestamp, body))
    assert abs(NOW - int(timestamp)) <= MAX_AGE_SECONDS


@given(body=st.binary(max_size=200), age=st.integers(min_value=-MAX_AGE_SECONDS, max_value=MAX_AGE_SECONDS))
def test_a_correctly_signed_fresh_request_is_accepted(body, age) -> None:
    timestamp = str(int(NOW) + age)
    verify_slack_request(SECRET, timestamp, slack_signature(SECRET, timestamp, body), body, NOW)


@given(body=st.binary(min_size=1, max_size=200), flip=st.integers(min_value=0, max_value=199))
def test_a_signature_for_another_body_is_refused(body, flip) -> None:
    timestamp = str(int(NOW))
    signature = slack_signature(SECRET, timestamp, body)
    tampered = bytearray(body)
    tampered[flip % len(body)] ^= 0x01
    with pytest.raises(SlackRequestError):
        verify_slack_request(SECRET, timestamp, signature, bytes(tampered), NOW)


# The Slack bot repeats the check on its own public endpoints (/slack/commands, /slack/interactions). Its tests install
# it (clients/slack); this one test is skipped where it is not installed.


@given(timestamp=st.one_of(TIMESTAMPS.filter(lambda t: t is not None), st.just("\xb2")),
       signature=st.text(max_size=80), body=st.binary(max_size=200))
@example(timestamp="1765000000", signature="\x80", body=b"")  # same finding as the API's check: was a 500
@example(timestamp="\xb2", signature="v0=x", body=b"")  # "²", as the server decodes a 0xB2 byte: was a 500
def test_the_bot_refuses_an_unsigned_slack_request_without_crashing(timestamp, signature, body) -> None:
    docbot = pytest.importorskip("docbot.app")
    request = docbot.SignedRequest(body, {"x-slack-request-timestamp": timestamp, "x-slack-signature": signature})
    if request.valid(SECRET, NOW):
        assert hmac.compare_digest(signature, slack_signature(SECRET, timestamp, body))


# --- 2. Slack body: team and user ids (runs after the signature check) --------------------------------------------


def as_json_event(value: Any) -> tuple[bytes, str]:
    return json.dumps(value).encode(), "application/json"


def as_form(fields: dict[str, str]) -> tuple[bytes, str]:
    return urlencode(fields).encode(), "application/x-www-form-urlencoded"


BODIES = st.one_of(
    st.tuples(st.binary(max_size=200), st.sampled_from(["application/json", "application/x-www-form-urlencoded", ""])),
    JSON.map(as_json_event),
    st.fixed_dictionaries({"team_id": JSON, "event": JSON}).map(as_json_event),
    st.dictionaries(st.sampled_from(["team_id", "user_id", "payload", "text"]), st.text(max_size=20)).map(as_form),
    JSON.map(lambda v: as_form({"payload": json.dumps(v)})),
)


@given(request=BODIES)
@example(request=as_json_event(None))  # found by the fuzzer: a JSON body that is not an object had no .get, 500
@example(request=(b"[]", "application/json"))
@example(request=(b"1", "application/json"))
@example(request=as_form({"payload": "[]"}))
@example(request=(b"[" * 5000 + b"]" * 5000, "application/json"))  # deep nesting: handled, kept as a check
def test_a_signed_body_yields_two_ids_or_a_400(request) -> None:
    body, content_type = request
    try:
        team_id, user_id = slack_ids(body, content_type)
    except SlackRequestError as error:
        assert error.status == 400
        return
    assert isinstance(team_id, str) and isinstance(user_id, str)


# --- 3. Workflow inputs, and the Dropbox paths built from them ----------------------------------------------------


INPUTS = st.dictionaries(
    st.one_of(st.sampled_from(["project_key", "review_date", "schedule_meeting", "trello_list_id"]), st.text(max_size=8)),
    st.one_of(
        PIECES,
        st.from_regex(r"[A-Za-z0-9_-]{1,32}", fullmatch=True),
        st.from_regex(r"\d{4}-\d{2}-\d{2}", fullmatch=True),
        st.from_regex(r"[0-9a-f]{24}", fullmatch=True),
        st.fixed_dictionaries({"start": st.text(max_size=30), "end": st.text(max_size=30)}),  # schedule_meeting
        JSON,
    ),
    max_size=5,
)


@given(scenario=st.sampled_from(["prepare_project_review", "review_readiness", "other"]), inputs=INPUTS)
@example(scenario="prepare_project_review", inputs={"project_key": "ATLAS", "review_date": "2026-12-11"})
@example(scenario="prepare_project_review", inputs={"project_key": "ATLAS", "review_date": "2026-12-11",
                                                   "schedule_meeting": {"start": "10:00", "end": "11:00"}})
@example(scenario="prepare_project_review", inputs={"project_key": "ATLAS", "review_date": "2026-12-11",
                                                   "schedule_meeting": {"start": 1}})
@example(scenario="prepare_project_review", inputs={"project_key": "..", "review_date": "2026-12-11"})
@example(scenario="prepare_project_review", inputs={"project_key": "ATLAS", "review_date": "２０２６-１２-１１"})  # was accepted
@example(scenario="prepare_project_review", inputs={"project_key": "ATLAS", "review_date": "2026-13-45"})  # was accepted
def test_workflow_inputs_are_refused_with_400_or_stay_inside_the_project(scenario, inputs) -> None:
    try:
        clean = validate_inputs(scenario, inputs)
    except InvalidRequestError:
        return
    key = clean["project_key"]
    assert key == key.upper() and set(key) <= set(string.ascii_uppercase + string.digits + "_-")
    # The paths built from accepted inputs pass the path check unchanged and stay inside the project.
    assert validate_path(notes_folder(key)) == f"/projects/{key}/notes"
    if "review_date" in clean:
        path = review_path(key, clean["review_date"])
        assert validate_path(path) == path and path.startswith(f"/projects/{key}/reviews/")
        assert clean["review_date"].isascii()
        date.fromisoformat(clean["review_date"])  # a real calendar date


# --- 4. validate_path ---------------------------------------------------------------------------------------------


@given(path=st.one_of(st.none(), PIECES, st.text()), allow_root=st.booleans())
@example(path="/a/../b", allow_root=False)
@example(path="a//b", allow_root=False)
@example(path="/", allow_root=True)
@example(path="/", allow_root=False)
def test_a_path_is_refused_with_400_or_canonical_and_safe(path, allow_root) -> None:
    try:
        result = validate_path(path, allow_root=allow_root)
    except InvalidRequestError:
        return
    assert result.startswith("/")
    assert not any(ord(c) < 32 or ord(c) == 127 for c in result)
    assert validate_path(result, allow_root=allow_root) == result  # canonical: checking again changes nothing
    if result == "/":
        assert allow_root
    else:
        assert all(part not in ("", ".", "..") for part in result[1:].split("/"))
