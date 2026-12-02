"""infra/nginx/document-storage-domain.conf next to document-storage.conf, tested with a real Nginx.

Production runs both files in one Nginx: the address server (document-storage.conf) and the domain server
(document-storage-domain.conf), on the same port 443, told apart by the name the client asks for (SNI), each with its own
certificate (tests/nginx_both.py starts exactly that). What this proves: both names remain supported and behave the same;
each name gets its own certificate; and the authentication map, defined once in the main file, applies to both names
without any change to the domain file. What the map lets through, and what is forwarded, is tested in
tests/test_nginx_gateway_auth.py.

Skipped when `nginx` or `openssl` is not installed (set NGINX_BIN to use one that is not on the PATH).
"""

import re
import ssl

import pytest

from tests import test_nginx_gateway as gw
from tests.gateway_routes import PROTECTED_ROUTES, PUBLIC_ROUTES
from tests.nginx_both import ADDRESS, DOMAIN, DOMAIN_FILE, MAIN, NAMES, start_both, stop_both

pytestmark = pytest.mark.skipif(gw.NGINX is None or gw.OPENSSL is None, reason="needs nginx and openssl installed (or NGINX_BIN set)")


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    server, process = start_both(tmp_path_factory.mktemp("both"))
    yield server
    stop_both(server, process)


@pytest.fixture(autouse=True)
def forget_requests(request):
    if "both" in request.fixturenames:
        request.getfixturevalue("both").forget()


def test_the_two_files_start_together_and_the_domain_file_defines_no_map_of_its_own():
    # The one authentication map and the two that depend on it live in the main file. A second map of the same
    # variable is a startup error, and a copy in the domain file would be a second set of rules to keep in step.
    assert len(re.findall(r"^map ", MAIN.read_text(), flags=re.MULTILINE)) == 3
    assert len(re.findall(r"^map ", DOMAIN_FILE.read_text(), flags=re.MULTILINE)) == 0
    assert "docstore_auth_realm" in DOMAIN_FILE.read_text()
    assert "docstore_forward_authorization" in DOMAIN_FILE.read_text()


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(("method", "path"), sorted(PUBLIC_ROUTES))
def test_the_public_routes_answer_without_a_login_on_both_names(both, name, method, path):
    assert both.send(name, method, path).status == 200
    assert both.upstream.requests and both.upstream.requests[-1].target == path


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(("method", "path"), sorted(PROTECTED_ROUTES))
def test_every_other_route_needs_the_login_on_both_names_and_never_reaches_the_api_without_it(both, name, method, path):
    reply = both.send(name, method, re.sub(r"\{[^}]*\}", "x", path))
    assert reply.status == 401 and reply.headers["www-authenticate"] == gw.REALM
    assert both.upstream.requests == []


@pytest.mark.parametrize("name", NAMES)
def test_a_correct_login_reaches_the_api_with_the_forwarding_headers_and_without_the_credential(both, name):
    reply = both.send(name, "GET", "/files", headers=both.login())
    assert reply.status == 200
    seen = both.upstream.requests[-1]
    assert seen.headers["x-forwarded-proto"] == "https" and seen.headers.get("authorization", "") == ""
    assert seen.headers["host"] == name
    assert both.send(name, "GET", "/files", headers={"Authorization": "Basic d3Jvbmc6d3Jvbmc="}).status == 401


@pytest.mark.parametrize("name", NAMES)
def test_a_body_announced_over_the_limit_is_refused_on_both_names(both, name):
    reply = both.send(name, "POST", "/files/upload", headers={**both.login(), "Content-Length": str(151 * 1024 * 1024 + 1)})
    assert reply.status == 413 and both.upstream.requests == []


@pytest.mark.parametrize("name", NAMES)
def test_plain_http_redirects_to_https_on_the_same_name_and_the_acme_path_is_not_redirected(both, name):
    redirect = both.send(name, "GET", "/health?x=1", plain=True)
    assert redirect.status == 301 and redirect.headers["location"] == f"https://{name}/health?x=1"
    assert both.send(name, "GET", "/.well-known/acme-challenge/none", plain=True).status == 404


def test_a_name_is_only_trusted_with_its_own_certificate(both):
    for name, other in ((DOMAIN, ADDRESS), (ADDRESS, DOMAIN)):
        assert both.send(name, "GET", "/health").status == 200
        with pytest.raises(ssl.SSLCertVerificationError):
            both.send(name, "GET", "/health", trust=other)


# What the application signs in itself (the gateway does not ask for its login) and what keeps the login.
APP_OPEN = [("GET", "/v1/auth/slack/start"), ("GET", "/v1/auth/slack/callback?code=x"), ("GET", "/v1/me"),
            ("POST", "/v1/workflows"), ("POST", "/agent/v1/agent/runs"), ("GET", "/agent/v1/agent/runs/run_1")]
APP_CLOSED = [("POST", "/v1/auth/slack/start"), ("GET", "/files"), ("GET", "//v1/me"), ("GET", "/v1/workflows/../me"),
              ("GET", "/health/provider"), ("GET", "/agent/health"), ("GET", "/agent/metrics")]


@pytest.mark.parametrize("name", NAMES)
def test_the_authentication_map_applies_to_both_names_without_changing_the_domain_file(both, name):
    for method, path in APP_OPEN:
        assert both.send(name, method, path).status == 200, (name, method, path)
    for method, path in APP_CLOSED:
        assert both.send(name, method, path).status == 401, (name, method, path)
