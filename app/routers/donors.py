"""FastAPI router for donor profile management. Accessible to donor accounts only."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.models import User
from app.schemas import (
    DonorAvailabilityUpdate,
    DonorEligibilityResponse,
    DonorInboxItem,
    DonorProfileCreate,
    DonorProfileResponse,
)
from app.security.dependencies import get_request_db, require_donor
from app.services import profile_service, request_service
from app.services.eligibility import ELIGIBILITY_DISCLAIMER

router = APIRouter(prefix="/donors", tags=["Donor Profile"])

_PROFILE_NOT_FOUND_DETAIL = "Donor profile not found. Create it with PUT /donors/me."


@router.get(
    "/me",
    response_model=DonorProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Get the authenticated donor's profile",
)
def get_my_donor_profile(
    current_user: User = Depends(require_donor),
    db: Session = Depends(get_request_db),
) -> DonorProfileResponse:
    profile = profile_service.get_donor_profile(db, user_id=current_user.id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_PROFILE_NOT_FOUND_DETAIL,
        )
    return DonorProfileResponse.model_validate(profile)


@router.put(
    "/me",
    response_model=DonorProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Create or replace the authenticated donor's profile",
)
def upsert_my_donor_profile(
    payload: DonorProfileCreate,
    current_user: User = Depends(require_donor),
    db: Session = Depends(get_request_db),
) -> DonorProfileResponse:
    try:
        profile, _created = profile_service.upsert_donor_profile(
            db,
            user_id=current_user.id,
            data=payload,
        )
    except profile_service.ProfileConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return DonorProfileResponse.model_validate(profile)


@router.get(
    "/me/eligibility",
    response_model=DonorEligibilityResponse,
    status_code=status.HTTP_200_OK,
    summary="Preliminary donor eligibility with reasons (not medical clearance)",
)
def get_my_donor_eligibility(
    current_user: User = Depends(require_donor),
    db: Session = Depends(get_request_db),
) -> DonorEligibilityResponse:
    profile = profile_service.get_donor_profile(db, user_id=current_user.id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_PROFILE_NOT_FOUND_DETAIL,
        )

    today: date = date.today()
    result = profile_service.evaluate_donor_eligibility(profile, today=today)
    return DonorEligibilityResponse(
        eligible=result.eligible,
        checked_on=today,
        available=profile.available,
        reasons=list(result.reasons),
        next_eligible_date=result.next_eligible_date,
        disclaimer=ELIGIBILITY_DISCLAIMER,
    )


@router.patch(
    "/me/availability",
    response_model=DonorProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Enable or disable the authenticated donor's availability",
)
def update_my_donor_availability(
    payload: DonorAvailabilityUpdate,
    current_user: User = Depends(require_donor),
    db: Session = Depends(get_request_db),
) -> DonorProfileResponse:
    profile = profile_service.get_donor_profile(db, user_id=current_user.id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_PROFILE_NOT_FOUND_DETAIL,
        )

    profile = profile_service.set_donor_availability(
        db,
        profile=profile,
        available=payload.available,
    )
    return DonorProfileResponse.model_validate(profile)


@router.get(
    "/me/inbox",
    response_model=list[DonorInboxItem],
    status_code=status.HTTP_200_OK,
    summary="List urgent blood requests matched to the authenticated donor",
)
def get_my_donor_inbox(
    current_user: User = Depends(require_donor),
    db: Session = Depends(get_request_db),
) -> list[DonorInboxItem]:
    try:
        return request_service.list_donor_inbox(db, user_id=current_user.id)
    except request_service.ProfileMissingError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

