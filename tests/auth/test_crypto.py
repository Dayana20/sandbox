import hashlib

import pytest
from cryptography.fernet import Fernet

from app.auth.crypto import CryptoError, TokenCipher, hash_state
from app.core.config import settings


def key():
    return Fernet.generate_key().decode("ascii")


def test_round_trip_and_user_binding():
    cipher = TokenCipher(key())
    token = "sensitive-refresh-token"
    encrypted = cipher.encrypt(token, "alice")
    assert encrypted != token
    assert cipher.decrypt(encrypted, "alice") == token
    with pytest.raises(CryptoError):
        cipher.decrypt(encrypted, "bob")


def test_wrong_key_and_rotation():
    old, new = key(), key()
    encrypted = TokenCipher(old).encrypt("secret", "alice")
    with pytest.raises(CryptoError):
        TokenCipher(new).decrypt(encrypted, "alice")
    rotated = TokenCipher(f"{new},{old}")
    assert rotated.decrypt(encrypted, "alice") == "secret"
    assert TokenCipher(new).decrypt(rotated.encrypt("new secret", "alice"), "alice") == "new secret"


def test_missing_and_invalid_key(monkeypatch):
    monkeypatch.setattr(settings, "token_encryption_key", None)
    with pytest.raises(CryptoError, match="not configured"):
        TokenCipher().encrypt("secret", "alice")
    with pytest.raises(CryptoError, match="invalid"):
        TokenCipher("invalid").encrypt("secret", "alice")


def test_no_secrets_in_repr_or_errors():
    secret_key = key()
    plaintext = "very-secret-plaintext"
    cipher = TokenCipher(secret_key)
    assert secret_key not in repr(cipher)
    assert secret_key not in str(cipher)
    encrypted = cipher.encrypt(plaintext, "alice")
    with pytest.raises(CryptoError) as error:
        cipher.decrypt(encrypted, "bob")
    for value in (str(error.value), repr(error.value), repr(cipher), str(cipher)):
        assert secret_key not in value
        assert plaintext not in value
    with pytest.raises(CryptoError) as invalid:
        TokenCipher("invalid-key-material").encrypt(plaintext, "alice")
    assert "invalid-key-material" not in repr(invalid.value)


def test_state_hash():
    assert hash_state("state") == hashlib.sha256(b"state").hexdigest()
