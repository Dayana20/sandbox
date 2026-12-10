"""A production-mode application for the gateway tests.

`ENV=production`, `AUTH_MODE=session`, production Slack sign-in and, optionally,
all three provider flags, with the settings the application checks at startup
(app/main.py). Only the database differs from a deployment: it is SQLite in a
temporary folder (the tests/auth tests do the same), so no PostgreSQL is
needed. Nothing here is a real credential or contacts a real provider: the
values are made up, and a provider is only ever reached by the tests that
replace it. These tests therefore show how the gateway and the application fit
together; they are not evidence of a working Slack, Dropbox, Trello or Google
sign-in (docs/HW3-M2-GATEWAY-AUTH.md says what is).
"""

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.db.models import Base

LAB_ORIGIN = "https://syncflow-m2-lab-61202.duckdns.org"
PRODUCTION_ORIGIN = "https://syncflow.duckdns.org"
ADDRESS_ORIGIN = "https://129.80.227.209"


@dataclass(frozen=True)
class ProductionApp:
    origin: str
    host: str
    sessions: sessionmaker


def apply_production_settings(monkeypatch, tmp_path: Path, *, origin: str = LAB_ORIGIN,
                             providers: bool = True) -> ProductionApp:
    """Set every setting a production start needs, then call `create_app()`."""
    host = urlsplit(origin).hostname or ""
    values = {
        "env": "production", "auth_mode": "session",
        "local_slack_sign_in": False, "local_auth_database": False, "local_dropbox_oauth": False,
        "local_user_dropbox_oauth": False, "local_user_calendar_oauth": False, "local_user_trello_oauth": False,
        "production_slack_sign_in": True, "production_auth_origin": origin,
        "production_user_dropbox_oauth": providers, "production_user_trello_oauth": providers,
        "production_user_calendar_oauth": providers,
        "database_url": "postgresql+psycopg://user:password@db/test",
        "token_encryption_key": Fernet.generate_key().decode(),
        "slack_client_id": "test-client", "slack_client_secret": "test-secret",
        "slack_session_secret": "s" * 40, "slack_allowed_workspace_ids": "T123",
        "slack_redirect_uri": f"{origin}/v1/auth/slack/callback",
        "dropbox_app_key": "test-dropbox-key", "dropbox_user_redirect_uri": f"{origin}/v1/auth/dropbox/callback",
        "trello_api_key": "test-trello-key", "trello_app_secret": "test-trello-secret",
        "trello_user_redirect_uri": f"{origin}/v1/auth/trello/callback",
        "google_client_id": "test-google-id", "google_client_secret": "test-google-secret",
        "google_calendar_redirect_uri": f"{origin}/v1/auth/calendar/callback",
    }
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value)
    # The Slack bot's routes (a separate PR) are mounted only when its secrets are set. Set them when the setting exists, so the
    # route walk in tests/test_gateway_routes.py sees them and fails until someone decides who authenticates each one.
    for key, value in (("slack_signing_secret", "t" * 32), ("slack_bot_api_secret", "b" * 40)):
        if hasattr(settings, key):
            monkeypatch.setattr(settings, key, value)
    engine = create_engine(f"sqlite:///{tmp_path / 'gateway-auth-test.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("app.db.session.get_sessionmaker", lambda: sessions)
    return ProductionApp(origin, host, sessions)
