"""One real Nginx running both server files, for the tests that check the two names behave alike.

Production runs `infra/nginx/document-storage.conf` (the address server) and
`infra/nginx/document-storage-domain.conf` (the domain server) in one Nginx, on
the same port 443, told apart by the name the client asks for (SNI), each with
its own certificate. `start_both()` copies the committed files into a temporary
folder with only the machine-specific values swapped (ports, certificates,
password file, the two upstream addresses, log paths) and starts Nginx in front
of two stubs that record every request: one for the API (port 8000 in
production), one for the agent (port 8001). The certificates, key and login are
made fresh for each run and thrown away.

Not a test module: it is imported by the gateway tests. They skip themselves
when `nginx` or `openssl` is not installed (set NGINX_BIN for one that is not on
the PATH).
"""

import base64
import http.client
import os
import secrets
import socket
import ssl
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from tests import test_nginx_gateway as gw

ROOT = Path(__file__).resolve().parent.parent
MAIN = ROOT / "infra" / "nginx" / "document-storage.conf"
DOMAIN_FILE = ROOT / "infra" / "nginx" / "document-storage-domain.conf"
DOMAIN = "syncflow.duckdns.org"
ADDRESS = "127.0.0.1"          # stands for the public address: the main file's server_name is swapped for it
NAMES = [ADDRESS, DOMAIN]

Headers = Mapping[str, str] | list[tuple[str, str]]


@dataclass
class Both:
    https_port: int
    http_port: int
    upstream: gw.Upstream      # the API
    agent: gw.Upstream         # the agent
    user: str
    password: str
    certs: dict[str, Path]
    bot: gw.Upstream | None = None       # the Slack bot's port (8002 in production), when optional files are installed

    def login(self) -> dict[str, str]:
        return {"Authorization": "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()}

    def forget(self) -> None:
        self.upstream.requests.clear()
        self.agent.requests.clear()
        if self.bot is not None:
            self.bot.requests.clear()

    def send(self, name: str, method: str, target: str, *, headers: Headers | None = None, body: bytes | None = None,
             plain: bool = False, trust: str | None = None) -> gw.Response:
        """One request to the server for `name`: SNI, certificate verification and Host all use that name.

        `headers` may be a list of pairs, to send the same header twice.
        """
        if plain:
            conn: http.client.HTTPConnection = http.client.HTTPConnection(ADDRESS, self.http_port, timeout=10)
        else:
            context = ssl.create_default_context(cafile=str(self.certs[trust or name]))
            conn = http.client.HTTPSConnection(name, self.https_port, timeout=10)
            conn.sock = context.wrap_socket(socket.create_connection((ADDRESS, self.https_port), timeout=10), server_hostname=name)
        pairs = list(headers.items()) if isinstance(headers, Mapping) else list(headers or [])
        try:
            conn.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", name)
            for key, value in pairs:
                conn.putheader(key, value)
            has_length = any(key.lower() == "content-length" for key, _ in pairs)
            if method in ("POST", "PUT", "PATCH") and not has_length:
                body = body if body is not None else b""
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body)
            reply = conn.getresponse()
            return gw.Response(reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read())
        finally:
            conn.close()


def common_for(address_server: bool, common: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The swaps both files need. The domain-only main file has only the port 80 server, so only its two log paths are in it."""
    if address_server:
        return common
    return [swap for swap in common if swap[0].startswith("/var/log/nginx/")]


def make_domain_certificate(directory: Path, domain: str = DOMAIN) -> tuple[Path, Path]:
    assert gw.OPENSSL is not None
    cert, key = directory / "domain-cert.pem", directory / "domain-key.pem"
    subprocess.run(
        [gw.OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-keyout", str(key), "-out", str(cert),
         "-subj", f"/CN={domain}", "-addext", f"subjectAltName=DNS:{domain}"],
        check=True, capture_output=True,
    )
    return cert, key


def start_both(work: Path, *, main_text: str | None = None, domain_text: str | None = None,
               api_port: int | None = None, agent_port: int | None = None, file_address: str = "129.80.227.209",
               ip_cert_name: str = "docstore-ip", domain: str = DOMAIN, domain_cert_name: str = "docstore-domain",
               address_server: bool = True, optional: Mapping[str, str] | None = None) -> tuple[Both, subprocess.Popen]:
    """Start Nginx with both files.

    `api_port` and `agent_port` point the two upstreams at a real server instead of a stub (the end-to-end tests).
    The rest says what the files being started name, for files rendered for another host
    (scripts/render_gateway_config.py): its address and certificate names, its domain, and `address_server=False` for the
    domain-only rendering, which has no server for the address.

    `optional` is {file name: text} for the directory both servers include (infra/nginx/optional/*); the bot's port 8002 in them
    becomes the bot stub's.
    """
    assert gw.NGINX is not None
    upstream, agent, bot = gw.Upstream(), gw.Upstream(), gw.Upstream()
    upstream.start()
    agent.start()
    bot.start()
    optional_dir = work / "optional"
    optional_dir.mkdir()
    for file_name, text in (optional or {}).items():
        (optional_dir / file_name).write_text(text.replace("http://127.0.0.1:8002", f"http://127.0.0.1:{bot.port}"))
    ip_cert, ip_key = gw.make_certificate(work)
    domain_cert, domain_key = make_domain_certificate(work, domain)
    acme = work / "acme"
    (acme / ".well-known" / "acme-challenge").mkdir(parents=True)
    http_port, https_port = gw.free_port(), gw.free_port()
    user, password = f"gw-{secrets.token_hex(4)}", secrets.token_hex(12)
    htpasswd = work / "htpasswd"
    gw.write_password_file(htpasswd, user, password, "sha")

    common = [
        ("listen 443 ssl;", f"listen 127.0.0.1:{https_port} ssl;"),
        ("/etc/nginx/.htpasswd", htpasswd.as_posix()),
        ("http://127.0.0.1:8000", f"http://127.0.0.1:{api_port or upstream.port}"),
        ("http://127.0.0.1:8001", f"http://127.0.0.1:{agent_port or agent.port}"),
        ("include /etc/nginx/docstore-optional/*.conf;", f"include {optional_dir.as_posix()}/*.conf;"),
        ("/var/log/nginx/access.log", (work / "access.log").as_posix()),
        ("/var/log/nginx/error.log", (work / "error.log").as_posix()),
    ]
    main_swaps = [
        ("listen 80;", f"listen 127.0.0.1:{http_port};"),
        ("server_name " + file_address + ";", f"server_name {ADDRESS};"),
        ("/var/www/acme", acme.as_posix()),
    ]
    if address_server:
        main_swaps += [
            (f"/etc/letsencrypt/live/{ip_cert_name}/fullchain.pem", ip_cert.as_posix()),
            (f"/etc/letsencrypt/live/{ip_cert_name}/privkey.pem", ip_key.as_posix()),
        ]
    main = gw.render_config(main_text if main_text is not None else MAIN.read_text(), [*main_swaps, *common_for(address_server, common)])
    domain_conf = gw.render_config(domain_text if domain_text is not None else DOMAIN_FILE.read_text(), [
        (f"/etc/letsencrypt/live/{domain_cert_name}/fullchain.pem", domain_cert.as_posix()),
        (f"/etc/letsencrypt/live/{domain_cert_name}/privkey.pem", domain_key.as_posix()),
        *common,
    ])
    (work / "main.conf").write_text(main)
    (work / "domain.conf").write_text(domain_conf)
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
    server = Both(https_port, http_port, upstream, agent, user, password, {ADDRESS: ip_cert, domain: domain_cert}, bot)
    return server, process


def stop_both(both: Both, process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
    both.upstream.stop()
    both.agent.stop()
    if both.bot is not None:
        both.bot.stop()
