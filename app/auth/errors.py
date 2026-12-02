class AuthError(Exception):
    status_code: int
    code: str
    message: str


class Unauthenticated(AuthError):
    status_code = 401
    code = "unauthenticated"
    message = "Sign in required."


class ProviderNotConnected(AuthError):
    status_code = 409
    code = "provider_not_connected"
    message = "Connect this provider first."


class ProviderReauthRequired(AuthError):
    status_code = 409
    code = "provider_reauth_required"
    message = "Reconnect this provider; its access was revoked or expired."


class ProviderRevocationPending(AuthError):
    status_code = 409
    code = "provider_revocation_pending"
    message = "Provider revocation is pending; retry disconnect before reconnecting."


class ProviderTransactionInvalidated(AuthError):
    status_code = 409
    code = "provider_transaction_invalidated"
    message = "The provider authorization was interrupted; start it again."


class ProviderDisconnectSuperseded(AuthError):
    status_code = 409
    code = "provider_disconnect_superseded"
    message = "The connection changed during disconnect; check its status and retry if needed."
