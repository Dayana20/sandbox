# Fuzzing the code that reads untrusted input (Dec 8, 2026)

**Author:** Shini. **Harness:** [`tests/fuzz/test_fuzz_untrusted_inputs.py`](../../../tests/fuzz/test_fuzz_untrusted_inputs.py).
**Fixes:** `clients/slack/docbot/app.py`, `app/auth/slack_bot.py`, `app/workflows/review.py` (#152).

Running a fuzzer is not proof that the service is secure. This report says what was fuzzed, how hard, what it found,
and what it did not cover.

## Tool, and why not Atheris

The handout suggests a coverage-guided fuzzer such as Atheris. Atheris needs Linux with libFuzzer, and the Linux
container we tried to build it in could not be created on the machine used. We used **Hypothesis** instead. It
generates inputs from strategies, seeded with representative ones, and **shrinks every failure to a minimal input**.
It is **not coverage-guided**: it does not steer toward new branches the way libFuzzer does. The line and branch
coverage below are measured separately with `coverage.py` to show what the inputs reached.

## Harness

Each target runs in-process with no network, database or provider. Every call has one of three outcomes:

- **expected refusal**: our own validation error (`InvalidRequestError`, a 400, or `SlackRequestError` with 401 or
  400). This is fine;
- **any other exception**: a bug, because the API turns it into a 500;
- **acceptance**: a security property must hold for the accepted value.

| # | Target | Who can reach it | Property checked on acceptance |
| --- | --- | --- | --- |
| 1a | The bot's `SignedRequest.valid` (`clients/slack/docbot/app.py`) | **Anyone**: the bot's `POST /slack/commands` and `/slack/interactions` are open at the gateway, and this check runs first | Accepted only with Slack's own signature over exactly this body |
| 1b | The API's `verify_slack_request`: the same check again | Only a caller holding the bot's secret (`X-Bot-Secret` is checked first), i.e. the bot | Accepted only when the signature is Slack's own over exactly this body and the timestamp is within 5 minutes. Two more properties: a correct fresh signature is always accepted; one flipped bit in the body is always refused |
| 2 | `slack_ids`: team and user ids from a signed body (JSON event, form, or button payload) | Only bodies that passed 1b | Returns two strings, or a 400 |
| 3 | `validate_inputs` for workflows, and the Dropbox paths built from them | Any signed-in user, through `POST /v1/workflows` and the agent | The project key is upper-case `A–Z 0–9 _ -`. The notes and review paths pass `validate_path` unchanged and stay under `/projects/<KEY>/`. The date is ASCII and a real calendar date |
| 4 | `validate_path` | Every file route | The result starts with `/`, has no control character and no empty, `.` or `..` segment, and checking it again changes nothing. `/` only when the root is allowed |

**Seeds:** representative inputs as `@example`s: real Slack bodies, `ATLAS` and `2026-12-11`, traversal attempts
(`..`, `a//b`, `%2e`), and digits from other scripts (`²`, `٣`, `２`).

## Findings

| # | Input (minimal) | Before | Found by | Fix | Severity |
| --- | --- | --- | --- | --- | --- |
| F1 | Slack request, fresh timestamp, signature header `"\x80"` (any non-ASCII) | `TypeError` in `hmac.compare_digest` → **500 before the signature check**, in both copies: the bot's public endpoints (reproduced over HTTP) and the API's | **The fuzzer**, shrunk from random text | Refuse a non-ASCII signature as unsigned (401), in both copies | Low: **anyone** could trigger a 500 on the bot; nothing was accepted or exposed |
| F2 | Slack request, timestamp `"²"` (one byte `0xB2`, which the server decodes as Latin-1) | `isdigit()` is true but `int()` fails: `ValueError` → **500 before the signature check**, in both copies (reproduced over HTTP on the bot) | Suspected while reading the code; confirmed by the harness and over HTTP | Timestamp must be ASCII digits (401 otherwise), in both copies | Low: same as F1 |
| F3 | Signed JSON body that is not an object: `null`, `1`, `[]` | `AttributeError` (`.get` on a non-dict) → 500 | **The fuzzer**, shrunk to `null` | Treated as "no team or user": 400 | Very low: needs a body Slack itself signed |
| F4 | Workflow `review_date` `2026-13-45`, or `２０２６-１２-１１` (full-width digits; `\d` matches any script's digits) | **Accepted**: a review would be saved as `2026-13-45.md`. No crash, no path escape | Seeded example from reading the regex. Random generation did not reach it in the CI budget | Pattern is ASCII-only, and the date must be a real calendar date (400) | Low: a validation gap, not a security issue |

No input broke a security property. Every accepted Slack request carried a valid fresh signature, in both copies of the check. No accepted
workflow input produced a path outside `/projects/<KEY>/`. `validate_path` never accepted `..`, an empty segment or a
control character.

Each finding is kept as an `@example` in the harness, so it runs as a regression test on every CI run. F1 and F2
also have an HTTP-level test on the bot's two public endpoints (`clients/slack/tests/test_bot.py`): it answered 500
before the fix and answers 401 after.

## Run budget and coverage

| Run | Budget | Result |
| --- | --- | --- |
| Long run (`HYPOTHESIS_PROFILE=fuzz`), Dec 8, on the fixed code | **200,000 inputs per target**, 6 properties (the bot's target 1a was added after): **1.2 million inputs in 16 min 15 s**, under `coverage.py` | **6 passed, 0 failures**. Typical time per input: under 1 ms (workflow inputs: up to 3 ms) |
| CI run (default profile), every pull request | 300 generated inputs per target, plus every seed and finding as an `@example` | 7 passed, about 2 s |

**Coverage of the targets** (`coverage run --branch`, CI profile):

| Target function | Lines and branches reached |
| --- | --- |
| `validate_path` | **100 %** (17 lines, 14 branches) |
| `verify_slack_request`, `slack_signature`, `slack_ids` (API) | **100 %** |
| `SignedRequest.valid` (bot) | added after the long run; covered by the CI profile, not in the 1.2 million count |
| `validate_inputs`, `real_date`, `notes_folder`, `review_path` | **100 %** |

The file totals are lower (`slack_bot.py` 58 %, `review.py` 53 %) because those files also hold code that is not a
fuzz target: Slack token storage and the route handler, and the note, issue and meeting readers that call
providers.

Two branches were reached only after seeding: an accepted `schedule_meeting`, and `/` refused when the root is not
allowed. Random generation alone rarely builds a fully valid request plus a meeting. A coverage-guided fuzzer would
steer toward them; here they are fixed seeds.

## Gaps

- **Not coverage-guided.** A libFuzzer-style run (Atheris on Linux) could reach branches these strategies miss. F4 is
  a sign of that: random generation did not find it.
- **Not fuzzed:**
  - The CLI's own parsers.
  - The agent's handling of tool results and model output.
  - The Team 4 and Team 5 contract clients' response parsing.
  - File uploads.
  - FastAPI's request parsing, which is a library's code, not ours.
- **Pure functions only.** No HTTP, database or provider is involved, so bugs in how routes combine these checks
  are not covered here; the route tests cover those.
- **One machine, one run.** The long budget ran once; CI runs the short budget on every pull request.

## Reproduce

```bash
pip install -r requirements.txt
pytest tests/fuzz -q                                   # CI budget, with every finding as a regression example
HYPOTHESIS_PROFILE=fuzz pytest tests/fuzz -q \
  --hypothesis-show-statistics                         # long run
coverage run --branch --include='app/validation.py,app/auth/slack_bot.py,app/workflows/review.py' \
  -m pytest tests/fuzz -q && coverage report -m       # what the inputs reached
```
