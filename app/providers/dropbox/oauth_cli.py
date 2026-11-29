"""Connect the local server: python -m app.providers.dropbox.oauth_cli."""

import sys

import requests

SERVER = "http://127.0.0.1:8000"


def main() -> int:
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.post(
            f"{SERVER}/local/dropbox/start", timeout=10, allow_redirects=False
        )
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Invalid response")
        start = response.json()
        transaction, url = start["transaction"], start["url"]
        if not isinstance(transaction, str) or not isinstance(url, str):
            raise ValueError("Invalid response")
    except (requests.RequestException, ValueError, KeyError):
        print(
            "Could not start local OAuth. Check the server, LOCAL_DROPBOX_OAUTH, "
            "and DROPBOX_APP_KEY.",
            file=sys.stderr,
        )
        return 1

    print("Open this URL in your browser and authorize the app:")
    print(url)
    try:
        code = input("Paste the authorization code: ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\nAuthorization cancelled.", file=sys.stderr)
        return 1
    if not code:
        print("Authorization code is required.", file=sys.stderr)
        return 1

    try:
        response = session.post(
            f"{SERVER}/local/dropbox/finish",
            json={"transaction": transaction, "code": code},
            timeout=60,
            allow_redirects=False,
        )
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Invalid response")
        result = response.json()
        if result.get("status") != "connected" or not isinstance(result.get("name"), str):
            raise ValueError("Invalid response")
    except (requests.RequestException, ValueError, AttributeError):
        print(
            "Dropbox connection failed. Check the authorization code and "
            "ensure all requested Dropbox app permissions are enabled.",
            file=sys.stderr,
        )
        return 1
    print(f"Connected as: {result['name']}")
    print("The server will use this connection until it restarts.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
