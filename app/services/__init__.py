"""Domain services package (free of FastAPI imports)."""

from app.services.auth_service import (
    AccountLockedError,
    AuthServiceError,
    DuplicateAccountError,
    InactiveAccountError,
    InvalidCredentialsError,
    authenticate_user,
    create_admin_user,
    register_public_user,
    revoke_auth_session,
)

__all__ = [
    "AccountLockedError",
    "AuthServiceError",
    "DuplicateAccountError",
    "InactiveAccountError",
    "InvalidCredentialsError",
    "authenticate_user",
    "create_admin_user",
    "register_public_user",
    "revoke_auth_session",
]
