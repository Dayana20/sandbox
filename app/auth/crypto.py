import hashlib
import json

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import settings


class CryptoError(Exception):
    pass


class TokenCipher:
    def __init__(self, key: str | None = None) -> None:
        self._key = key if key is not None else settings.token_encryption_key

    def _fernet(self) -> MultiFernet:
        if not self._key:
            raise CryptoError("Token encryption key is not configured.")
        try:
            return MultiFernet(
                [Fernet(key.strip().encode("ascii")) for key in self._key.split(",")]
            )
        except (ValueError, UnicodeEncodeError):
            raise CryptoError("Token encryption key is invalid.") from None

    def encrypt(self, plaintext: str, user_id: str) -> str:
        envelope = json.dumps({"user_id": user_id, "token": plaintext})
        return self._fernet().encrypt(envelope.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str, user_id: str) -> str:
        fernet = self._fernet()
        try:
            payload = json.loads(fernet.decrypt(ciphertext.encode("ascii")))
        except (InvalidToken, ValueError, UnicodeEncodeError, UnicodeDecodeError):
            raise CryptoError("Unable to decrypt token.") from None
        if (
            not isinstance(payload, dict)
            or payload.get("user_id") != user_id
            or not isinstance(payload.get("token"), str)
        ):
            raise CryptoError("Unable to decrypt token.")
        return payload["token"]


def hash_state(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()
