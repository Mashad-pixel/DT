"""Routes for recurring blood need plans and proof-of-need uploads.

Hospitals create recurring plans and upload proof of need. Administrators review proof.
Plan sessions are created ahead of each date by the materialize endpoints, which the app also
calls whenever a plan is listed.
"""

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import BloodRequest, Hospital, RecurringNeedPlan, User, UserRole
from app.schemas import ProofReviewRequest, RecurringPlanCreate, RecurringPlanUpdate
from app.security.dependencies import (
    get_current_active_user,
    get_request_db,
    get_request_settings,
    require_roles,
)
from app.services import planning
from app.services.planning import PlanError, ProofError
from app.services.schedule import to_utc

router = APIRouter(prefix="/api/needs", tags=["Recurring Needs and Proof of Need"])

require_hospital_user = require_roles(UserRole.HOSPITAL)
require_admin_user = require_roles(UserRole.ADMIN)


def _load_request(db: Session, request_id: int) -> BloodRequest:
    req = db.get(BloodRequest, request_id)
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found.")
    return req


def _can_access_request(db: Session, req: BloodRequest, user: User) -> bool:
    if user.role == UserRole.ADMIN.value or req.requester_user_id == user.id:
        return True
    hospital = db.get(Hospital, req.hospital_id)
    return hospital is not None and hospital.user_id == user.id


def _own_hospital(db: Session, user: User) -> Hospital:
    hospital = db.scalar(select(Hospital).where(Hospital.user_id == user.id))
    if hospital is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Hospital profile not found. Complete your hospital profile first.",
        )
    return hospital


def _proof_summary(req: BloodRequest) -> dict[str, object]:
    return {
        "request_id": req.id,
        "proof_status": req.proof_status,
        "proof_file_name": req.proof_file_name,
        "proof_uploaded_at": to_utc(req.proof_uploaded_at).isoformat()
        if req.proof_uploaded_at
        else None,
        "proof_review_note": req.proof_review_note,
    }


# --- Proof of need -----------------------------------------------------------------------------


@router.post("/requests/{request_id}/proof", status_code=status.HTTP_201_CREATED)
def upload_proof_of_need(
    request_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
    settings: Settings = Depends(get_request_settings),
) -> dict[str, object]:
    req = _load_request(db, request_id)
    if not _can_access_request(db, req, current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not your request.")
    content = file.file.read(settings.proof_max_bytes + 1)
    try:
        planning.save_proof(
            db,
            req,
            content=content,
            filename=file.filename,
            content_type=file.content_type,
            storage_dir=settings.proof_storage_dir,
            max_bytes=settings.proof_max_bytes,
        )
    except ProofError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.commit()
    db.refresh(req)
    return _proof_summary(req)


@router.get("/requests/{request_id}/proof")
def download_proof_of_need(
    request_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_request_db),
    settings: Settings = Depends(get_request_settings),
) -> FileResponse:
    req = _load_request(db, request_id)
    if not _can_access_request(db, req, current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not your request.")
    try:
        path = planning.proof_file_path(req, settings.proof_storage_dir)
    except ProofError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proof file is missing.")
    return FileResponse(
        path,
        media_type=req.proof_content_type or "application/octet-stream",
        filename=req.proof_file_name or "proof",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/admin/proofs")
def list_proofs_for_review(
    proof_status: Literal["submitted", "verified", "rejected", "none"] = "submitted",
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_request_db),
) -> list[dict[str, object]]:
    rows = db.scalars(
        select(BloodRequest)
        .where(BloodRequest.proof_status == proof_status)
        .order_by(BloodRequest.proof_uploaded_at.desc(), BloodRequest.id.desc())
        .limit(200)
    ).all()
    items: list[dict[str, object]] = []
    for req in rows:
        hospital = db.get(Hospital, req.hospital_id)
        items.append(
            {
                **_proof_summary(req),
                "request_code": req.request_code or f"REQ-{req.id:04d}",
                "hospital_name": hospital.name if hospital else None,
                "blood_group": req.blood_group,
                "units_needed": req.units_needed,
                "request_status": req.status,
                "tracking_stage": req.tracking_stage,
            }
        )
    return items


@router.post("/admin/requests/{request_id}/proof-review")
def review_proof_of_need(
    request_id: int,
    payload: ProofReviewRequest,
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    req = _load_request(db, request_id)
    try:
        planning.review_proof(db, req, decision=payload.decision, note=payload.note)
    except ProofError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    db.commit()
    db.refresh(req)
    return {
        **_proof_summary(req),
        "request_status": req.status,
        "tracking_stage": req.tracking_stage,
    }


# --- Recurring plans ---------------------------------------------------------------------------


def _load_plan(db: Session, hospital: Hospital, plan_id: int) -> RecurringNeedPlan:
    plan = db.get(RecurringNeedPlan, plan_id)
    if plan is None or plan.hospital_id != hospital.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found.")
    return plan


@router.post("/plans", status_code=status.HTTP_201_CREATED)
def create_recurring_plan(
    payload: RecurringPlanCreate,
    current_user: User = Depends(require_hospital_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    hospital = _own_hospital(db, current_user)
    try:
        total = planning.count_sessions(
            start_date=payload.start_date,
            frequency_days=payload.frequency_days,
            total_sessions=payload.total_sessions,
            end_date=payload.end_date,
        )
    except PlanError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    last_session_day = payload.start_date + timedelta(days=(total - 1) * payload.frequency_days)
    plan = RecurringNeedPlan(
        hospital_id=hospital.id,
        requester_user_id=current_user.id,
        patient_name=payload.patient_name,
        blood_group=payload.blood_group.value,
        units_per_session=payload.units_per_session,
        frequency_days=payload.frequency_days,
        total_sessions=total,
        sessions_created=0,
        session_time=payload.session_time,
        start_date=payload.start_date,
        end_date=last_session_day,
        source_preference=payload.source_preference.value,
        urgency=payload.urgency.value,
        radius_km=payload.radius_km,
        latitude=payload.latitude if payload.latitude is not None else hospital.latitude,
        longitude=payload.longitude if payload.longitude is not None else hospital.longitude,
        contact_phone=payload.contact_phone,
        notes=payload.notes,
    )
    db.add(plan)
    db.flush()
    planning.materialize_due_sessions(db, plan)
    db.commit()
    db.refresh(plan)
    return planning.serialize_plan(db, plan, hospital.name)


@router.get("/plans")
def list_recurring_plans(
    current_user: User = Depends(require_hospital_user),
    db: Session = Depends(get_request_db),
) -> list[dict[str, object]]:
    hospital = _own_hospital(db, current_user)
    plans = db.scalars(
        select(RecurringNeedPlan)
        .where(RecurringNeedPlan.hospital_id == hospital.id)
        .order_by(RecurringNeedPlan.id.desc())
    ).all()
    for plan in plans:
        planning.materialize_due_sessions(db, plan)
    db.commit()
    return [planning.serialize_plan(db, plan, hospital.name) for plan in plans]


@router.patch("/plans/{plan_id}")
def update_recurring_plan(
    plan_id: int,
    payload: RecurringPlanUpdate,
    current_user: User = Depends(require_hospital_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    hospital = _own_hospital(db, current_user)
    plan = _load_plan(db, hospital, plan_id)
    try:
        planning.set_plan_status(db, plan, payload.status)
    except PlanError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    planning.materialize_due_sessions(db, plan)
    db.commit()
    db.refresh(plan)
    return planning.serialize_plan(db, plan, hospital.name)


@router.post("/plans/{plan_id}/materialize")
def materialize_recurring_plan(
    plan_id: int,
    current_user: User = Depends(require_hospital_user),
    db: Session = Depends(get_request_db),
) -> dict[str, object]:
    hospital = _own_hospital(db, current_user)
    plan = _load_plan(db, hospital, plan_id)
    created = planning.materialize_due_sessions(db, plan)
    db.commit()
    db.refresh(plan)
    return {
        "sessions_created_now": len(created),
        **planning.serialize_plan(db, plan, hospital.name),
    }


@router.post("/admin/materialize-all")
def materialize_all_plans(
    _admin: User = Depends(require_admin_user),
    db: Session = Depends(get_request_db),
) -> dict[str, int]:
    """For a scheduler (for example Render cron): create sessions that are due within the lead window."""
    return {"sessions_created_now": planning.materialize_all_active(db)}
