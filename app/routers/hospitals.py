"""FastAPI router for hospital profile management. Accessible to hospital accounts only."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.models import User
from app.schemas import (
    HospitalLocationUpdate,
    HospitalProfileCreate,
    HospitalProfileResponse,
)
from app.security.dependencies import get_request_db, require_hospital
from app.services import profile_service

router = APIRouter(prefix="/hospitals", tags=["Hospital Profile"])

_PROFILE_NOT_FOUND_DETAIL = "Hospital profile not found. Create it with PUT /hospitals/me."


@router.get(
    "/me",
    response_model=HospitalProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Get the logged-in hospital's profile",
)
def get_my_hospital_profile(
    current_user: User = Depends(require_hospital),
    db: Session = Depends(get_request_db),
) -> HospitalProfileResponse:
    hospital = profile_service.get_hospital_profile(db, user_id=current_user.id)
    if hospital is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_PROFILE_NOT_FOUND_DETAIL,
        )
    return HospitalProfileResponse.model_validate(hospital)


@router.put(
    "/me",
    response_model=HospitalProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Create or update the logged-in hospital's profile",
)
def upsert_my_hospital_profile(
    payload: HospitalProfileCreate,
    current_user: User = Depends(require_hospital),
    db: Session = Depends(get_request_db),
) -> HospitalProfileResponse:
    try:
        hospital, _created = profile_service.upsert_hospital_profile(
            db,
            user_id=current_user.id,
            data=payload,
        )
    except profile_service.ProfileConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return HospitalProfileResponse.model_validate(hospital)


@router.patch(
    "/me/location",
    response_model=HospitalProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Update the logged-in hospital's location",
)
def update_my_hospital_location(
    payload: HospitalLocationUpdate,
    current_user: User = Depends(require_hospital),
    db: Session = Depends(get_request_db),
) -> HospitalProfileResponse:
    hospital = profile_service.get_hospital_profile(db, user_id=current_user.id)
    if hospital is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_PROFILE_NOT_FOUND_DETAIL,
        )

    hospital = profile_service.update_hospital_location(
        db,
        hospital=hospital,
        data=payload,
    )
    return HospitalProfileResponse.model_validate(hospital)
