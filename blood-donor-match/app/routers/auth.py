"""FastAPI router for registration, login, session logout, and current-user profile."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import User, UserRole
from app.schemas import (
    LoginRequest,
    LoginUserSummary,
    LogoutResponse,
    RegisterRequest,
    TokenResponse,
    UserRead,
)
from app.security.dependencies import (
    AuthenticatedContext,
    get_current_active_user,
    get_current_auth_context,
    get_request_db,
    get_request_settings,
)
from app.security.rate_limit import LoginRateLimiter
from app.services.auth_service import (
    AccountLockedError,
    DuplicateAccountError,
    InactiveAccountError,
    InvalidCredentialsError,
    authenticate_user,
    register_public_user,
    revoke_auth_session,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _get_login_rate_limiter(
    request: Request,
    settings: Settings = Depends(get_request_settings),
) -> LoginRateLimiter:
    limiter: LoginRateLimiter | None = getattr(
        request.app.state,
        "login_rate_limiter",
        None,
    )
    if limiter is None:
        limiter = LoginRateLimiter(
            max_attempts=settings.login_rate_limit_attempts,
            window_seconds=settings.login_rate_limit_window_seconds,
        )
        request.app.state.login_rate_limiter = limiter
    return limiter


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new donor or hospital account",
)
def register(
    payload: RegisterRequest,
    db: Session = Depends(get_request_db),
) -> UserRead:
    try:
        user = register_public_user(db, payload=payload)
    except DuplicateAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return UserRead.model_validate(user)


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate with email and password to obtain a signed JWT",
)
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_request_db),
    settings: Settings = Depends(get_request_settings),
    rate_limiter: LoginRateLimiter = Depends(_get_login_rate_limiter),
) -> TokenResponse:
    client_host = request.client.host if request.client else "local"
    allowed, retry_after = rate_limiter.check_and_record(f"ip:{client_host}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please wait before trying again.",
            headers={"Retry-After": str(retry_after)},
        )

    try:
        user, issued = authenticate_user(db, payload=payload, settings=settings)
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except InactiveAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except AccountLockedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    return TokenResponse(
        access_token=issued.access_token,
        token_type="bearer",
        expires_in=issued.expires_in,
        user=LoginUserSummary(
            id=user.id,
            name=user.name,
            email=user.email,
            role=UserRole(user.role),
        ),
    )


@router.post(
    "/logout",
    response_model=LogoutResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke the current authenticated JWT session",
)
def logout(
    context: AuthenticatedContext = Depends(get_current_auth_context),
    db: Session = Depends(get_request_db),
) -> LogoutResponse:
    revoke_auth_session(db, auth_session=context.auth_session)
    return LogoutResponse(message="Successfully logged out.")


@router.get(
    "/me",
    response_model=UserRead,
    status_code=status.HTTP_200_OK,
    summary="Get the currently authenticated user's account profile",
)
def get_me(
    current_user: User = Depends(get_current_active_user),
) -> UserRead:
    return UserRead.model_validate(current_user)
