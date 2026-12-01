"""Reusable FastAPI authentication and role-based authorization dependencies."""

from collections.abc import Callable, Generator
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import SessionLocal
from app.models import AuthSession, User, UserRole
from app.security.jwt import TokenValidationError, decode_access_token

_bearer_scheme = HTTPBearer(auto_error=False)

_UNAUTHORIZED_HEADERS = {"WWW-Authenticate": "Bearer"}
_SPOOFING_HEADERS: tuple[str, ...] = (
    "x-user-id",
    "x-impersonate-user",
    "x-authenticated-user",
    "x-role",
)


def ensure_utc(value: datetime) -> datetime:
    """Normalize naive SQLite timestamps or aware datetimes to UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def get_request_db(request: Request) -> Generator[Session, None, None]:
    """Provide a request-scoped SQLAlchemy session bound to the active app instance."""
    session_factory = getattr(request.app.state, "session_factory", SessionLocal)
    db: Session = session_factory()
    try:
        yield db
    finally:
        db.close()


def get_request_settings(request: Request) -> Settings:
    """Return Settings attached to the active FastAPI application instance."""
    return getattr(request.app.state, "settings", None) or get_settings()


@dataclass
class AuthenticatedContext:
    """Verified authenticated user and active database session record."""

    user: User
    auth_session: AuthSession


def _reject_identity_spoofing_parameters(request: Request, verified_user: User) -> None:
    """Reject client attempts to spoof user identity or role via headers or query params."""
    for header_name in _SPOOFING_HEADERS:
        if header_name in request.headers:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Client-supplied identity or role override headers are forbidden.",
            )

    query_user_id = request.query_params.get("user_id")
    if query_user_id is not None and verified_user.role != UserRole.ADMIN.value:
        if not query_user_id.isdigit() or int(query_user_id) != verified_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-user identity spoofing is not permitted.",
            )


def get_current_auth_context(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_request_db),
    settings: Settings = Depends(get_request_settings),
) -> AuthenticatedContext:
    """Validate Bearer JWT, database AuthSession state, and account status."""
    raw_auth_header = request.headers.get("Authorization")
    if credentials is None or not raw_auth_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers=_UNAUTHORIZED_HEADERS,
        )

    parts = raw_auth_header.strip().split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format.",
            headers=_UNAUTHORIZED_HEADERS,
        )

    try:
        decoded = decode_access_token(credentials.credentials, settings=settings)
    except TokenValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers=_UNAUTHORIZED_HEADERS,
        ) from exc

    now = datetime.now(timezone.utc)

    auth_session = db.scalar(
        select(AuthSession).where(
            AuthSession.token_jti == decoded.jti,
            AuthSession.user_id == decoded.user_id,
        )
    )
    if auth_session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication session is invalid.",
            headers=_UNAUTHORIZED_HEADERS,
        )

    if auth_session.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication session has been revoked.",
            headers=_UNAUTHORIZED_HEADERS,
        )

    if ensure_utc(auth_session.expires_at) <= now:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication session has expired.",
            headers=_UNAUTHORIZED_HEADERS,
        )

    user = db.get(User, decoded.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user no longer exists.",
            headers=_UNAUTHORIZED_HEADERS,
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is inactive.",
            headers=_UNAUTHORIZED_HEADERS,
        )

    if user.locked_until is not None and ensure_utc(user.locked_until) > now:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is temporarily locked.",
        )

    _reject_identity_spoofing_parameters(request, user)
    return AuthenticatedContext(user=user, auth_session=auth_session)


def get_optional_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_request_db),
    settings: Settings = Depends(get_request_settings),
) -> User | None:
    """Return a validated user when a Bearer token is present, otherwise None."""
    if credentials is None and not request.headers.get("Authorization"):
        return None
    return get_current_auth_context(
        request=request,
        credentials=credentials,
        db=db,
        settings=settings,
    ).user


def get_current_user(
    context: AuthenticatedContext = Depends(get_current_auth_context),
) -> User:
    """Return the verified authenticated User from the current request."""
    return context.user


def get_current_active_user(
    current_user: User = Depends(get_current_user),
) -> User:
    """Return the verified active User (explicit guard for downstream routers)."""
    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive.",
        )
    return current_user


def require_roles(*allowed_roles: UserRole | str) -> Callable[..., User]:
    """Create a FastAPI dependency restricting endpoint access to specified roles."""
    normalized_roles = frozenset(
        role.value if isinstance(role, UserRole) else str(role)
        for role in allowed_roles
    )
    if not normalized_roles:
        raise ValueError("require_roles() must specify at least one allowed role.")

    def _role_dependency(
        current_user: User = Depends(get_current_active_user),
    ) -> User:
        if current_user.role not in normalized_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions to access this resource.",
            )
        return current_user

    return _role_dependency


def ensure_same_user_or_admin(current_user: User, target_user_id: int) -> User:
    """Prevent horizontal privilege escalation across user-owned resources."""
    if current_user.role != UserRole.ADMIN.value and current_user.id != target_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access another user's resource.",
        )
    return current_user


require_donor = require_roles(UserRole.DONOR)
require_hospital = require_roles(UserRole.HOSPITAL)
require_admin = require_roles(UserRole.ADMIN)
