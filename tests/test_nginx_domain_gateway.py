"""infra/nginx/document-storage-domain.conf next to document-storage.conf, tested with a real Nginx.

Production runs both files in one Nginx: the address server (document-storage.conf) and the domain server
(document-storage-domain.conf), on the same port 443, told apart by the name the client asks for (SNI), each with its own
certificate. The files are copied to a temporary folder with only the machine-specific values swapped, and a stub stands in
for the API, as in test_nginx_gateway.py. What this proves: both names remain supported and behave the same; each name gets
its own certificate; and Dayana's opt-in `slack-auth-map.conf` (a replacement for the one `map` in the main file) applies to
both names without any change to the domain file.

Skipped when `nginx` or `openssl` is not installed (set NGINX_BIN to use one that is not on the PATH).
"""

import http.client
import os
import re
import secrets
import socket
import ssl
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests import test_nginx_gateway as gw
from tests.gateway_routes import PROTECTED_ROUTES, PUBLIC_ROUTES

ROOT = Path(__file__).resolve().parent.parent
MAIN = ROOT / "infra" / "nginx" / "document-storage.conf"
DOMAIN_FILE = ROOT / "infra" / "nginx" / "document-storage-domain.conf"
SLACK_MAP = ROOT / "infra" / "nginx" / "slack-auth-map.conf"
DOMAIN = "syncflow.duckdns.org"
ADDRESS = "127.0.0.1"          # stands for the public address: the main file's server_name is swapped for it
NAMES = [ADDRESS, DOMAIN]

pytestmark = pytest.mark.skipif(gw.NGINX is None or gw.OPENSSL is None, reason="needs nginx and openssl installed (or NGINX_BIN set)")


@dataclass
class Both:
    https_port: int
    http_port: int
    upstream: gw.Upstream
    user: str
    password: str
    certs: dict[str, Path]

    def login(self) -> dict[str, str]:
        import base64
        return {"Authorization": "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()}

    def send(self, name: str, method: str, target: str, *, headers: dict[str, str] | None = None, plain: bool = False,
             trust: str | None = None) -> gw.Response:
        """One request to the server for `name`: SNI, certificate verification and Host all use that name."""
        if plain:
            conn: http.client.HTTPConnection = http.client.HTTPConnection(ADDRESS, self.http_port, timeout=10)
        else:
            context = ssl.create_default_context(cafile=str(self.certs[trust or name]))
            conn = http.client.HTTPSConnection(name, self.https_port, timeout=10)
            conn.sock = context.wrap_socket(socket.create_connection((ADDRESS, self.https_port), timeout=10), server_hostname=name)
        try:
            conn.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", name)
            for key, value in (headers or {}).items():
                conn.putheader(key, value)
            if method in ("POST", "PUT", "PATCH") and "Content-Length" not in (headers or {}):
                conn.putheader("Content-Length", "0")
            conn.endheaders()
            reply = conn.getresponse()
            return gw.Response(reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read())
        finally:
            conn.close()


def make_domain_certificate(directory: Path) -> tuple[Path, Path]:
    assert gw.OPENSSL is not None
    cert, key = directory / "domain-cert.pem", directory / "domain-key.pem"
    subprocess.run(
        [gw.OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-keyout", str(key), "-out", str(cert),
         "-subj", f"/CN={DOMAIN}", "-addext", f"subjectAltName=DNS:{DOMAIN}"],
        check=True, capture_output=True,
    )
    return cert, key


def start_both(work: Path, *, main_text: str) -> tuple[Both, subprocess.Popen]:
    assert gw.NGINX is not None
    upstream, agent = gw.Upstream(), gw.Upstream()
    upstream.start()
    agent.start()
    ip_cert, ip_key = gw.make_certificate(work)
    domain_cert, domain_key = make_domain_certificate(work)
    acme = work / "acme"
    (acme / ".well-known" / "acme-challenge").mkdir(parents=True)
    http_port, https_port = gw.free_port(), gw.free_port()
    user, password = f"gw-{secrets.token_hex(4)}", secrets.token_hex(12)
    htpasswd = work / "htpasswd"
    gw.write_password_file(htpasswd, user, password, "sha")

    common = [
        ("listen 443 ssl;", f"listen 127.0.0.1:{https_port} ssl;"),
        ("/etc/nginx/.htpasswd", htpasswd.as_posix()),
        ("http://127.0.0.1:8000", f"http://127.0.0.1:{upstream.port}"),
        ("http://127.0.0.1:8001", f"http://127.0.0.1:{agent.port}"),
        ("/var/log/nginx/access.log", (work / "access.log").as_posix()),
        ("/var/log/nginx/error.log", (work / "error.log").as_posix()),
    ]
    main = gw.render_config(main_text, [
        ("listen 80;", f"listen 127.0.0.1:{http_port};"),
        ("server_name 129.80.227.209;", f"server_name {ADDRESS};"),
        ("/etc/letsencrypt/live/docstore-ip/fullchain.pem", ip_cert.as_posix()),
        ("/etc/letsencrypt/live/docstore-ip/privkey.pem", ip_key.as_posix()),
        ("/var/www/acme", acme.as_posix()),
        *common,
    ])
    domain = gw.render_config(DOMAIN_FILE.read_text(), [
        ("/etc/letsencrypt/live/docstore-domain/fullchain.pem", domain_cert.as_posix()),
        ("/etc/letsencrypt/live/docstore-domain/privkey.pem", domain_key.as_posix()),
        *common,
    ])
    (work / "main.conf").write_text(main)
    (work / "domain.conf").write_text(domain)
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
    include {(work / 'main.conf').as_posix()};
    include {(work / 'domain.conf').as_posix()};
}}
"""
    )
    args = ["-p", str(work), "-c", str(work / "nginx.conf"), "-e", str(work / "error.log")]
    check = subprocess.run([gw.NGINX, "-t", *args], capture_output=True, text=True)
    assert check.returncode == 0, f"nginx -t failed on the two files together:\n{check.stderr}"
    process = subprocess.Popen([gw.NGINX, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            socket.create_connection((ADDRESS, https_port), timeout=0.2).close()
            socket.create_connection((ADDRESS, http_port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    else:
        process.kill()
        raise AssertionError("nginx did not start with the two files together")
    return Both(https_port, http_port, upstream, user, password, {ADDRESS: ip_cert, DOMAIN: domain_cert}), process


def stop_both(both: Both, process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
    both.upstream.stop()


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    server, process = start_both(tmp_path_factory.mktemp("both"), main_text=MAIN.read_text())
    yield server
    stop_both(server, process)


@pytest.fixture(scope="module")
def both_with_slack_map(tmp_path_factory):
    text, count = re.subn(r'map "\$request_method:\$request_uri" \$docstore_auth_realm \{.*?^\}', lambda _: SLACK_MAP.read_text(),
                          MAIN.read_text(), flags=re.DOTALL | re.MULTILINE)
    assert count == 1
    server, process = start_both(tmp_path_factory.mktemp("both-slack"), main_text=text)
    yield server
    stop_both(server, process)


@pytest.fixture(autouse=True)
def forget_requests(request):
    for name in ("both", "both_with_slack_map"):
        if name in request.fixturenames:
            request.getfixturevalue(name).upstream.requests.clear()


def test_the_two_files_start_together_and_the_domain_file_defines_no_map_of_its_own():
    assert len(re.findall(r"^map ", MAIN.read_text(), flags=re.MULTILINE)) == 1
    assert len(re.findall(r"^map ", DOMAIN_FILE.read_text(), flags=re.MULTILINE)) == 0
    assert "docstore_auth_realm" in DOMAIN_FILE.read_text()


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


SLACK_OPEN = [("GET", "/v1/auth/slack/start"), ("GET", "/v1/auth/slack/callback?code=x"), ("GET", "/v1/me"), ("POST", "/v1/workflows")]
SLACK_CLOSED = [("POST", "/v1/auth/slack/start"), ("GET", "/files"), ("GET", "//v1/me"), ("GET", "/v1/workflows/../me"), ("GET", "/health/provider")]


@pytest.mark.parametrize("name", NAMES)
def test_the_opt_in_slack_map_applies_to_both_names_without_changing_the_domain_file(both_with_slack_map, name):
    for method, path in SLACK_OPEN:
        assert both_with_slack_map.send(name, method, path).status == 200, (name, method, path)
    for method, path in SLACK_CLOSED:
        assert both_with_slack_map.send(name, method, path).status == 401, (name, method, path)
