"""Optional HTTP Basic credentials for the Nginx gateway.

The API itself has no login. A local server, and the in-process scripts
(`demo_idempotency`, `demo_metadata_cache`, `verify_dropbox`, the smoke
scripts), work with nothing set here.

A program that calls the deployed HTTPS API sets both variables in its
environment, from a secret store or a prompt, and passes the result to its
HTTP client:

    import os
    import requests
    from scripts.gateway_auth import optional_basic_auth

    requests.post(
        os.environ.get("DOCSTORE_BASE_URL", "http://127.0.0.1:8000") + "/workflows/meeting",
        json={"title": "HW3 deployed test", "start": "...", "end": "..."},
        auth=optional_basic_auth(),
        timeout=30,
    )

`auth=None` (the local case) sends no Authorization header. The password is
never read from a URL, a command-line argument or this file, and neither
function logs it.
"""

import os


USER_VAR = "DOCSTORE_BASIC_USER"
PASSWORD_VAR = "DOCSTORE_BASIC_PASSWORD"


def optional_basic_auth() -> tuple[str, str] | None:
    """`(user, password)` for an HTTP client, or None when no gateway is in front."""
    user = os.environ.get(USER_VAR, "")
    password = os.environ.get(PASSWORD_VAR, "")
    if user == "" and password == "":
        return None
    if user == "" or password == "":
        # The message names the variables, never their values.
        raise SystemExit(
            f"Set both {USER_VAR} and {PASSWORD_VAR}, or neither. "
            "Neither means a local server, which has no gateway login."
        )
    return user, password
