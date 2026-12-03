"""scripts/lab_gateway_checks.sh, run against the real gateway config and the real application, and against a wrong gateway.

The script is what the operator runs against the lab after each stage of the checklist, so it has to pass on a correct
gateway and fail on a wrong one. Here the "lab" is the committed Nginx files in front of the production-mode API and the
agent (tests/test_gateway_end_to_end.py), reached by the domain name through `curl --resolve` so nothing leaves this
machine, with the test certificate trusted explicitly. The wrong gateway is the same Nginx in front of a stub that
answers 200 to everything, which is what a gateway that let every request through would look like.

Skipped without `nginx`, `openssl`, `bash` and `curl`.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests import test_nginx_gateway as gw
from tests.nginx_both import DOMAIN, start_both, stop_both
from tests.test_gateway_end_to_end import stack  # noqa: F401  (a fixture: the real gateway, API and agent)

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "lab_gateway_checks.sh"
BASH, CURL = shutil.which("bash"), shutil.which("curl")

pytestmark = pytest.mark.skipif(
    gw.NGINX is None or gw.OPENSSL is None or BASH is None or CURL is None,
    reason="needs nginx, openssl, bash and curl",
)


def run_checks(both) -> subprocess.CompletedProcess:
    env = {
        **os.environ, "HTTPS_PORT": str(both.https_port), "HTTP_PORT": str(both.http_port), "RESOLVE_TO": "127.0.0.1",
        "CACERT": str(both.certs[DOMAIN]),
    }
    assert BASH is not None
    return subprocess.run([BASH, str(SCRIPT), DOMAIN], capture_output=True, text=True, env=env, timeout=240)


def test_every_check_passes_against_the_real_gateway_and_application(stack):  # noqa: F811
    done = run_checks(stack.both)

    assert done.returncode == 0, done.stdout + done.stderr
    assert "ALL LAB GATEWAY CHECKS PASSED" in done.stdout
    assert done.stdout.count("PASS ") >= 19 and "FAIL" not in done.stdout


def test_the_script_fails_loudly_against_a_gateway_in_front_of_something_that_answers_everything(tmp_path):
    server, process = start_both(tmp_path)
    try:
        done = run_checks(server)
    finally:
        stop_both(server, process)

    assert done.returncode == 1 and "LAB GATEWAY CHECKS FAILED" in done.stdout
    # The application's own refusals are what it looks for, so a stub's 200s are all misses.
    assert "FAIL  GET /v1/whoami is answered by the API" in done.stdout


def test_the_script_sends_no_credential_and_prints_none():
    text = SCRIPT.read_text()

    assert "d3Jvbmc6d3Jvbmc=" in text                      # "wrong:wrong", base64: a made-up Basic login
    assert "sfcli_AAAA" in text                           # a made-up token
    for secret_source in ("htpasswd", "read -s", "cat ~/", "$HOME/sandbox", "--user", " -u "):
        assert secret_source not in text
    assert "set -x" not in text
