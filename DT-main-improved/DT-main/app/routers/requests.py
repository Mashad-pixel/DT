"""FastAPI router for hospital urgent blood requests and donor accept/decline responses."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.models import User
from app.schemas import (
    BloodRequestCreate,
    BloodRequestSummary,
    BloodRequestUpdate,
    DonorRespondRequest,
    DonorRespondResult,
    RequestMatchesResponse,
)
from app.security.dependencies import get_request_db, require_donor, require_hospital
from app.services import request_service

router = APIRouter(prefix="/requests", tags=["Urgent Blood Requests"])


@router.post(
    "",
    response_model=BloodRequestSummary,
    status_code=status.HTTP_201_CREATED,
    summary="Post an urgent blood request and notify compatible eligible nearby donors",
)
def create_blood_request(
    payload: BloodRequestCreate,
    current_user: User = Depends(require_hospital),
    db: Session = Depends(get_request_db),
) -> BloodRequestSummary:
    try:
        return request_service.create_urgent_request(
            db,
            user_id=current_user.id,
            data=payload,
        )
    except request_service.ProfileMissingError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get(
    "",
    response_model=list[BloodRequestSummary],
    status_code=status.HTTP_200_OK,
    summary="List all blood requests created by the authenticated hospital",
)
def list_my_hospital_requests(
    current_user: User = Depends(require_hospital),
    db: Session = Depends(get_request_db),
) -> list[BloodRequestSummary]:
    try:
        return request_service.list_hospital_requests(db, user_id=current_user.id)
    except request_service.ProfileMissingError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get(
    "/{request_id}/matches",
    response_model=RequestMatchesResponse,
    status_code=status.HTTP_200_OK,
    summary="View matched donors and response statuses for a hospital blood request",
)
def get_blood_request_matches(
    request_id: int,
    current_user: User = Depends(require_hospital),
    db: Session = Depends(get_request_db),
) -> RequestMatchesResponse:
    try:
        return request_service.get_hospital_request_matches(
            db,
            user_id=current_user.id,
            request_id=request_id,
        )
    except request_service.ProfileMissingError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except request_service.RequestNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except request_service.RequestForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.patch(
    "/{request_id}",
    response_model=BloodRequestSummary,
    status_code=status.HTTP_200_OK,
    summary="Update units fulfilled or close a hospital blood request",
)
def patch_blood_request(
    request_id: int,
    payload: BloodRequestUpdate,
    current_user: User = Depends(require_hospital),
    db: Session = Depends(get_request_db),
) -> BloodRequestSummary:
    try:
        return request_service.update_hospital_request(
            db,
            user_id=current_user.id,
            request_id=request_id,
            data=payload,
        )
    except request_service.ProfileMissingError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except request_service.RequestNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except request_service.RequestForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.post(
    "/{request_id}/respond",
    response_model=DonorRespondResult,
    status_code=status.HTTP_200_OK,
    summary="Accept, decline, or cancel a matched urgent blood request",
)
def respond_to_request(
    request_id: int,
    payload: DonorRespondRequest,
    current_user: User = Depends(require_donor),
    db: Session = Depends(get_request_db),
) -> DonorRespondResult:
    try:
        return request_service.respond_to_blood_request(
            db,
            user_id=current_user.id,
            request_id=request_id,
            action=payload.action,
        )
    except request_service.ProfileMissingError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except request_service.RequestNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except request_service.RequestConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
