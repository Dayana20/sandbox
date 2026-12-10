"""Transactional persistence for CLI authorization codes and token families."""

import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from authlib.oauth2.rfc7636.challenge import compare_s256_code_challenge
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.auth.cli_pkce import valid_cli_redirect_uri
from app.auth.crypto import hash_state
from app.auth.database_slack_store import DatabaseSlackStore
from app.auth.errors import Unauthenticated
from app.db.models import (
    AuthSession,
    CliAuthorizationCode,
    CliConsent,
    CliCredential,
    CliFamilyAccessToken,
    CliRefreshToken,
    CliTokenFamily,
    SlackIdentity,
)

ACCESS_SECONDS = 15 * 60
CODE_SECONDS = 5 * 60
FAMILY_SECONDS = 30 * 24 * 60 * 60
_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]")


@dataclass(frozen=True, repr=False)
class CliTokens:
    access_token: str
    refresh_token: str
    expires_in: int = ACCESS_SECONDS


class CliOAuthStore:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def issue_code(
        self, session_token: str, user_id: str, redirect_uri: str, challenge: str,
        consent_token: str | None = None,
    ) -> str:
        if not valid_cli_redirect_uri(redirect_uri) or not _CHALLENGE.fullmatch(challenge):
            raise ValueError("Invalid CLI authorization parameters.")
        code = secrets.token_urlsafe(32)
        with self._sessions.begin() as db:
            DatabaseSlackStore._lock_active_user(db, user_id)
            now = datetime.now(UTC)
            session = db.execute(update(AuthSession).where(
                AuthSession.token_hash == hash_state(session_token),
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            ).values(revoked_at=AuthSession.revoked_at).returning(AuthSession)).scalar_one_or_none()
            if session is None:
                raise Unauthenticated()
            if consent_token is not None:
                consumed = db.execute(update(CliConsent).where(
                    CliConsent.token_hash == hash_state(consent_token),
                    CliConsent.session_hash == hash_state(session_token),
                    CliConsent.consumed_at.is_(None),
                    CliConsent.expires_at > now,
                ).values(consumed_at=now).returning(CliConsent.token_hash)).scalar_one_or_none()
                if consumed is None:
                    raise Unauthenticated()
            db.add(CliAuthorizationCode(
                code_hash=hash_state(code), user_id=user_id,
                slack_identity_id=session.slack_identity_id, redirect_uri=redirect_uri,
                code_challenge=challenge, expires_at=now + timedelta(seconds=CODE_SECONDS),
            ))
        return code

    def start_consent(self, session_token: str, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._sessions.begin() as db:
            DatabaseSlackStore._lock_active_user(db, user_id)
            now = datetime.now(UTC)
            session = db.execute(update(AuthSession).where(
                AuthSession.token_hash == hash_state(session_token),
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            ).values(revoked_at=AuthSession.revoked_at).returning(AuthSession.token_hash)).scalar_one_or_none()
            if session is None:
                raise Unauthenticated()
            db.add(CliConsent(
                token_hash=hash_state(token), session_hash=session,
                expires_at=now + timedelta(seconds=CODE_SECONDS),
            ))
        return token

    @staticmethod
    def _issue_tokens(db: Session, family: CliTokenFamily, now: datetime) -> CliTokens:
        access = "sfcli_" + secrets.token_urlsafe(32)
        refresh = "sfr_" + secrets.token_urlsafe(32)
        family_expiry = family.expires_at
        if family_expiry.tzinfo is None:
            family_expiry = family_expiry.replace(tzinfo=UTC)
        expiry = min(now + timedelta(seconds=ACCESS_SECONDS), family_expiry)
        expires_in = max(0, int((expiry - now).total_seconds()))
        db.add(CliCredential(
            token_hash=hash_state(access), user_id=family.user_id,
            slack_identity_id=family.slack_identity_id,
            expires_at=expiry,
        ))
        db.flush()
        db.add(CliFamilyAccessToken(token_hash=hash_state(access), family_id=family.id))
        db.add(CliRefreshToken(token_hash=hash_state(refresh), family_id=family.id))
        return CliTokens(access, refresh, expires_in)

    def exchange_code(
        self, code: str, redirect_uri: str, verifier: str, allowed_teams: frozenset[str]
    ) -> CliTokens | None:
        if not _VERIFIER.fullmatch(verifier) or not valid_cli_redirect_uri(redirect_uri):
            return None
        digest = hash_state(code)
        with self._sessions.begin() as db:
            user_id = db.scalar(select(CliAuthorizationCode.user_id).where(
                CliAuthorizationCode.code_hash == digest
            ))
            if user_id is None:
                return None
            try:
                DatabaseSlackStore._lock_active_user(db, user_id)
            except Unauthenticated:
                return None
            now = datetime.now(UTC)
            row = db.execute(select(CliAuthorizationCode, SlackIdentity.team_id).join(
                SlackIdentity, CliAuthorizationCode.slack_identity_id == SlackIdentity.id
            ).where(
                CliAuthorizationCode.code_hash == digest,
                CliAuthorizationCode.consumed_at.is_(None),
                CliAuthorizationCode.revoked_at.is_(None),
                CliAuthorizationCode.expires_at > now,
                CliAuthorizationCode.redirect_uri == redirect_uri,
            )).one_or_none()
            if row is None or row.team_id not in allowed_teams:
                return None
            authorization = row[0]
            if not compare_s256_code_challenge(verifier, authorization.code_challenge):
                return None
            authorization.consumed_at = now
            family = CliTokenFamily(
                user_id=user_id, slack_identity_id=authorization.slack_identity_id,
                expires_at=now + timedelta(seconds=FAMILY_SECONDS),
            )
            db.add(family)
            db.flush()
            return self._issue_tokens(db, family, now)

    @staticmethod
    def _revoke_family(db: Session, family: CliTokenFamily, now: datetime) -> None:
        family.revoked_at = now
        db.execute(update(CliCredential).where(
            CliCredential.token_hash.in_(
                select(CliFamilyAccessToken.token_hash).where(
                    CliFamilyAccessToken.family_id == family.id
                )
            ),
            CliCredential.revoked_at.is_(None),
        ).values(revoked_at=now))

    def refresh(self, token: str, allowed_teams: frozenset[str]) -> CliTokens | None:
        digest = hash_state(token)
        with self._sessions.begin() as db:
            user_id = db.scalar(select(CliTokenFamily.user_id).join(
                CliRefreshToken, CliRefreshToken.family_id == CliTokenFamily.id
            ).where(CliRefreshToken.token_hash == digest))
            if user_id is None:
                return None
            try:
                DatabaseSlackStore._lock_active_user(db, user_id)
            except Unauthenticated:
                return None
            now = datetime.now(UTC)
            row = db.execute(select(CliRefreshToken, CliTokenFamily, SlackIdentity.team_id).join(
                CliTokenFamily, CliRefreshToken.family_id == CliTokenFamily.id
            ).join(SlackIdentity, CliTokenFamily.slack_identity_id == SlackIdentity.id).where(
                CliRefreshToken.token_hash == digest,
                CliTokenFamily.revoked_at.is_(None),
                CliTokenFamily.expires_at > now,
            )).one_or_none()
            if row is None or row.team_id not in allowed_teams:
                return None
            refresh, family, _ = row
            if refresh.consumed_at is not None:
                self._revoke_family(db, family, now)
                return None
            refresh.consumed_at = now
            return self._issue_tokens(db, family, now)

    def revoke_refresh(self, token: str) -> None:
        with self._sessions.begin() as db:
            user_id = db.scalar(select(CliTokenFamily.user_id).join(
                CliRefreshToken, CliRefreshToken.family_id == CliTokenFamily.id
            ).where(CliRefreshToken.token_hash == hash_state(token)))
            if user_id is None:
                return
            try:
                DatabaseSlackStore._lock_active_user(db, user_id)
            except Unauthenticated:
                return
            now = datetime.now(UTC)
            family = db.scalar(select(CliTokenFamily).join(
                CliRefreshToken, CliRefreshToken.family_id == CliTokenFamily.id
            ).where(CliRefreshToken.token_hash == hash_state(token)))
            if family is not None and family.revoked_at is None:
                self._revoke_family(db, family, now)
