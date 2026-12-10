"""Checks on the deployment files in the repo: Compose, Nginx, Certbot and the ignore files.

These read the files as text, so they need no Docker, Nginx or network.
`tests/test_nginx_gateway.py` runs the Nginx config for real.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).parent.parent
COMPOSE = (ROOT / "compose.yaml").read_text()
NGINX_CONF = (ROOT / "infra" / "nginx" / "document-storage.conf").read_text()
DOMAIN_CONF = (ROOT / "infra" / "nginx" / "document-storage-domain.conf").read_text()
CRON = ROOT / "infra" / "certbot" / "docstore-certbot"
HOOK = ROOT / "infra" / "certbot" / "reload-nginx.sh"


def without_comments(text: str) -> str:
    return "\n".join(line.split("#", 1)[0].rstrip() for line in text.splitlines())


def git(*args: str) -> str | None:
    if shutil.which("git") is None:
        return None
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else None


# --- compose.yaml -------------------------------------------------------------


def test_the_api_port_is_published_on_loopback_only():
    block = re.search(r"^\s*ports:\n((?:\s+- .*\n?)+)", COMPOSE, re.MULTILINE)

    assert block, "compose.yaml has no ports section"
    published = re.findall(r'-\s*"?([^"\n]+?)"?\s*$', block.group(1), re.MULTILINE)
    assert published == ["127.0.0.1:8000:8000"]


def test_no_port_is_published_on_every_interface():
    code = without_comments(COMPOSE)

    assert "0.0.0.0" not in code
    assert not re.search(r'["\s]8000:8000', code.replace("127.0.0.1:8000:8000", ""))
    assert code.count("ports:") == 1


def test_the_compose_comment_explains_the_proxy_instead_of_asking_for_port_8000():
    comments = " ".join(line for line in COMPOSE.splitlines() if line.strip().startswith("#"))

    assert "Nginx" in comments
    assert "loopback" in comments
    assert "ingress rule must allow" not in comments


@pytest.mark.parametrize(
    "line",
    [
        "  api:",
        "    build: .",
        "    container_name: document-storage-api",
        "    restart: unless-stopped",
        "      - .env",
        "      - ./secrets:/app/secrets:ro",
        "    mem_limit: 650m",
        "    pids_limit: 128",
    ],
)
def test_the_rest_of_the_compose_service_is_unchanged(line):
    assert line in COMPOSE.splitlines()


def test_the_secret_directory_is_mounted_read_only():
    mounts = re.findall(r"^\s*-\s*(\./secrets:\S+)\s*$", COMPOSE, re.MULTILINE)

    assert mounts == ["./secrets:/app/secrets:ro"]


def test_the_container_still_runs_as_the_non_root_user_10001():
    dockerfile = (ROOT / "Dockerfile").read_text()

    assert "useradd --system --uid 10001 appuser" in dockerfile
    assert re.search(r"^USER appuser$", dockerfile, re.MULTILINE)


@pytest.mark.parametrize("name", [".dockerignore", ".gitignore"])
def test_env_file_and_secrets_directory_are_ignored(name):
    lines = [line.strip() for line in (ROOT / name).read_text().splitlines()]

    assert ".env" in lines
    assert "secrets" in lines or "secrets/" in lines


# --- Nginx config (the behaviour is tested in test_nginx_gateway.py) ----------


@pytest.mark.parametrize(
    "directive",
    [
        "proxy_pass http://127.0.0.1:8000;",
        "proxy_set_header Authorization $docstore_forward_authorization;",
        "auth_basic_user_file /etc/nginx/.htpasswd;",
        "ssl_protocols TLSv1.2 TLSv1.3;",
        "ssl_certificate /etc/letsencrypt/live/docstore-ip/fullchain.pem;",
        "ssl_certificate_key /etc/letsencrypt/live/docstore-ip/privkey.pem;",
        "client_max_body_size 151m;",
        "client_body_buffer_size 16k;",
        "proxy_request_buffering on;",
        "log_format docstore",
        "access_log /var/log/nginx/access.log docstore;",
        "error_log /var/log/nginx/error.log error;",
        "proxy_connect_timeout 10s;",
        "proxy_read_timeout 120s;",
        "return 301 https://$host$request_uri;",
        "location ^~ /.well-known/acme-challenge/ {",
        "root /var/www/acme;",
        "proxy_set_header Host $host;",
        "proxy_set_header X-Real-IP $remote_addr;",
        "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
        "proxy_set_header X-Forwarded-Proto $scheme;",
    ],
)
def test_the_verified_production_directives_are_kept(directive):
    assert directive in NGINX_CONF


def test_both_server_blocks_name_the_verified_address():
    assert without_comments(NGINX_CONF).count("server_name 129.80.227.209;") == 2


def test_nginx_never_listens_on_the_private_api_port():
    assert not re.search(r"listen\s+[^;]*8000", NGINX_CONF)


def https_server(text: str) -> str:
    return text[text.index("server {\n    listen 443 ssl;") :]


def test_the_domain_gateway_is_the_ip_gateway_under_the_domain_name():
    # The same login, upload limit, request id and private upstream, by
    # construction: only the name and the certificate may differ.
    expected = https_server(NGINX_CONF).replace(
        "server_name 129.80.227.209;", "server_name syncflow.duckdns.org;"
    ).replace("/live/docstore-ip/", "/live/docstore-domain/")

    assert https_server(DOMAIN_CONF) == expected
    assert not re.search(r"listen\s+[^;]*8000", DOMAIN_CONF)


def test_the_domain_file_adds_one_server_and_defines_nothing_twice():
    # A second `map` or `log_format` of the same name makes `nginx -t` fail.
    code = without_comments(DOMAIN_CONF)

    assert code.count("server {") == 1
    assert "map " not in code and "log_format" not in code
    assert "listen 80" not in code


def test_the_main_file_stays_the_only_port_80_server():
    # The domain's ACME challenge and redirect rely on it answering every Host.
    code = without_comments(NGINX_CONF)

    assert code.count("listen 80;") == 1
    assert "default_server" not in code


def realm_map(text: str) -> str:
    return text[text.index("$docstore_auth_realm {") : text.index("$docstore_bearer_route {")]


def test_the_default_is_a_login_and_only_listed_requests_skip_it():
    block = realm_map(NGINX_CONF)
    default = re.search(r'default\s+"([^"]+)";', block)
    public = block[: block.index("# Slack sign-in")]
    open_gets = re.findall(r'"~\^GET:(/[^(]*)\(\?:\\\?\.\*\)\?\$"\s+off;', public)
    open_heads = re.findall(r'"~\^HEAD:(/[^(]*)\(\?:\\\?\.\*\)\?\$"\s+off;', public)

    assert default and default.group(1) == "Document Storage API"
    assert open_gets == ["/", "/health", "/docs", "/openapi\\.json"]
    # HEAD only for the two liveness URLs. /health/provider is not one of them.
    assert open_heads == ["/", "/health"]
    assert len(re.findall(r"\boff;", without_comments(public))) == 6
    # Every other exemption is a route the application signs in itself. A new one needs a line here, in
    # tests/gateway_routes.py (so the route walk classifies it) and a reason in the PR.
    assert len(re.findall(r"\boff;", without_comments(block))) == 26


def test_every_exemption_is_anchored_to_the_raw_method_and_path():
    block = realm_map(NGINX_CONF)
    rules = re.findall(r'^\s*"(~[^"]+)"\s+off;', block, flags=re.MULTILINE)

    assert len(rules) == 26
    for rule in rules:
        # Method and path from the start to the end of the request target, and the query string only as `?...`.
        assert re.match(r"~\^(GET|HEAD|POST):/", rule), rule
        assert rule.endswith("(?:\\?.*)?$"), rule
    # Ids are limited to a safe alphabet, so no `.`, `%` or `/` can hide in one: the only free-form part of a rule
    # is the query string at the very end.
    for rule in rules:
        assert ".*" not in rule.removesuffix("(?:\\?.*)?$"), rule
        assert "(.*)" not in rule and "[^" not in rule, rule


def test_the_forwarded_authorization_header_needs_a_bearer_route_and_the_exact_token_shape():
    text = NGINX_CONF
    forward = text[text.index("$docstore_forward_authorization {") :]
    forward = forward[: forward.index("\n}") + 2]   # the `}` in `{43}` is not the end of the map

    assert re.findall(r'^\s*"(~[^"]+)"\s+(\S+);', forward, flags=re.MULTILINE) == [
        ("~^off:1:Bearer sfcli_[A-Za-z0-9_-]{43}$", "$http_authorization")
    ]
    assert re.search(r'default\s+"";', forward)
    # The condition is on the realm too: a Bearer route that is not also login-free forwards nothing.
    assert 'map "$docstore_auth_realm:$docstore_bearer_route:$http_authorization"' in text


def test_the_config_holds_no_certificate_key_or_password_hash():
    assert not re.search(r"BEGIN [A-Z ]*(CERTIFICATE|PRIVATE KEY)", NGINX_CONF)
    assert not re.search(r"\$2[aby]\$|\$apr1\$|\{SHA\}", NGINX_CONF)


# --- Certbot renewal -----------------------------------------------------------


def test_the_cron_file_renews_both_certificates():
    lines = [x for x in CRON.read_text().splitlines() if x and not x.startswith("#")]

    assert lines == [
        "17 1,9,17 * * * root /opt/certbot/bin/certbot renew --cert-name docstore-ip --quiet",
        "47 1,9,17 * * * root /opt/certbot/bin/certbot renew --cert-name docstore-domain --quiet",
    ]


def test_each_renewal_names_its_certificate_and_runs_at_its_own_minute():
    # A bare `certbot renew` would also try the expired test certificate, and two
    # runs in the same minute would fight over Certbot's lock.
    jobs = [x.split() for x in CRON.read_text().splitlines() if x and not x.startswith("#")]

    assert all("--cert-name" in job for job in jobs)
    assert len({job[0] for job in jobs}) == len(jobs)


def test_the_cron_file_is_valid_for_cron_d():
    data = CRON.read_bytes()

    assert b"\r" not in data
    assert data.endswith(b"\n")
    assert "." not in CRON.name  # cron ignores /etc/cron.d files with a dot in the name


def test_the_renewal_hook_is_exactly_the_verified_script():
    assert HOOK.read_bytes() == (
        b"#!/bin/sh\n"
        b"set -e\n"
        b"/usr/sbin/nginx -t\n"
        b"/usr/bin/systemctl reload nginx\n"
    )


def test_the_renewal_hook_has_lf_line_endings():
    assert b"\r" not in HOOK.read_bytes()


def test_line_endings_are_pinned_to_lf_for_files_installed_on_the_vm():
    attributes = (ROOT / ".gitattributes").read_text()

    assert "infra/** text eol=lf" in attributes
    assert "*.sh text eol=lf" in attributes


def test_the_renewal_hook_is_valid_shell():
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("no sh on this machine")

    done = subprocess.run([shell, "-n", str(HOOK)], capture_output=True, text=True)

    assert done.returncode == 0, done.stderr


def test_the_renewal_hook_is_executable_in_git():
    entry = git("ls-files", "-s", "infra/certbot/reload-nginx.sh")
    if not entry:
        pytest.skip("reload-nginx.sh is not tracked by git yet (git add it first)")

    assert entry.split()[0] == "100755"


# --- nothing secret is committed -----------------------------------------------

SECRET_NAMES = re.compile(
    r"(^|/)(\.env|\.htpasswd|htpasswd|id_rsa|id_ed25519|.*\.pem|.*\.key|.*\.p12)$"
    r"|(^|/)secrets/"
    r"|token.*\.json$"
)
TEXT_FILES = re.compile(r"\.(md|ya?ml|conf|sh|py|toml|txt|json|cfg|ini|env|example)$|^[^.]*$")
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")


def tracked_and_infra_files() -> list[str]:
    tracked = git("ls-files")
    names = set(tracked.splitlines()) if tracked else set()
    names |= {p.relative_to(ROOT).as_posix() for p in (ROOT / "infra").rglob("*") if p.is_file()}
    return sorted(names)


def test_no_env_file_password_file_key_or_token_is_tracked():
    names = [n for n in tracked_and_infra_files() if SECRET_NAMES.search(n)]

    assert names == []


def test_no_tracked_text_file_contains_a_private_key():
    offenders = []
    for name in tracked_and_infra_files():
        path = ROOT / name
        if path.is_file() and TEXT_FILES.search(name) and path.stat().st_size < 1_000_000:
            if PRIVATE_KEY.search(path.read_text(errors="ignore")):
                offenders.append(name)

    assert offenders == []


# --- CI must not skip the gateway tests ----------------------------------------


@pytest.mark.skipif(
    not os.environ.get("REQUIRE_GATEWAY_TESTS"),
    reason="only enforced where REQUIRE_GATEWAY_TESTS is set (the CI test job)",
)
def test_ci_has_what_the_gateway_tests_need():
    # tests/test_nginx_gateway.py skips itself without these, which would let
    # a broken gateway config pass CI without ever being started.
    nginx = os.environ.get("NGINX_BIN") or shutil.which("nginx") or "/usr/sbin/nginx"

    assert Path(nginx).exists(), "nginx is not installed"
    assert shutil.which("openssl"), "openssl is not installed"
    assert shutil.which("htpasswd"), "htpasswd (apache2-utils) is not installed"


# --- the deployment documents ----------------------------------------------------

DEPLOYMENT = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
EVIDENCE = (ROOT / "docs" / "HW3-M1-EVIDENCE.md").read_text(encoding="utf-8")
DESIGN = (ROOT / "DESIGN.md").read_text(encoding="utf-8")


def slug(heading: str) -> str:
    """The anchor GitHub makes for a heading."""
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return text.replace(" ", "-")


def anchors(markdown: str) -> set[str]:
    in_fence = False
    found = set()
    for line in markdown.splitlines():
        if line.startswith("```"):
            in_fence = not in_fence
        elif not in_fence and (match := re.match(r"#{1,6}\s+(.*)", line)):
            found.add(slug(match.group(1)))
    return found


def test_the_sections_the_config_files_point_to_exist():
    assert "Nginx gateway" in NGINX_CONF and "Certificate renewal" in CRON.read_text()
    headings = anchors(DEPLOYMENT)

    assert slug("8. Nginx gateway") in headings
    assert slug("Certificate renewal") in headings
    assert slug("Upload size") in headings


@pytest.mark.parametrize("name", ["DEPLOYMENT.md", "HW3-M1-EVIDENCE.md"])
def test_links_inside_the_deployment_documents_resolve(name):
    text = (ROOT / "docs" / name).read_text(encoding="utf-8")
    text_without_code = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    here = anchors(text)

    for target in re.findall(r"\]\(([^)\s]+)\)", text_without_code):
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        path, _, anchor = target.partition("#")
        if path:
            assert (ROOT / "docs" / path).resolve().exists(), f"{name}: {target} does not exist"
        elif anchor:
            assert anchor in here, f"{name}: no heading for #{anchor}"


def test_the_deployment_guide_does_not_open_port_8000():
    for pattern in (
        r"--dport\s+8000",
        r"8000[^\n]*0\.0\.0\.0/0",
        r"0\.0\.0\.0/0[^\n]*8000",
        r"http://<VM public IP>",
    ):
        assert not re.search(pattern, DEPLOYMENT), pattern
        assert not re.search(pattern, EVIDENCE), pattern


def test_every_public_8000_url_in_the_guides_is_a_check_that_it_fails():
    for text in (DEPLOYMENT, EVIDENCE):
        for line in text.splitlines():
            if re.search(r"https?://(?!127\.0\.0\.1)[\d.]+:8000", line):
                assert re.search(r"fail|must|refused|not ", line, re.IGNORECASE), line


def test_the_guides_never_put_a_password_on_a_command_line():
    for text in (DEPLOYMENT, EVIDENCE):
        assert not re.search(r"htpasswd[^\n]*\s-b\s", text)
        assert not re.search(r"curl[^\n]*(?:-u|--user)\s+\S+:\S+", text)
        assert not re.search(r"https?://[^/\s:@]+:[^/\s@]+@", text)


def test_the_evidence_file_has_every_pending_field_and_no_placeholder_left():
    for field in (
        "Final deployment tag",
        "Deployed commit SHA",
        "GitHub Actions workflow run",
        "Deployment timestamp",
        "Consumer test results",
        "Independent teammate verification",
        "Test artifact cleanup confirmation",
    ):
        assert re.search(rf"- {field}[^\n]*: `PENDING`", EVIDENCE), field

    assert "DEPLOYED_RUN_OUTPUT" not in EVIDENCE
    assert "LOCAL_TEST_RESULTS" not in EVIDENCE


def test_the_documents_do_not_claim_the_gateway_change_is_deployed():
    assert "has not been deployed" in DESIGN


def test_the_deployment_guide_says_what_runs_today():
    status = DEPLOYMENT.split("## Quick answers")[0]
    assert "What runs today" in status and "hw3-m2-1.1.0" in status
    assert "not yet deployed" not in DEPLOYMENT


def test_the_documents_say_the_gateway_login_is_not_the_final_authentication():
    for text in (DEPLOYMENT, DESIGN):
        assert re.search(r"not (?:a replacement|the final|the per-user)|does not replace|\*\*not\*\*", text)
        assert "tenant isolation" in text
