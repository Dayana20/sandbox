"""Verify the opt-in Slack gateway map against a real Nginx when available."""

import re
from pathlib import Path

import pytest

from tests import test_nginx_gateway as gateway_tests


pytestmark = pytest.mark.skipif(
    gateway_tests.NGINX is None or gateway_tests.OPENSSL is None,
    reason="needs nginx and openssl installed (or NGINX_BIN set)",
)


def test_opt_in_slack_map_only_exempts_selected_raw_routes(tmp_path, monkeypatch):
    root = Path(__file__).parent.parent
    site = (root / "infra/nginx/document-storage.conf").read_text()
    slack_map = (root / "infra/nginx/slack-auth-map.conf").read_text()
    site, replacements = re.subn(
        r'map "\$request_method:\$request_uri" \$docstore_auth_realm \{.*?^\}',
        lambda _: slack_map,
        site,
        flags=re.DOTALL | re.MULTILINE,
    )
    assert replacements == 1
    config = tmp_path / "source.conf"
    config.write_text(site)
    monkeypatch.setattr(gateway_tests, "CONFIG", config)
    gateway, process = gateway_tests.start_gateway(tmp_path)
    try:
        for method, path in (
            ("GET", "/v1/auth/slack/start"), ("GET", "/v1/auth/slack/callback?code=x"),
            ("GET", "/v1/me"), ("GET", "/v1/whoami"), ("POST", "/v1/auth/logout"),
            ("GET", "/v1/projects"), ("GET", "/v1/auth/cli"),
            ("GET", "/v1/auth/cli/authorize"), ("GET", "/v1/auth/cli/consent"),
            ("POST", "/v1/auth/cli/approve"), ("POST", "/v1/auth/cli/token"),
            ("POST", "/v1/auth/cli/revoke"),
            ("POST", "/v1/auth/cli/credentials"), ("POST", "/v1/auth/cli/logout"),
            ("POST", "/v1/auth/cli/revoke-other-devices"),
            ("GET", "/v1/trello-picker"), ("GET", "/v1/connections/trello/lists"),
            ("GET", "/v1/connections/dropbox"), ("GET", "/v1/connections/trello"),
            ("GET", "/v1/connections/calendar"),
            ("POST", "/v1/connections/dropbox/start"), ("POST", "/v1/connections/trello/start"),
            ("POST", "/v1/connections/calendar/start"),
            ("POST", "/v1/connections/dropbox/disconnect"),
            ("POST", "/v1/connections/trello/disconnect"),
            ("POST", "/v1/connections/calendar/disconnect"),
            ("GET", "/v1/auth/dropbox/callback?code=x"), ("GET", "/v1/auth/trello/callback?code=x"),
            ("GET", "/v1/auth/calendar/callback?code=x"),
            ("POST", "/v1/workflows"), ("GET", "/v1/workflows/wf_test"),
            ("POST", "/v1/workflows/wf_test/cancel"), ("GET", "/v1/proposals/pr_test"),
            ("POST", "/v1/proposals/pr_test/decision"),
        ):
            assert gateway.send(method, path).status == 200
        for method, path in (
            ("POST", "/v1/auth/slack/start"), ("POST", "/v1/connections/dropbox"),
            ("GET", "/v1/auth/cli/credentials"), ("POST", "/v1/projects"),
            ("POST", "/v1/auth/cli/authorize"), ("GET", "/v1/auth/cli/token"),
            ("GET", "/v1/auth/cli/approve"), ("GET", "/v1/auth/cli/revoke"),
            ("GET", "/v1/auth/cli/revoke-other-devices"),
            ("POST", "/v1/connections/calendar"), ("GET", "/v1/connections/calendar/start"),
            ("GET", "/v1/connections/dropbox/disconnect"),
            ("POST", "/v1/auth/calendar/callback"), ("GET", "/v1/connections/dropbox/start"),
            ("GET", "/files"), ("GET", "/v1/workflows/../me"),
            ("GET", "/v1/workflows/%2e%2e/me"), ("GET", "//v1/me"),
            ("GET", "/v1/me/"), ("POST", "/v1/proposals/pr_test/other"),
        ):
            assert gateway.send(method, path).status == 401
    finally:
        gateway_tests.stop_gateway(gateway, process)
