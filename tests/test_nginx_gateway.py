"""infra/nginx/document-storage.conf, tested with a real Nginx.

The committed config is copied into a temporary folder with only the
machine-specific values swapped (ports, certificate, password file, upstream
address). Nginx then runs in front of a stub that records every request it
receives, so each test can say both what the caller got and what the API would
have seen. The certificate, key and credentials are made fresh for each run
and thrown away; nothing here uses the production files.

The tests are skipped when `nginx` or `openssl` is not installed. Set
NGINX_BIN to use an Nginx that is not on the PATH.
"""

import base64
import hashlib
import http.client
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.gateway_routes import GATEWAY_BLOCKED_ROUTES, PROTECTED_ROUTES, PUBLIC_ROUTES


CONFIG = Path(__file__).parent.parent / "infra" / "nginx" / "document-storage.conf"
REALM = 'Basic realm="Document Storage API"'

# What the gateway may let through without a login: GET on one of four URLs,
# exactly as written, with an optional query string.
PUBLIC_TARGET = re.compile(r"^/(?:health|docs|openapi\.json)?(?:\?.*)?$")


def find_nginx() -> str | None:
    for candidate in (os.environ.get("NGINX_BIN"), shutil.which("nginx"), "/usr/sbin/nginx"):
        if candidate and Path(candidate).exists():
            return candidate
    return None


NGINX = find_nginx()
OPENSSL = shutil.which("openssl")

pytestmark = pytest.mark.skipif(
    NGINX is None or OPENSSL is None,
    reason="needs nginx and openssl installed (or NGINX_BIN set)",
)


# --- a stub that stands in for the API and records what reaches it -----------


@dataclass
class Seen:
    method: str
    target: str  # the request target exactly as Nginx forwarded it
    headers: dict[str, str]
    # Every header as received, in order, so a header sent twice shows twice.
    raw: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Upstream:
    requests: list[Seen] = field(default_factory=list)
    port: int = 0

    def start(self) -> None:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def handle_any(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                owner.requests.append(
                    Seen(self.command, self.path, {k.lower(): v for k, v in self.headers.items()},
                         [(k.lower(), v) for k, v in self.headers.items()])
                )
                body = b'{"upstream":"reached"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("X-Request-ID", "stub-request-id")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = handle_any

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# --- Nginx started from the committed config ---------------------------------


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes


@dataclass
class Gateway:
    https_port: int
    http_port: int
    upstream: Upstream
    user: str
    password: str
    cert: Path
    acme_root: Path
    work: Path
    agent: Upstream = field(default_factory=Upstream)

    def login(self, user: str | None = None, password: str | None = None) -> dict[str, str]:
        raw = f"{user or self.user}:{password or self.password}".encode()
        return {"Authorization": "Basic " + base64.b64encode(raw).decode()}

    def send(
        self,
        method: str,
        target: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        plain_http: bool = False,
        tls: ssl.SSLContext | None = None,
    ) -> Response:
        if plain_http:
            conn: http.client.HTTPConnection = http.client.HTTPConnection(
                "127.0.0.1", self.http_port, timeout=10
            )
        else:
            context = tls or ssl.create_default_context(cafile=str(self.cert))
            conn = http.client.HTTPSConnection(
                "127.0.0.1", self.https_port, context=context, timeout=10
            )
        try:
            # putrequest sends the target untouched, so odd paths reach Nginx as written.
            conn.putrequest(method, target, skip_accept_encoding=True)
            for name, value in (headers or {}).items():
                conn.putheader(name, value)
            # Nginx answers 411 to a POST, PUT or PATCH with no Content-Length,
            # which would hide the 401 these tests are looking for.
            if body is None and method in ("POST", "PUT", "PATCH"):
                body = b""
            if body is not None:
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body)
            reply = conn.getresponse()
            return Response(reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read())
        finally:
            conn.close()


def make_certificate(directory: Path) -> tuple[Path, Path]:
    assert OPENSSL is not None  # the module is skipped without it
    cert, key = directory / "test-cert.pem", directory / "test-key.pem"
    subprocess.run(
        [
            OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-keyout", str(key), "-out", str(cert),
            "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
        ],
        check=True,
        capture_output=True,
    )
    return cert, key


def write_password_file(path: Path, user: str, password: str, kind: str) -> None:
    if kind == "sha":
        digest = base64.b64encode(hashlib.sha1(password.encode()).digest()).decode()
        path.write_text(f"{user}:{{SHA}}{digest}\n")
    else:
        # The same command DEPLOYMENT.md tells operators to run (bcrypt).
        subprocess.run(
            ["htpasswd", "-B", "-b", "-c", str(path), user, password],
            check=True,
            capture_output=True,
        )


def render_config(text: str, replacements: list[tuple[str, str]]) -> str:
    for old, new in replacements:
        assert old in text, f"{old!r} is no longer in {CONFIG.name}; update this test"
        text = text.replace(old, new)
    return text


def start_gateway(work: Path, *, password_kind: str = "sha", password_file: bool = True):
    assert NGINX is not None  # the module is skipped without it
    upstream = Upstream()
    upstream.start()
    agent = Upstream()
    agent.start()

    cert, key = make_certificate(work)
    acme_root = work / "acme"
    (acme_root / ".well-known" / "acme-challenge").mkdir(parents=True)
    http_port, https_port = free_port(), free_port()
    user, password = f"gw-{secrets.token_hex(4)}", secrets.token_hex(12)
    htpasswd = work / "htpasswd"
    if password_file:
        write_password_file(htpasswd, user, password, password_kind)

    site = render_config(
        CONFIG.read_text(),
        [
            ("listen 80;", f"listen 127.0.0.1:{http_port};"),
            ("listen 443 ssl;", f"listen 127.0.0.1:{https_port} ssl;"),
            ("server_name 129.80.227.209;", "server_name 127.0.0.1;"),
            ("/etc/letsencrypt/live/docstore-ip/fullchain.pem", cert.as_posix()),
            ("/etc/letsencrypt/live/docstore-ip/privkey.pem", key.as_posix()),
            ("/var/www/acme", acme_root.as_posix()),
            ("/etc/nginx/.htpasswd", htpasswd.as_posix()),
            ("http://127.0.0.1:8000", f"http://127.0.0.1:{upstream.port}"),
            ("http://127.0.0.1:8001", f"http://127.0.0.1:{agent.port}"),
            ("/var/log/nginx/access.log", (work / "access.log").as_posix()),
            ("/var/log/nginx/error.log", (work / "error.log").as_posix()),
        ],
    )
    (work / "site.conf").write_text(site)

    run_as = "user root;\n" if hasattr(os, "geteuid") and os.geteuid() == 0 else ""
    (work / "nginx.conf").write_text(
        f"""{run_as}daemon off;
pid {(work / 'nginx.pid').as_posix()};
error_log {(work / 'error.log').as_posix()} error;
events {{ worker_connections 128; }}
http {{
    access_log {(work / 'access.log').as_posix()};
    client_body_temp_path {(work / 'tmp-body').as_posix()};
    proxy_temp_path {(work / 'tmp-proxy').as_posix()};
    fastcgi_temp_path {(work / 'tmp-fcgi').as_posix()};
    uwsgi_temp_path {(work / 'tmp-uwsgi').as_posix()};
    scgi_temp_path {(work / 'tmp-scgi').as_posix()};
    include {(work / 'site.conf').as_posix()};
}}
"""
    )

    check = subprocess.run(
        [NGINX, "-t", "-p", str(work), "-c", str(work / "nginx.conf"), "-e", str(work / "error.log")],
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, f"nginx -t failed:\n{check.stderr}"

    process = subprocess.Popen(
        [NGINX, "-p", str(work), "-c", str(work / "nginx.conf"), "-e", str(work / "error.log")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", https_port), timeout=0.2).close()
            socket.create_connection(("127.0.0.1", http_port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    else:
        process.kill()
        log = (work / "error.log").read_text() if (work / "error.log").exists() else "(no log)"
        raise AssertionError(f"nginx did not start:\n{log}")

    gateway = Gateway(https_port, http_port, upstream, user, password, cert, acme_root, work, agent)
    return gateway, process


def stop_gateway(gateway: Gateway, process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
    gateway.upstream.stop()
    gateway.agent.stop()


@pytest.fixture(scope="module")
def gateway(tmp_path_factory):
    gw, process = start_gateway(tmp_path_factory.mktemp("gateway"))
    yield gw
    stop_gateway(gw, process)


@pytest.fixture(scope="module")
def gateway_without_password_file(tmp_path_factory):
    gw, process = start_gateway(tmp_path_factory.mktemp("gateway-nofile"), password_file=False)
    yield gw
    stop_gateway(gw, process)


@pytest.fixture(scope="module")
def gateway_with_htpasswd_tool(tmp_path_factory):
    if shutil.which("htpasswd") is None:
        pytest.skip("needs htpasswd (apache2-utils) to build the bcrypt password file")
    gw, process = start_gateway(tmp_path_factory.mktemp("gateway-bcrypt"), password_kind="bcrypt")
    yield gw
    stop_gateway(gw, process)


@pytest.fixture(autouse=True)
def forget_requests(request):
    # Each test starts by looking at what reached the stub, so clear it first.
    for name in ("gateway", "gateway_without_password_file", "gateway_with_htpasswd_tool"):
        if name in request.fixturenames:
            request.getfixturevalue(name).upstream.requests.clear()


# --- the config itself starts and answers -------------------------------------


def test_nginx_accepts_the_committed_config(gateway):
    # start_gateway() already ran `nginx -t` on it; this makes the point explicit.
    assert gateway.send("GET", "/health").status == 200


# --- public URLs --------------------------------------------------------------


@pytest.mark.parametrize(("method", "path"), sorted(PUBLIC_ROUTES))
def test_public_routes_need_no_login(gateway, method, path):
    reply = gateway.send(method, path)

    assert reply.status == 200
    assert [(s.method, s.target) for s in gateway.upstream.requests] == [(method, path)]


@pytest.mark.parametrize("path", ["/health?x=1", "/docs?x=1", "/?x=1", "/openapi.json?x=1"])
def test_public_routes_allow_a_query_string(gateway, path):
    assert gateway.send("GET", path).status == 200


# --- everything else needs a login --------------------------------------------


@pytest.mark.parametrize(("method", "path"), sorted(PROTECTED_ROUTES))
def test_protected_routes_refuse_a_request_without_a_login(gateway, method, path):
    reply = gateway.send(method, path)

    assert reply.status == 401
    assert reply.headers["www-authenticate"] == REALM
    assert gateway.upstream.requests == []


@pytest.mark.parametrize(("method", "path"), sorted(PROTECTED_ROUTES))
def test_protected_routes_work_with_a_valid_login(gateway, method, path):
    reply = gateway.send(method, path, headers=gateway.login())

    assert reply.status == 200
    assert [(s.method, s.target) for s in gateway.upstream.requests] == [(method, path)]


@pytest.mark.parametrize(("method", "path"), sorted(GATEWAY_BLOCKED_ROUTES))
def test_blocked_routes_are_never_forwarded_even_with_a_valid_login(gateway, method, path):
    for headers in ({}, gateway.login()):
        reply = gateway.send(method, path, headers=headers)
        assert reply.status == 404, headers
    assert gateway.upstream.requests == []


@pytest.mark.parametrize(
    "path", ["/files/new-route-added-later", "/files/v2/anything", "/workflows/other", "/admin", "/metrics", "/health/deep"]
)
def test_a_route_added_to_the_api_later_is_protected_by_default(gateway, path):
    assert gateway.send("GET", path).status == 401
    assert gateway.send("GET", path, headers=gateway.login()).status == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
@pytest.mark.parametrize("path", sorted({path for _, path in PUBLIC_ROUTES}))
def test_public_urls_are_public_for_get_only(gateway, method, path):
    refused = gateway.send(method, path)

    assert refused.status == 401
    assert gateway.upstream.requests == []

    allowed = gateway.send(method, path, headers=gateway.login())
    assert allowed.status == 200
    assert [s.method for s in gateway.upstream.requests] == [method]


def test_head_is_public_only_on_the_liveness_urls(gateway):
    # Monitors probe with HEAD. The provider check calls Dropbox, so it stays
    # behind the login, and so does the documentation.
    for path in ("/", "/health", "/health?ready=1"):
        reply = gateway.send("HEAD", path)
        assert reply.status == 200, path
        assert gateway.upstream.requests[-1].method == "HEAD"

    gateway.upstream.requests.clear()
    for path in ("/docs", "/openapi.json", "/health/provider", "//health", "/health/"):
        assert gateway.send("HEAD", path).status == 401, path
    assert gateway.upstream.requests == []


def test_the_public_list_does_not_make_the_whole_prefix_public(gateway):
    for path in ("/health/provider", "/health/storage", "/docs/oauth2-redirect", "/openapi.json.bak"):
        assert gateway.send("GET", path).status == 401


# --- wrong logins -------------------------------------------------------------


def basic(raw: bytes) -> str:
    return "Basic " + base64.b64encode(raw).decode()


@pytest.mark.parametrize(
    "case",
    ["wrong-password", "wrong-user", "empty-password", "no-colon", "not-base64", "bearer", "empty-basic", "other-scheme"],
)
def test_a_wrong_login_is_refused(gateway, case):
    headers = {
        "wrong-password": {"Authorization": basic(f"{gateway.user}:not-the-password".encode())},
        "wrong-user": {"Authorization": basic(f"nobody:{gateway.password}".encode())},
        "empty-password": {"Authorization": basic(f"{gateway.user}:".encode())},
        "no-colon": {"Authorization": basic(gateway.user.encode())},
        "not-base64": {"Authorization": "Basic !!!not-base64!!!"},
        "bearer": {"Authorization": f"Bearer {gateway.password}"},
        "empty-basic": {"Authorization": "Basic "},
        "other-scheme": {"Authorization": f"Digest username={gateway.user}"},
    }[case]

    reply = gateway.send("GET", "/files", headers=headers)

    assert reply.status == 401
    assert reply.headers["www-authenticate"] == REALM
    assert gateway.upstream.requests == []


def test_a_valid_login_works_for_a_real_password_file_made_with_htpasswd(gateway_with_htpasswd_tool):
    gw = gateway_with_htpasswd_tool

    assert gw.send("GET", "/files", headers=gw.login()).status == 200
    assert gw.send("GET", "/files", headers=gw.login(password="wrong")).status == 401


# --- the login stays at the gateway -------------------------------------------


@pytest.mark.parametrize("path", ["/files", "/health", "/workflows/meeting"])
def test_the_login_is_not_forwarded_to_the_api(gateway, path):
    method = "POST" if path == "/workflows/meeting" else "GET"

    gateway.send(method, path, headers=gateway.login())

    (seen,) = gateway.upstream.requests
    assert "authorization" not in seen.headers
    assert gateway.password not in str(seen)


def test_a_credential_sent_to_a_public_url_is_not_forwarded_either(gateway):
    gateway.send("GET", "/health", headers={"Authorization": "Bearer something-secret"})

    (seen,) = gateway.upstream.requests
    assert "authorization" not in seen.headers


def test_the_forwarding_headers_still_reach_the_api(gateway):
    gateway.send("GET", "/health")

    (seen,) = gateway.upstream.requests
    assert seen.headers["host"] == "127.0.0.1"
    assert seen.headers["x-real-ip"] == "127.0.0.1"
    assert seen.headers["x-forwarded-for"] == "127.0.0.1"
    assert seen.headers["x-forwarded-proto"] == "https"


# --- the public URLs cannot be used to reach anything else --------------------

# Ways of writing a public URL, or a protected one, that Nginx and the API might
# read differently.
VARIANTS = [
    "/health/", "//health", "///health", "/./health", "/health/.", "/health/../files",
    "/files/../health", "/health/../health/provider", "/%68ealth", "/%48ealth", "/health%2f",
    "/health%2F..%2Ffiles", "/health%2e%2e/files", "/health%00", "/health%20", "/health;/files",
    "/health%3Bx", "/HEALTH", "/Health", "/docs/", "/docs/.", "/docs%2F..%2Ffiles", "/Docs",
    "/openapi.json/", "/openapi%2Ejson", "/openapi.json%00", "/OPENAPI.JSON", "/./", "//", "/%2e/",
    "/..", "/../health", "/%2e%2e/files", "/.%2e/files", "/files", "/files/", "/files?x=/health",
    "/files/metadata", "/health/provider", "/health//provider", "/health?path=/files",
    "/?path=/files", "/docs?x", "/openapi.json?x", "/.well-known/acme-challenge/x",
    "/health%252e%252e/files", "/%2fhealth", "/%2f%2fhealth", "/health%2f%2e%2e%2ffiles",
]


@pytest.mark.parametrize("target", VARIANTS)
def test_no_spelling_of_a_url_gets_past_the_login_unless_it_is_exactly_public(gateway, target):
    reply = gateway.send("GET", target)
    forwarded = gateway.upstream.requests

    if not forwarded:
        # Refused by Nginx itself: the login, or a malformed request.
        assert reply.status in (400, 401)
        return

    # Forwarded without a login: it must be exactly a public GET, so what the
    # API receives is the URL that was allowed.
    (seen,) = forwarded
    assert seen.method == "GET"
    assert PUBLIC_TARGET.match(seen.target), f"{target!r} reached the API as {seen.target!r}"
    assert reply.status == 200


@pytest.mark.parametrize("target", VARIANTS)
def test_a_login_is_a_key_not_a_filter(gateway, target):
    # With a login every spelling is passed on (Nginx may clean it up first,
    # which is the API's business, not the login's) or is a malformed URL that
    # Nginx itself refuses.
    reply = gateway.send("GET", target, headers=gateway.login())

    if gateway.upstream.requests:
        assert len(gateway.upstream.requests) == 1
        assert reply.status == 200
    else:
        assert reply.status == 400


@pytest.mark.parametrize("target", ["/health", "/docs", "/openapi.json", "/", "/health?x=%2f"])
def test_a_public_url_reaches_the_api_exactly_as_written(gateway, target):
    # The one case the public list allows is a request already in plain form,
    # so the path the API gets is the path that was checked.
    gateway.send("GET", target)

    (seen,) = gateway.upstream.requests
    assert seen.target == target


# --- fail closed when the password file is missing ----------------------------


def test_protected_routes_fail_closed_without_a_password_file(gateway_without_password_file):
    gw = gateway_without_password_file

    # No login sent: the usual 401 challenge. A login sent: Nginx cannot check
    # it and answers 403 (Nginx 1.24 for a file that does not exist). Either
    # way nothing reaches the API.
    assert gw.send("GET", "/files").status == 401
    assert gw.send("GET", "/files", headers=gw.login()).status == 403
    assert gw.send("POST", "/workflows/meeting", headers=gw.login()).status == 403

    assert gw.upstream.requests == []


def test_public_routes_still_work_without_a_password_file(gateway_without_password_file):
    assert gateway_without_password_file.send("GET", "/health").status == 200


# --- granting and revoking access ---------------------------------------------
#
# DEPLOYMENT.md tells operators that adding or removing a login in the password
# file takes effect on the next request, with no Nginx reload.


@pytest.fixture
def gateway_for_password_changes(tmp_path):
    gw, process = start_gateway(tmp_path)
    yield gw
    stop_gateway(gw, process)


def test_a_login_added_to_the_password_file_works_without_a_reload(gateway_for_password_changes):
    gw = gateway_for_password_changes
    newcomer, secret = f"new-{secrets.token_hex(4)}", secrets.token_hex(12)
    assert gw.send("GET", "/files", headers=gw.login(newcomer, secret)).status == 401

    digest = base64.b64encode(hashlib.sha1(secret.encode()).digest()).decode()
    with open(gw.work / "htpasswd", "a") as handle:
        handle.write(f"{newcomer}:{{SHA}}{digest}\n")

    assert gw.send("GET", "/files", headers=gw.login(newcomer, secret)).status == 200
    assert gw.send("GET", "/files", headers=gw.login()).status == 200


def test_a_login_removed_with_htpasswd_stops_working_without_a_reload(gateway_for_password_changes):
    if shutil.which("htpasswd") is None:
        pytest.skip("needs htpasswd (apache2-utils)")
    gw = gateway_for_password_changes
    passwords = gw.work / "htpasswd"
    leaver, secret = f"old-{secrets.token_hex(4)}", secrets.token_hex(12)
    # The same commands DEPLOYMENT.md tells operators to run.
    subprocess.run(["htpasswd", "-B", "-b", str(passwords), leaver, secret], check=True, capture_output=True)
    assert gw.send("GET", "/files", headers=gw.login(leaver, secret)).status == 200

    subprocess.run(["htpasswd", "-D", str(passwords), leaver], check=True, capture_output=True)

    assert gw.send("GET", "/files", headers=gw.login(leaver, secret)).status == 401
    assert gw.send("GET", "/files", headers=gw.login()).status == 200


# --- HTTP, certificate renewal and TLS ----------------------------------------


def test_http_is_redirected_to_https_without_asking_for_a_login(gateway):
    reply = gateway.send("GET", "/files?path=/a.txt", plain_http=True)

    assert reply.status == 301
    assert reply.headers["location"] == "https://127.0.0.1/files?path=/a.txt"
    assert "www-authenticate" not in reply.headers
    assert gateway.upstream.requests == []


def test_http_posts_are_redirected_and_not_forwarded(gateway):
    reply = gateway.send("POST", "/files", plain_http=True, body=b"data")

    assert reply.status == 301
    assert gateway.upstream.requests == []


def test_the_certificate_challenge_is_served_over_http_without_a_login(gateway):
    token = gateway.acme_root / ".well-known" / "acme-challenge" / "token123"
    token.write_text("synthetic-challenge-response")

    reply = gateway.send("GET", "/.well-known/acme-challenge/token123", plain_http=True)

    assert reply.status == 200
    assert reply.body == b"synthetic-challenge-response"
    assert reply.headers["content-type"].startswith("text/plain")
    assert gateway.upstream.requests == []


def test_a_missing_challenge_file_is_404_and_not_forwarded(gateway):
    reply = gateway.send("GET", "/.well-known/acme-challenge/absent", plain_http=True)

    assert reply.status == 404
    assert gateway.upstream.requests == []


def test_the_challenge_path_cannot_read_files_outside_its_folder(gateway):
    (gateway.work / "outside.txt").write_text("not-for-the-internet")

    reply = gateway.send(
        "GET", "/.well-known/acme-challenge/../../../outside.txt", plain_http=True
    )

    assert b"not-for-the-internet" not in reply.body
    assert reply.status != 200


def test_the_challenge_exception_does_not_exist_on_https(gateway):
    reply = gateway.send("GET", "/.well-known/acme-challenge/token123")

    assert reply.status == 401
    assert gateway.upstream.requests == []


@pytest.mark.parametrize("version", [ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3])
def test_tls_1_2_and_1_3_are_accepted(gateway, version):
    context = ssl.create_default_context(cafile=str(gateway.cert))
    context.minimum_version = context.maximum_version = version

    assert gateway.send("GET", "/health", tls=context).status == 200


# --- the access log does not record the query string or the password -----------


def test_the_access_log_records_the_route_and_not_the_document(gateway):
    secret = "quarterly-secret.pdf"
    gateway.send(
        "GET",
        f"/files/download?path=/meetings/{secret}",
        headers=gateway.login(),
    )
    gateway.send("GET", f"/health?path=/{secret}")

    access = (gateway.work / "access.log").read_text(encoding="utf-8", errors="replace")

    assert secret not in access
    assert "path=" not in access
    assert gateway.password not in access
    assert '"GET /files/download" 200' in access
    assert '"GET /health" 200' in access
    assert "rid=stub-request-id" in access
    assert "rt=" in access
    # The login name is operational. The password, checked above, is not.
    assert gateway.user in access


def test_a_refused_request_is_logged_without_its_query_string(gateway):
    secret = "not-in-the-log.pdf"
    reply = gateway.send("GET", f"/files?path=/hr/{secret}")

    access = (gateway.work / "access.log").read_text(encoding="utf-8", errors="replace")

    assert reply.status == 401
    assert secret not in access
    assert '"GET /files" 401' in access
    # A failed login is an info line that quotes the raw request. The config
    # pins the level at error, so that line is not written.
    error_log = (gateway.work / "error.log").read_text(encoding="utf-8", errors="replace")
    assert secret not in error_log


# --- upload size ----------------------------------------------------------------


def test_bodies_up_to_the_gateway_limit_are_forwarded(gateway):
    reply = gateway.send("POST", "/files", headers=gateway.login(), body=b"x" * (1024 * 1024))

    assert reply.status == 200
    assert len(gateway.upstream.requests) == 1


def test_a_body_over_the_old_50_mib_limit_is_not_refused(gateway):
    # 50 MiB + 1 is under the 151 MiB ceiling, so Nginx must not answer 413
    # before the body arrives. It waits; the short timeout is that wait.
    headers = {**gateway.login(), "Content-Length": str(50 * 1024 * 1024 + 1)}
    conn = http.client.HTTPSConnection(
        "127.0.0.1",
        gateway.https_port,
        context=ssl.create_default_context(cafile=str(gateway.cert)),
        timeout=1,
    )
    try:
        conn.putrequest("POST", "/files", skip_accept_encoding=True)
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.endheaders()
        try:
            status = conn.getresponse().status
        except (TimeoutError, socket.timeout):
            status = None
    finally:
        conn.close()

    assert status != 413
    assert gateway.upstream.requests == []


def test_a_body_over_the_gateway_limit_is_refused_by_nginx(gateway):
    # 151 MiB is 150 MiB for the file plus 1 MiB for the multipart framing.
    # One byte more is refused here, and the body is never read or forwarded.
    headers = {**gateway.login(), "Content-Length": str(151 * 1024 * 1024 + 1)}
    conn = http.client.HTTPSConnection(
        "127.0.0.1",
        gateway.https_port,
        context=ssl.create_default_context(cafile=str(gateway.cert)),
        timeout=10,
    )
    try:
        conn.putrequest("POST", "/files", skip_accept_encoding=True)
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.endheaders()
        status = conn.getresponse().status
    finally:
        conn.close()

    assert status == 413
    assert gateway.upstream.requests == []


# --- the agent service ---------------------------------------------------------
# Which agent routes skip the login, and what is forwarded to them, is tested in
# tests/test_nginx_gateway_auth.py. These are the ones that keep it.


@pytest.mark.parametrize(
    "method, target",
    [
        ("GET", "/agent/health"),
        ("GET", "/agent/health/ready"),
        ("GET", "/agent/metrics"),
        ("GET", "/agent/docs"),
        ("GET", "/agent/openapi.json"),
        ("GET", "/agent/v1/agent/runs"),
        ("DELETE", "/agent/v1/agent/runs/run_1"),
    ],
)
def test_the_agents_own_routes_keep_the_gateway_login(gateway, method, target):
    before = len(gateway.agent.requests)
    assert gateway.send(method, target).status == 401
    assert len(gateway.agent.requests) == before


def test_a_login_reaches_the_agent_without_the_prefix_or_the_password(gateway):
    before = len(gateway.upstream.requests)
    answer = gateway.send("POST", "/agent/v1/agent/runs", headers=gateway.login(), body=b"{}")

    assert answer.status == 200
    seen = gateway.agent.requests[-1]
    assert (seen.method, seen.target) == ("POST", "/v1/agent/runs")
    assert "authorization" not in seen.headers
    assert seen.headers["x-forwarded-proto"] == "https"
    assert len(gateway.upstream.requests) == before  # the API never saw it


def test_a_bearer_token_is_not_a_gateway_login(gateway):
    before = len(gateway.agent.requests)
    answer = gateway.send("GET", "/agent/health", headers={"Authorization": "Bearer dev:alice"})

    assert answer.status in (401, 403)
    assert len(gateway.agent.requests) == before
