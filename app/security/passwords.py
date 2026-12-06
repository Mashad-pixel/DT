"""Secure Argon2 password hashing, verification, and strength enforcement via Passlib."""

import re
import secrets

from passlib.context import CryptContext
from passlib.exc import UnknownHashError

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 128

_LOWERCASE_RE = re.compile(r"[a-z]")
_UPPERCASE_RE = re.compile(r"[A-Z]")
_DIGIT_RE = re.compile(r"[0-9]")
_SPECIAL_RE = re.compile(r"[^A-Za-z0-9\s]")

_pwd_context = CryptContext(
    schemes=["argon2"],
    deprecated="auto",
)

# Precomputed dummy hash used during unknown-email login attempts to mitigate timing attacks
_DUMMY_ARGON2_HASH: str = _pwd_context.hash("DummyTimingEqualizer!94827")


def validate_password_strength(password: str) -> None:
    """Validate password length and complexity without ever echoing the password."""
    if not isinstance(password, str):
        raise ValueError("Password must be a valid string.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
        )
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(
            f"Password must not exceed {MAX_PASSWORD_LENGTH} characters."
        )
    if not password.strip():
        raise ValueError("Password cannot consist solely of whitespace.")
    if not _LOWERCASE_RE.search(password):
        raise ValueError("Password must contain at least one lowercase letter.")
    if not _UPPERCASE_RE.search(password):
        raise ValueError("Password must contain at least one uppercase letter.")
    if not _DIGIT_RE.search(password):
        raise ValueError("Password must contain at least one digit.")
    if not _SPECIAL_RE.search(password):
        raise ValueError("Password must contain at least one special character.")


def hash_password(password: str) -> str:
    """Validate and hash a plain-text password using Argon2id."""
    validate_password_strength(password)
    return _pwd_context.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plain-text password against a stored Passlib Argon2 hash."""
    if (
        not isinstance(plain_password, str)
        or not plain_password
        or len(plain_password) > MAX_PASSWORD_LENGTH
        or not isinstance(password_hash, str)
        or not password_hash
    ):
        return False

    try:
        return bool(_pwd_context.verify(plain_password, password_hash))
    except (UnknownHashError, ValueError, TypeError):
        return False


def verify_dummy_password() -> None:
    """Perform a constant-work dummy Argon2 verification when an email is not found."""
    _pwd_context.verify("DummyAttemptCandidate!00000", _DUMMY_ARGON2_HASH)


def unusable_password_hash() -> str:
    """Return an Argon2 hash of a random secret that nobody knows, for accounts that must not sign in."""
    return _pwd_context.hash(secrets.token_urlsafe(48))
