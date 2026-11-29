"""Security, password hashing, JWT management, rate limiting, and RBAC dependencies."""

from app.security.dependencies import (
    AuthenticatedContext,
    ensure_same_user_or_admin,
    ensure_utc,
    get_current_active_user,
    get_current_auth_context,
    get_current_user,
    get_request_db,
    get_request_settings,
    require_admin,
    require_donor,
    require_hospital,
    require_roles,
)
from app.security.jwt import (
    DecodedAccessToken,
    IssuedAccessToken,
    TokenValidationError,
    create_access_token,
    decode_access_token,
)
from app.security.passwords import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    hash_password,
    validate_password_strength,
    verify_dummy_password,
    verify_password,
)
from app.security.rate_limit import LoginRateLimiter

__all__ = [
    "AuthenticatedContext",
    "DecodedAccessToken",
    "IssuedAccessToken",
    "LoginRateLimiter",
    "MAX_PASSWORD_LENGTH",
    "MIN_PASSWORD_LENGTH",
    "TokenValidationError",
    "create_access_token",
    "decode_access_token",
    "ensure_same_user_or_admin",
    "ensure_utc",
    "get_current_active_user",
    "get_current_auth_context",
    "get_current_user",
    "get_request_db",
    "get_request_settings",
    "hash_password",
    "require_admin",
    "require_donor",
    "require_hospital",
    "require_roles",
    "validate_password_strength",
    "verify_dummy_password",
    "verify_password",
]
