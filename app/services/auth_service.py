"""Core authentication and session business logic (free of FastAPI imports)."""

from datetime import datetime, timedelta, timezone
import logging
import secrets

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import AuthSession, User, UserRole
from app.schemas import (
    LoginRequest,
    RegisterRequest,
    normalize_email_address,
    normalize_full_name,
    normalize_phone_number,
)
from app.security.jwt import IssuedAccessToken, create_access_token
from app.security.passwords import (
    hash_password,
    validate_password_strength,
    verify_dummy_password,
    verify_password,
)

logger = logging.getLogger(__name__)

GENERIC_LOGIN_FAILURE_MESSAGE = "Invalid email or password."


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class AuthServiceError(Exception):
    """Base domain error for authentication operations."""


class DuplicateAccountError(AuthServiceError):
    """Raised when an email address or phone number is already registered."""


class InvalidCredentialsError(AuthServiceError):
    """Raised when login credentials cannot be verified."""


class InactiveAccountError(AuthServiceError):
    """Raised when an inactive account attempts authentication."""


class AccountLockedError(AuthServiceError):
    """Raised when a temporarily locked account attempts authentication."""


def _insert_user_account(
    db: Session,
    *,
    name: str,
    email: str,
    phone: str,
    password: str,
    role: UserRole,
) -> User:
    """Validate uniqueness, hash password with Argon2, and persist a new User."""
    existing_email = db.scalar(select(User.id).where(User.email == email))
    if existing_email is not None:
        raise DuplicateAccountError("An account with this email address already exists.")

    existing_phone = db.scalar(select(User.id).where(User.phone == phone))
    if existing_phone is not None:
        raise DuplicateAccountError("An account with this phone number already exists.")

    password_digest = hash_password(password)

    new_user = User(
        name=name,
        email=email,
        phone=phone,
        password_hash=password_digest,
        role=role.value,
        is_active=True,
        failed_login_attempts=0,
        locked_until=None,
        last_login_at=None,
    )
    db.add(new_user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateAccountError(
            "An account with the provided email address or phone number already exists."
        ) from exc

    db.refresh(new_user)
    logger.info("Registered new %s account (user_id=%s)", new_user.role, new_user.id)
    return new_user


def register_public_user(db: Session, *, payload: RegisterRequest) -> User:
    """Register a public donor or hospital user account."""
    if payload.role.value not in (UserRole.DONOR.value, UserRole.HOSPITAL.value):
        raise ValueError("Public registration only supports donor and hospital accounts.")

    return _insert_user_account(
        db,
        name=payload.name,
        email=payload.email,
        phone=payload.phone,
        password=payload.password,
        role=UserRole(payload.role.value),
    )


def create_admin_user(
    db: Session,
    *,
    name: str,
    email: str,
    phone: str,
    password: str,
    confirm_password: str,
) -> User:
    """Create an administrator account strictly from the local administrative CLI."""
    normalized_name = normalize_full_name(name)
    normalized_email = normalize_email_address(email)
    normalized_phone = normalize_phone_number(phone)
    validate_password_strength(password)
    if not secrets.compare_digest(password, confirm_password):
        raise ValueError("Password and confirmation password do not match.")

    return _insert_user_account(
        db,
        name=normalized_name,
        email=normalized_email,
        phone=normalized_phone,
        password=password,
        role=UserRole.ADMIN,
    )


def authenticate_user(
    db: Session,
    *,
    payload: LoginRequest,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[User, IssuedAccessToken]:
    """Authenticate credentials, manage SQLite lockout counters, and create an AuthSession."""
    current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)

    user = db.scalar(select(User).where(User.email == payload.email))
    if user is None:
        verify_dummy_password()
        raise InvalidCredentialsError(GENERIC_LOGIN_FAILURE_MESSAGE)

    # Clear expired lockouts automatically so accounts are never permanently locked
    if user.locked_until is not None and _ensure_utc(user.locked_until) <= current_time:
        user.locked_until = None
        user.failed_login_attempts = 0

    password_valid = verify_password(payload.password, user.password_hash)
    if not password_valid:
        user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
        if user.failed_login_attempts >= settings.max_failed_login_attempts:
            if user.locked_until is None or _ensure_utc(user.locked_until) <= current_time:
                user.locked_until = current_time + timedelta(
                    minutes=settings.account_lockout_minutes
                )
                logger.warning(
                    "Account temporarily locked after repeated failed logins (user_id=%s)",
                    user.id,
                )
        db.commit()
        raise InvalidCredentialsError(GENERIC_LOGIN_FAILURE_MESSAGE)

    if not user.is_active:
        raise InactiveAccountError("Account is inactive.")

    if user.locked_until is not None and _ensure_utc(user.locked_until) > current_time:
        raise AccountLockedError(
            "Account is temporarily locked due to repeated failed login attempts. "
            "Please try again later."
        )

    issued_token = create_access_token(
        user_id=user.id,
        settings=settings,
        now=current_time,
    )

    session_record = AuthSession(
        user_id=user.id,
        token_jti=issued_token.jti,
        created_at=issued_token.issued_at,
        expires_at=issued_token.expires_at,
        revoked_at=None,
    )
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = current_time

    db.add(session_record)
    db.commit()
    db.refresh(user)

    logger.info("Authenticated session created (user_id=%s)", user.id)
    return user, issued_token


def revoke_auth_session(
    db: Session,
    *,
    auth_session: AuthSession,
    now: datetime | None = None,
) -> None:
    """Mark the current authentication session as revoked in SQLite."""
    current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    auth_session.revoked_at = current_time
    db.commit()
    logger.info(
        "Revoked authentication session (session_id=%s, user_id=%s)",
        auth_session.id,
        auth_session.user_id,
    )
