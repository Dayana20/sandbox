"""scripts/render_gateway_config.py: the committed Nginx files, rendered for another host and run by a real Nginx."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import render_gateway_config as render
from tests import test_nginx_gateway as gw
from tests.gateway_routes import PROTECTED_ROUTES, PUBLIC_ROUTES
from tests.nginx_both import DOMAIN_FILE, MAIN, start_both, stop_both

LAB_DOMAIN = "syncflow-m2-lab-61202.duckdns.org"
ADDRESS = "8.8.4.4"           # a public address that is not this project's

needs_nginx = pytest.mark.skipif(gw.NGINX is None or gw.OPENSSL is None, reason="needs nginx and openssl installed (or NGINX_BIN set)")


def both_files(**kwargs) -> tuple[str, str]:
    return render.render(domain=LAB_DOMAIN, domain_cert_name="lab-domain", address=ADDRESS, address_cert_name="lab-ip", **kwargs)


def changed_lines(before: str, after: str) -> list[tuple[str, str]]:
    old, new = before.splitlines(), after.splitlines()
    assert len(old) == len(new), "a rendering changes values, never the shape of the file"
    return [(a.strip(), b.strip()) for a, b in zip(old, new) if a != b]


def test_only_the_host_specific_values_change():
    main, domain = both_files()

    assert changed_lines(MAIN.read_text(), main) == [
        ("server_name 129.80.227.209;", f"server_name {ADDRESS};"),
        ("server_name 129.80.227.209;", f"server_name {ADDRESS};"),
        ("ssl_certificate /etc/letsencrypt/live/docstore-ip/fullchain.pem;", "ssl_certificate /etc/letsencrypt/live/lab-ip/fullchain.pem;"),
        ("ssl_certificate_key /etc/letsencrypt/live/docstore-ip/privkey.pem;", "ssl_certificate_key /etc/letsencrypt/live/lab-ip/privkey.pem;"),
    ]
    assert changed_lines(DOMAIN_FILE.read_text(), domain) == [
        ("server_name syncflow.duckdns.org;", f"server_name {LAB_DOMAIN};"),
        ("ssl_certificate /etc/letsencrypt/live/docstore-domain/fullchain.pem;", "ssl_certificate /etc/letsencrypt/live/lab-domain/fullchain.pem;"),
        ("ssl_certificate_key /etc/letsencrypt/live/docstore-domain/privkey.pem;", "ssl_certificate_key /etc/letsencrypt/live/lab-domain/privkey.pem;"),
    ]


def test_nothing_of_production_is_left_in_a_rendering():
    # Comments still describe the production setup; every directive names this host.
    for text in both_files():
        code = chr(10).join(line for line in text.splitlines() if not line.strip().startswith("#"))
        for value in ("129.80.227.209", "syncflow.duckdns.org", "docstore-ip", "docstore-domain"):
            assert value not in code, value


def test_the_domain_only_rendering_has_no_address_server_and_still_has_the_maps_and_port_80():
    main, domain = render.render(domain=LAB_DOMAIN, domain_cert_name="lab-domain", domain_only=True)

    assert "listen 443" not in main and "ssl_certificate" not in main
    assert main.count("listen 80;") == 1 and f"server_name {LAB_DOMAIN};" in main
    assert len(re.findall(r"^map ", main, flags=re.MULTILINE)) == 3 and "log_format docstore" in main
    assert "129.80.227.209" not in main and "listen 443 ssl;" in domain


@pytest.mark.parametrize("kwargs, message", [
    ({"domain": "Lab.Example.org", "domain_cert_name": "x"}, "lower-case"),
    ({"domain": "localhost", "domain_cert_name": "x"}, "host name"),
    ({"domain": "-a.example.org", "domain_cert_name": "x"}, "host name"),
    ({"domain": "lab.example.org;x", "domain_cert_name": "x"}, "host name"),
    ({"domain": "lab.example.org", "domain_cert_name": "../x", "domain_only": True}, "certificate name"),
    ({"domain": "lab.example.org", "domain_cert_name": "x"}, "give --address"),
    ({"domain": "lab.example.org", "domain_cert_name": "x", "address": "10.0.0.5", "address_cert_name": "y"}, "public"),
    ({"domain": "lab.example.org", "domain_cert_name": "x", "address": "not-an-address", "address_cert_name": "y"}, "IPv4"),
    ({"domain": "lab.example.org", "domain_cert_name": "x", "address": "8.8.4.4", "address_cert_name": "y z"}, "certificate name"),
    ({"domain": "lab.example.org", "domain_cert_name": "x", "address": "8.8.4.4", "domain_only": True}, "domain-only"),
])
def test_a_value_that_could_change_the_shape_of_the_file_is_refused(kwargs, message):
    with pytest.raises(render.RenderError, match=message):
        render.render(**kwargs)


def test_it_refuses_when_the_committed_file_no_longer_has_what_it_replaces(monkeypatch, tmp_path):
    (tmp_path / "document-storage.conf").write_text(MAIN.read_text().replace("129.80.227.209", "203.0.113.9"))
    (tmp_path / "document-storage-domain.conf").write_text(DOMAIN_FILE.read_text())
    monkeypatch.setattr(render, "NGINX", tmp_path)

    with pytest.raises(render.RenderError, match="expected 2"):
        both_files()


def test_the_command_line_writes_both_files_and_a_bad_value_writes_nothing(tmp_path):
    script = Path(render.__file__)
    ok = subprocess.run([sys.executable, str(script), "--domain", LAB_DOMAIN, "--domain-cert-name", "lab-domain", "--domain-only",
                         "--out", str(tmp_path / "ok")], capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    assert {p.name for p in (tmp_path / "ok").iterdir()} == {"document-storage.conf", "document-storage-domain.conf"}

    bad = subprocess.run([sys.executable, str(script), "--domain", "x", "--domain-cert-name", "y", "--domain-only",
                          "--out", str(tmp_path / "bad")], capture_output=True, text=True)
    assert bad.returncode == 2 and "refused" in bad.stderr and not (tmp_path / "bad").exists()


# --- the rendered files, in a real Nginx ----------------------------------------


@needs_nginx
def test_the_rendered_lab_gateway_serves_the_lab_domain_and_the_address_like_the_committed_one(tmp_path):
    main, domain_text = both_files()
    server, process = start_both(tmp_path, main_text=main, domain_text=domain_text, file_address=ADDRESS, ip_cert_name="lab-ip",
                                 domain=LAB_DOMAIN, domain_cert_name="lab-domain")
    try:
        for name in ("127.0.0.1", LAB_DOMAIN):
            for method, path in sorted(PUBLIC_ROUTES):
                assert server.send(name, method, path).status == 200
            for method, path in sorted(PROTECTED_ROUTES)[:6]:
                assert server.send(name, method, path).status == 401
            assert server.send(name, "GET", "/v1/whoami").status == 200        # the application signs in, not the gateway
            assert server.upstream.requests[-1].headers["host"] == name
    finally:
        stop_both(server, process)


@needs_nginx
def test_the_rendered_domain_only_gateway_serves_the_lab_domain(tmp_path):
    main, domain_text = render.render(domain=LAB_DOMAIN, domain_cert_name="lab-domain", domain_only=True)
    server, process = start_both(tmp_path, main_text=main, domain_text=domain_text, file_address=LAB_DOMAIN,
                                 domain=LAB_DOMAIN, domain_cert_name="lab-domain", address_server=False)
    try:
        assert server.send(LAB_DOMAIN, "GET", "/health").status == 200
        assert server.send(LAB_DOMAIN, "GET", "/files").status == 401
        assert server.send(LAB_DOMAIN, "GET", "/files", headers=server.login()).status == 200
        assert server.send(LAB_DOMAIN, "GET", "/health", plain=True).status == 301
        assert server.send(LAB_DOMAIN, "GET", "/agent/health").status == 401
        assert server.send(LAB_DOMAIN, "POST", "/agent/v1/agent/runs").status == 200
    finally:
        stop_both(server, process)
