"""JWT access token creation and strict validation using python-jose (HS256)."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import uuid

from jose import ExpiredSignatureError, JWTError, jwt
from jose.exceptions import JWTClaimsError

from app.config import Settings

EXPECTED_TOKEN_TYPE = "access"
MAX_TOKEN_LENGTH = 4096


class TokenValidationError(Exception):
    """Raised when a JWT is malformed, tampered, expired, or missing required claims."""


@dataclass(frozen=True)
class IssuedAccessToken:
    """Newly signed access token metadata."""

    access_token: str
    jti: str
    issued_at: datetime
    expires_at: datetime
    expires_in: int


@dataclass(frozen=True)
class DecodedAccessToken:
    """Verified claims extracted from a valid access token."""

    user_id: int
    jti: str
    issued_at: datetime
    expires_at: datetime
    token_type: str


def create_access_token(
    *,
    user_id: int,
    settings: Settings,
    now: datetime | None = None,
) -> IssuedAccessToken:
    """Generate a signed HS256 JWT access token with a unique JTI."""
    if user_id <= 0:
        raise ValueError("user_id must be a positive integer.")
    if settings.jwt_algorithm != "HS256":
        raise ValueError("Unsupported JWT signing algorithm.")

    issued_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(
        microsecond=0
    )
    expires_in = settings.access_token_expire_minutes * 60
    expires_at = issued_at + timedelta(seconds=expires_in)
    jti = uuid.uuid4().hex

    claims = {
        "sub": str(user_id),
        "exp": int(expires_at.timestamp()),
        "iat": int(issued_at.timestamp()),
        "jti": jti,
        "type": EXPECTED_TOKEN_TYPE,
    }

    encoded = jwt.encode(
        claims,
        settings.secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return IssuedAccessToken(
        access_token=encoded,
        jti=jti,
        issued_at=issued_at,
        expires_at=expires_at,
        expires_in=expires_in,
    )


def decode_access_token(
    token: str,
    *,
    settings: Settings,
) -> DecodedAccessToken:
    """Verify JWT signature, header algorithm, expiration, and required claims."""
    if (
        not isinstance(token, str)
        or not token
        or len(token) > MAX_TOKEN_LENGTH
        or token.count(".") != 2
    ):
        raise TokenValidationError("Malformed authentication token.")

    try:
        header = jwt.get_unverified_header(token)
    except JWTError as exc:
        raise TokenValidationError("Malformed authentication token header.") from exc

    if header.get("alg") != settings.jwt_algorithm:
        raise TokenValidationError("Invalid token signing algorithm.")

    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
            options={
                "verify_signature": True,
                "verify_exp": True,
                "verify_iat": True,
                "require_sub": True,
                "require_exp": True,
                "require_iat": True,
                "require_jti": True,
            },
        )
    except ExpiredSignatureError as exc:
        raise TokenValidationError("Authentication token has expired.") from exc
    except (JWTClaimsError, JWTError) as exc:
        raise TokenValidationError("Invalid authentication token.") from exc

    raw_sub = payload.get("sub")
    raw_jti = payload.get("jti")
    raw_exp = payload.get("exp")
    raw_iat = payload.get("iat")
    raw_type = payload.get("type")

    if raw_type != EXPECTED_TOKEN_TYPE:
        raise TokenValidationError("Invalid token type.")
    if not isinstance(raw_sub, str) or not raw_sub.isdigit():
        raise TokenValidationError("Invalid subject claim.")
    user_id = int(raw_sub)
    if user_id <= 0:
        raise TokenValidationError("Invalid subject identifier.")

    if not isinstance(raw_jti, str) or not raw_jti.strip() or len(raw_jti) > 64:
        raise TokenValidationError("Invalid token JTI claim.")

    if (
        isinstance(raw_exp, bool)
        or not isinstance(raw_exp, int)
        or isinstance(raw_iat, bool)
        or not isinstance(raw_iat, int)
        or raw_exp <= raw_iat
    ):
        raise TokenValidationError("Invalid token timestamp claims.")

    return DecodedAccessToken(
        user_id=user_id,
        jti=raw_jti,
        issued_at=datetime.fromtimestamp(raw_iat, tz=timezone.utc),
        expires_at=datetime.fromtimestamp(raw_exp, tz=timezone.utc),
        token_type=raw_type,
    )
