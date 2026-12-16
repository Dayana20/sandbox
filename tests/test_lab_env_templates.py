"""infra/lab/*.env.example: the names are the ones the code reads, nothing secret is in them, and an unfilled copy cannot run."""

import re
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from app.core.config import Settings
from app.main import create_app
from scripts.deploy_release import DeploymentError, refuse_unsafe_settings
from tests.production_app import LAB_ORIGIN, apply_production_settings
from tests.test_gateway_routes import walk

LAB = Path(__file__).resolve().parent.parent / "infra" / "lab"
RUNTIME = LAB / "runtime.env.example"
AGENT = LAB / "agent.env.example"

# Values that are secrets, or identify a customer's account: always empty in a template.
EMPTY_IN_TEMPLATE = {
    "FORWARDED_ALLOW_IPS", "SLACK_CLIENT_ID", "SLACK_CLIENT_SECRET", "SLACK_SESSION_SECRET", "SLACK_ALLOWED_WORKSPACE_IDS",
    "TOKEN_ENCRYPTION_KEY", "DROPBOX_APP_KEY", "TRELLO_API_KEY", "TRELLO_APP_SECRET", "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET", "DROPBOX_ACCESS_TOKEN",
}
# Read by something other than Settings: uvicorn (the proxy trust list) and the release tool.
NOT_IN_SETTINGS = {"FORWARDED_ALLOW_IPS", "DROPBOX_ACCESS_TOKEN"}


def parse(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            assert key not in values, f"{key} is set twice"
            values[key] = value
    return values


def settings_from(values: dict[str, str]) -> dict[str, object]:
    """What the application would hold if it read this file: each name maps to its Settings attribute."""
    out: dict[str, object] = {}
    for key, value in values.items():
        if key in NOT_IN_SETTINGS or key in ("ENV", "AUTH_MODE"):
            continue
        attribute = key.lower()
        assert hasattr(Settings, attribute), f"{key} is not a setting the application reads"
        default = getattr(Settings, attribute)
        out[attribute] = (value == "1") if isinstance(default, bool) else (value or None) if default is None else value
    out["env"], out["auth_mode"] = values["ENV"], values["AUTH_MODE"]
    return out


def test_every_name_is_one_the_application_reads():
    settings_from(parse(RUNTIME))


def test_the_template_asks_for_exactly_the_lab_configuration():
    values = parse(RUNTIME)

    assert (values["ENV"], values["AUTH_MODE"]) == ("production", "session")
    assert values["PRODUCTION_SLACK_SIGN_IN"] == "1"
    assert [values[f"PRODUCTION_USER_{name}_OAUTH"] for name in ("DROPBOX", "TRELLO", "CALENDAR")] == ["1", "1", "1"]
    assert values["PRODUCTION_AUTH_ORIGIN"] == LAB_ORIGIN
    for key, path in (("SLACK_REDIRECT_URI", "/v1/auth/slack/callback"), ("DROPBOX_USER_REDIRECT_URI", "/v1/auth/dropbox/callback"),
                      ("TRELLO_USER_REDIRECT_URI", "/v1/auth/trello/callback"), ("GOOGLE_CALENDAR_REDIRECT_URI", "/v1/auth/calendar/callback")):
        assert values[key] == LAB_ORIGIN + path
    assert not any(key.startswith("LOCAL_") for key in values) and "RELEASE" not in values
    assert values["CALENDAR_IMPL"] == values["TRACKER_IMPL"] == "fake"


@pytest.mark.parametrize("path", [RUNTIME, AGENT])
def test_nothing_secret_is_in_a_template(path):
    values = parse(path)
    text = path.read_text()

    for key in EMPTY_IN_TEMPLATE & set(values):
        assert values[key] == "", f"{key} must be empty in the template"
    # A database URL carries a password: only the named placeholder is allowed there.
    for key in ("DATABASE_URL",):
        assert re.fullmatch(r"postgresql\+psycopg://docstore_(app|agent):REPLACE_WITH_[A-Z_]+@db:5432/docstore", values[key]), key
    assert not re.search(r"BEGIN [A-Z ]*(PRIVATE KEY|CERTIFICATE)", text)
    assert not re.search(r"xox[abprs]-|ghp_|github_pat_|sk-ant-|sk-[A-Za-z0-9]{20}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30}", text)
    assert not re.search(r"[A-Za-z0-9+/_-]{40,}={0,2}", re.sub(r"^\s*#.*$", "", text, flags=re.MULTILINE)), "a long random-looking value"
    assert not re.search(r"(?<![0-9.])(?:\d{1,3}\.){3}\d{1,3}(?![0-9.])", "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#"))), "a literal address is a deployment fact, not a template value"


def test_the_agent_template_passes_the_release_tools_least_privilege_rules():
    values = parse(AGENT)

    refuse = [name for name in values if name.startswith(("DROPBOX_", "TRELLO_", "TEAM5_", "GOOGLE_", "SLACK_", "TOKEN_ENCRYPTION_KEY"))]
    assert refuse == []
    with pytest.raises(DeploymentError, match="FORWARDED_ALLOW_IPS"):
        refuse_unsafe_settings(values, "agent")  # empty until the gateway address is filled in
    refuse_unsafe_settings({**values, "FORWARDED_ALLOW_IPS": "172.18.0.1"}, "agent")


def test_the_release_tool_stops_an_unfilled_copy_and_accepts_one_with_the_gateway_address():
    values = parse(RUNTIME)

    with pytest.raises(DeploymentError, match="FORWARDED_ALLOW_IPS"):
        refuse_unsafe_settings(values, "runtime")
    refuse_unsafe_settings({**values, "FORWARDED_ALLOW_IPS": "172.18.0.1"}, "runtime")
    with pytest.raises(DeploymentError, match="FORWARDED_ALLOW_IPS"):
        refuse_unsafe_settings({**values, "FORWARDED_ALLOW_IPS": "*"}, "runtime")


def test_an_unfilled_copy_cannot_start_the_api(monkeypatch, tmp_path):
    # With the flags on and every secret empty, the application refuses to start rather than run half-configured.
    apply_production_settings(monkeypatch, tmp_path, origin=LAB_ORIGIN)
    from app.core.config import settings as live

    for attribute, value in settings_from(parse(RUNTIME)).items():
        monkeypatch.setattr(live, attribute, value)

    with pytest.raises(RuntimeError):
        create_app()


def test_a_filled_copy_starts_the_api_with_every_flag_on(monkeypatch, tmp_path):
    # The same names and the same URLs as the template, with made-up secrets: the application accepts the configuration
    # (it does not call a provider on start). This proves the template matches what the code requires, not that any
    # provider works.
    apply_production_settings(monkeypatch, tmp_path, origin=LAB_ORIGIN)
    from app.core.config import settings as live

    fill = {
        "SLACK_CLIENT_ID": "x", "SLACK_CLIENT_SECRET": "x", "SLACK_SESSION_SECRET": "s" * 40, "SLACK_ALLOWED_WORKSPACE_IDS": "T123",
        "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(), "DROPBOX_APP_KEY": "x", "TRELLO_API_KEY": "x",
        "TRELLO_APP_SECRET": "x", "GOOGLE_CLIENT_ID": "x", "GOOGLE_CLIENT_SECRET": "x",
        "DATABASE_URL": "postgresql+psycopg://docstore_app:x@db:5432/docstore",
    }
    values = {**parse(RUNTIME), **fill}
    for attribute, value in settings_from(values).items():
        monkeypatch.setattr(live, attribute, value)

    app = create_app()

    assert app.state.production_slack_sign_in is True
    paths = {path for _, path in walk(app)}
    assert {"/v1/auth/dropbox/callback", "/v1/auth/trello/callback", "/v1/auth/calendar/callback", "/v1/auth/slack/callback"} <= paths
