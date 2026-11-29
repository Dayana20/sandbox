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
