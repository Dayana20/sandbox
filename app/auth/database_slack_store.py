"""Database-backed sessions for the opt-in local Slack prototype."""

import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.auth.crypto import TokenCipher, hash_state
from app.auth.slack import SESSION_SECONDS, TRANSACTION_SECONDS, SlackSession
from app.db.models import (
    AuditEvent, AuthSession, CliAuthorizationCode, CliConsent, CliCredential, CliFamilyAccessToken,
    CliTokenFamily, SlackIdentity, SlackOAuthTransaction, User, new_id,
)


class DatabaseSlackStore:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    @staticmethod
    def _lock_active_user(db: Session, user_id: str) -> None:
        from app.auth.errors import Unauthenticated

        user = db.execute(update(User).where(
            User.id == user_id, User.disabled_at.is_(None)
        ).values(disabled_at=User.disabled_at).returning(User.id)).scalar_one_or_none()
        if user is None:
            raise Unauthenticated()

    def start_transaction(self) -> str:
        state = secrets.token_urlsafe(32)
        with self._sessions.begin() as db:
            db.add(SlackOAuthTransaction(
                state_hash=hash_state(state),
                expires_at=datetime.now(UTC) + timedelta(seconds=TRANSACTION_SECONDS),
            ))
        return state

    def consume_transaction(self, state: str) -> bool:
        now = datetime.now(UTC)
        with self._sessions.begin() as db:
            consumed = db.execute(update(SlackOAuthTransaction).where(
                SlackOAuthTransaction.state_hash == hash_state(state),
                SlackOAuthTransaction.expires_at > now,
                SlackOAuthTransaction.consumed_at.is_(None),
            ).values(consumed_at=now).returning(SlackOAuthTransaction.state_hash)).scalar_one_or_none()
            return consumed is not None

    def create_session(self, team_id: str, user_id: str) -> tuple[str, SlackSession]:
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        expires = now + timedelta(seconds=SESSION_SECONDS)
        with self._sessions.begin() as db:
            identity = db.scalar(select(SlackIdentity).where(
                SlackIdentity.team_id == team_id, SlackIdentity.slack_user_id == user_id
            ))
            if identity is None:
                try:
                    with db.begin_nested():
                        internal_id = new_id("usr")
                        db.add(User(id=internal_id))
                        db.flush()
                        identity = SlackIdentity(
                            user_id=internal_id, team_id=team_id, slack_user_id=user_id
                        )
                        db.add(identity)
                        db.flush()
                except IntegrityError:
                    identity = db.scalar(select(SlackIdentity).where(
                        SlackIdentity.team_id == team_id, SlackIdentity.slack_user_id == user_id
                    ))
                    if identity is None:
                        raise
            self._lock_active_user(db, identity.user_id)
            db.add(AuthSession(
                token_hash=hash_state(token), user_id=identity.user_id,
                slack_identity_id=identity.id,
                csrf_token_encrypted=TokenCipher().encrypt(csrf, identity.user_id),
                expires_at=expires,
            ))
            result = SlackSession(
                user_id=identity.user_id, team_id=team_id, slack_user_id=user_id,
                csrf_token=csrf, expires_at=expires.timestamp(),
            )
        return token, result

    def get_session(self, token: str | None) -> SlackSession | None:
        if not token:
            return None
        now = datetime.now(UTC)
        with self._sessions() as db:
            row = db.execute(
                select(AuthSession, SlackIdentity)
                .join(SlackIdentity, AuthSession.slack_identity_id == SlackIdentity.id)
                .join(User, AuthSession.user_id == User.id)
                .where(
                    AuthSession.token_hash == hash_state(token),
                    AuthSession.revoked_at.is_(None),
                    AuthSession.expires_at > now,
                    User.disabled_at.is_(None),
                )
            ).one_or_none()
            if row is None:
                return None
            session, identity = row
            expiry = session.expires_at
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=UTC)
            return SlackSession(
                user_id=session.user_id, team_id=identity.team_id,
                slack_user_id=identity.slack_user_id,
                csrf_token=TokenCipher().decrypt(session.csrf_token_encrypted, session.user_id),
                expires_at=expiry.timestamp(),
            )

    def revoke_session(self, token: str | None) -> None:
        if token:
            with self._sessions.begin() as db:
                db.execute(update(AuthSession).where(
                    AuthSession.token_hash == hash_state(token),
                    AuthSession.revoked_at.is_(None),
                ).values(revoked_at=datetime.now(UTC)))

    def create_cli_credential(self, session_token: str, user_id: str) -> tuple[str, datetime]:
        from app.auth.errors import Unauthenticated

        now = datetime.now(UTC)
        expires = now + timedelta(days=7)
        token = "sfcli_" + secrets.token_urlsafe(32)
        with self._sessions.begin() as db:
            self._lock_active_user(db, user_id)
            session = db.execute(update(AuthSession).where(
                AuthSession.token_hash == hash_state(session_token),
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            ).values(revoked_at=AuthSession.revoked_at).returning(AuthSession)).scalar_one_or_none()
            if session is None:
                raise Unauthenticated()
            db.add(CliCredential(
                token_hash=hash_state(token), user_id=user_id,
                slack_identity_id=session.slack_identity_id, expires_at=expires,
            ))
        return token, expires

    def revoke_other_credentials(
        self, session_token: str, user_id: str, request_id: str | None
    ) -> None:
        from app.auth.errors import Unauthenticated

        now = datetime.now(UTC)
        token_hash = hash_state(session_token)
        with self._sessions.begin() as db:
            self._lock_active_user(db, user_id)
            session = db.execute(update(AuthSession).where(
                AuthSession.token_hash == token_hash,
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            ).values(revoked_at=AuthSession.revoked_at).returning(
                AuthSession.token_hash
            )).scalar_one_or_none()
            if session is None:
                raise Unauthenticated()
            db.execute(update(AuthSession).where(
                AuthSession.user_id == user_id,
                AuthSession.token_hash != token_hash,
                AuthSession.revoked_at.is_(None),
            ).values(revoked_at=now))
            db.execute(update(CliCredential).where(
                CliCredential.user_id == user_id, CliCredential.revoked_at.is_(None),
            ).values(revoked_at=now))
            db.execute(update(CliAuthorizationCode).where(
                CliAuthorizationCode.user_id == user_id, CliAuthorizationCode.revoked_at.is_(None),
            ).values(revoked_at=now))
            db.execute(update(CliConsent).where(
                CliConsent.session_hash.in_(
                    select(AuthSession.token_hash).where(AuthSession.user_id == user_id)
                ),
                CliConsent.consumed_at.is_(None),
            ).values(consumed_at=now))
            db.execute(update(CliTokenFamily).where(
                CliTokenFamily.user_id == user_id, CliTokenFamily.revoked_at.is_(None),
            ).values(revoked_at=now))
            db.add(AuditEvent(
                user_id=user_id, action="auth.revoke_other_credentials",
                target=user_id, outcome="completed", request_id=request_id,
            ))

    def get_cli_user(self, token: str) -> tuple[str, str] | None:
        with self._sessions() as db:
            row = db.execute(
                select(CliCredential.user_id, SlackIdentity.team_id)
                .join(SlackIdentity, CliCredential.slack_identity_id == SlackIdentity.id)
                .join(User, CliCredential.user_id == User.id)
                .where(
                    CliCredential.token_hash == hash_state(token),
                    CliCredential.revoked_at.is_(None),
                    CliCredential.expires_at > datetime.now(UTC),
                    User.disabled_at.is_(None),
                )
            ).one_or_none()
            return (row.user_id, row.team_id) if row else None

    def revoke_cli_credential(self, token: str) -> None:
        from app.auth.cli_oauth_store import CliOAuthStore
        from app.auth.errors import Unauthenticated

        digest = hash_state(token)
        with self._sessions.begin() as db:
            user_id = db.scalar(select(CliCredential.user_id).where(
                CliCredential.token_hash == digest
            ))
            if user_id is None:
                return
            try:
                self._lock_active_user(db, user_id)
            except Unauthenticated:
                return
            family = db.scalar(select(CliTokenFamily).join(
                CliFamilyAccessToken, CliFamilyAccessToken.family_id == CliTokenFamily.id
            ).where(CliFamilyAccessToken.token_hash == digest))
            now = datetime.now(UTC)
            if family is not None and family.revoked_at is None:
                CliOAuthStore._revoke_family(db, family, now)
            db.execute(update(CliCredential).where(
                CliCredential.token_hash == digest,
                CliCredential.revoked_at.is_(None),
            ).values(revoked_at=now))
