import os
from typing import Literal

from dotenv import load_dotenv


load_dotenv()


def get_auth_mode() -> Literal["dev", "session"]:
    value = os.getenv("AUTH_MODE", "session")
    if value == "dev":
        return "dev"
    if value == "session":
        return "session"
    raise ValueError("AUTH_MODE must be 'dev' or 'session'")


def get_environment() -> Literal["development", "test", "production"]:
    value = os.getenv("ENV", "development")
    if value == "development":
        return "development"
    if value == "test":
        return "test"
    if value == "production":
        return "production"
    raise ValueError("ENV must be 'development', 'test', or 'production'")


class Settings:
    auth_mode: Literal["dev", "session"] = get_auth_mode()
    env: Literal["development", "test", "production"] = get_environment()
    token_encryption_key: str | None = os.getenv("TOKEN_ENCRYPTION_KEY")
    local_dropbox_oauth: bool = os.getenv("LOCAL_DROPBOX_OAUTH", "0") == "1"
    local_slack_sign_in: bool = os.getenv("LOCAL_SLACK_SIGN_IN", "0") == "1"
    production_slack_sign_in: bool = os.getenv("PRODUCTION_SLACK_SIGN_IN", "0") == "1"
    production_auth_origin: str = os.getenv("PRODUCTION_AUTH_ORIGIN", "https://129.80.227.209")
    production_user_dropbox_oauth: bool = os.getenv("PRODUCTION_USER_DROPBOX_OAUTH", "0") == "1"
    production_user_trello_oauth: bool = os.getenv("PRODUCTION_USER_TRELLO_OAUTH", "0") == "1"
    production_user_calendar_oauth: bool = os.getenv("PRODUCTION_USER_CALENDAR_OAUTH", "0") == "1"
    local_auth_database: bool = os.getenv("LOCAL_AUTH_DATABASE", "0") == "1"
    local_user_dropbox_oauth: bool = os.getenv("LOCAL_USER_DROPBOX_OAUTH", "0") == "1"
    dropbox_user_redirect_uri: str | None = os.getenv("DROPBOX_USER_REDIRECT_URI")
    local_user_calendar_oauth: bool = os.getenv("LOCAL_USER_CALENDAR_OAUTH", "0") == "1"
    google_client_id: str | None = os.getenv("GOOGLE_CLIENT_ID")
    google_client_secret: str | None = os.getenv("GOOGLE_CLIENT_SECRET")
    google_calendar_redirect_uri: str | None = os.getenv("GOOGLE_CALENDAR_REDIRECT_URI")
    local_user_trello_oauth: bool = os.getenv("LOCAL_USER_TRELLO_OAUTH", "0") == "1"
    trello_app_secret: str | None = os.getenv("TRELLO_APP_SECRET")
    trello_user_redirect_uri: str | None = os.getenv("TRELLO_USER_REDIRECT_URI")
    slack_client_id: str | None = os.getenv("SLACK_CLIENT_ID")
    slack_client_secret: str | None = os.getenv("SLACK_CLIENT_SECRET")
    slack_redirect_uri: str | None = os.getenv("SLACK_REDIRECT_URI")
    slack_session_secret: str | None = os.getenv("SLACK_SESSION_SECRET")
    slack_allowed_workspace_ids: str = os.getenv("SLACK_ALLOWED_WORKSPACE_IDS", "")
    # The Slack bot (clients/slack): Slack's signing secret, and the bot's own
    # secret for POST /v1/auth/slack/bot-token. The route exists only when both are set.
    slack_signing_secret: str | None = os.getenv("SLACK_SIGNING_SECRET")
    slack_bot_api_secret: str | None = os.getenv("SLACK_BOT_API_SECRET")
    # The Slack bot's exact address on its internal network to the API (compose.slack.yaml). Requests from it
    # may reach only POST /v1/auth/slack/bot-token. Empty: no such restriction (no bot).
    slack_bot_peer_addresses: str = os.getenv("SLACK_BOT_PEER_ADDRESSES", "")
    # The Milestone 1 routes on the shared provider accounts (/files, POST /workflows/meeting) have no user
    # and no approval. With production sign-in they are left out unless this is 1.
    legacy_shared_routes: bool = os.getenv("LEGACY_SHARED_ROUTES", "0") == "1"

    # Durable workflow, proposal and approval state (HW3-05). PostgreSQL in
    # deployment (postgresql+psycopg://user:pass@host/db); the SQLite default
    # is for local runs only.
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./local.db")

    # Connection limits, kept small for the 1 GB VM: at most
    # DB_POOL_SIZE + DB_MAX_OVERFLOW connections per API process.
    db_pool_size: int = int(os.getenv("DB_POOL_SIZE", "3"))
    db_max_overflow: int = int(os.getenv("DB_MAX_OVERFLOW", "2"))
    db_pool_timeout_seconds: int = int(os.getenv("DB_POOL_TIMEOUT_SECONDS", "5"))
    db_connect_timeout_seconds: int = int(os.getenv("DB_CONNECT_TIMEOUT_SECONDS", "5"))
    db_statement_timeout_ms: int = int(os.getenv("DB_STATEMENT_TIMEOUT_MS", "15000"))

    # How long a proposal can wait for a decision before it expires.
    proposal_ttl_seconds: int = int(os.getenv("PROPOSAL_TTL_SECONDS", "86400"))

    app_name: str = os.getenv(
        "APP_NAME",
        "Project Review Agent",
    )
    app_version: str = os.getenv("APP_VERSION", "1.2.1")

    calendar_impl: str = os.getenv(
        "CALENDAR_IMPL",
        "fake",
    )

    team5_token_file: str | None = os.getenv("TEAM5_TOKEN_FILE")

    tracker_impl: str = os.getenv(
        "TRACKER_IMPL",
        "fake",
    )

    trello_api_key: str | None = os.getenv("TRELLO_API_KEY")

    trello_token: str | None = os.getenv("TRELLO_TOKEN")

    trello_list_id: str | None = os.getenv("TRELLO_LIST_ID")

    dropbox_access_token: str | None = os.getenv(
        "DROPBOX_ACCESS_TOKEN"
    )

    dropbox_refresh_token: str | None = os.getenv("DROPBOX_REFRESH_TOKEN")

    dropbox_app_key: str | None = os.getenv("DROPBOX_APP_KEY")

    dropbox_app_secret: str | None = os.getenv("DROPBOX_APP_SECRET")

    # One Redis for both features. Metadata caching is on only when this is
    # set. Uploads that send an Idempotency-Key are refused (503) without it.
    redis_url: str | None = os.getenv("REDIS_URL")

    metadata_cache_ttl_seconds: int = int(os.getenv("METADATA_CACHE_TTL_SECONDS", "60"))

    # How long an Idempotency-Key is remembered. Must be a positive number.
    idempotency_ttl_seconds: int = int(os.getenv("IDEMPOTENCY_TTL_SECONDS", "86400"))


settings = Settings()
