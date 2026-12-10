"""Recurring need plans and proof-of-need uploads.

Recurring plan: a hospital states how many units it needs per session, how often (every N
days), and for how long (a number of sessions or an end date). Each session becomes an ordinary
blood request shortly before its date (LEAD_DAYS ahead). Donors are only alerted at that point,
and each session is checked for donor eligibility on its own date.

Proof of need: a PDF, JPG or PNG (a prescription, referral letter or bill) is stored privately.
An administrator verifies or rejects it. Rejecting closes the request and tells the notified donors.
"""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    MAX_PLAN_SESSIONS,
    BloodRequest,
    DonorResponse,
    DonorResponseStatus,
    Hospital,
    PlanStatus,
    ProofStatus,
    RecurringNeedPlan,
    RequestStatus,
    SourcePreference,
    UserNotification,
)
from app.services.alerts import alert_compatible_donors
from app.services.schedule import combine_ist, ist_date, to_utc

LEAD_DAYS: int = 7
PROOF_TYPES: dict[str, tuple[str, bytes]] = {
    "application/pdf": ("pdf", b"%PDF-"),
    "image/jpeg": ("jpg", b"\xff\xd8\xff"),
    "image/png": ("png", b"\x89PNG\r\n\x1a\n"),
}


class PlanError(Exception):
    """Raised when a recurring plan cannot be created or changed."""


class ProofError(Exception):
    """Raised when a proof of need cannot be uploaded or reviewed."""


# --- Recurring plans -------------------------------------------------------------------------


def count_sessions(
    *,
    start_date: date,
    frequency_days: int,
    total_sessions: int | None,
    end_date: date | None,
) -> int:
    """Number of sessions the plan will run, capped at MAX_PLAN_SESSIONS."""
    counts: list[int] = []
    if total_sessions is not None:
        counts.append(total_sessions)
    if end_date is not None:
        if end_date < start_date:
            raise PlanError("End date cannot be before the start date.")
        counts.append((end_date - start_date).days // frequency_days + 1)
    if not counts:
        raise PlanError("Give either a number of sessions or an end date.")
    total = min(counts)
    if total < 1:
        raise PlanError("The plan must have at least one session.")
    return min(total, MAX_PLAN_SESSIONS)


def session_start_utc(plan: RecurringNeedPlan, index: int) -> datetime:
    """UTC instant at which session `index` (0-based) is needed."""
    day = plan.start_date + timedelta(days=index * plan.frequency_days)
    return combine_ist(day, plan.session_time)


def _create_session_request(
    db: Session, plan: RecurringNeedPlan, index: int, starts_at: datetime
) -> BloodRequest:
    hospital = db.get(Hospital, plan.hospital_id)
    hosp_label = hospital.name if hospital else "Hospital"
    patient = plan.patient_name or "Patient"
    needed_on = ist_date(starts_at).strftime("%d %b %Y")
    routed_to_bank = plan.source_preference == SourcePreference.BANK.value
    summary = (
        f"Scheduled session {index + 1} of {plan.total_sessions} for {patient}. "
        f"{plan.units_per_session} pack(s) of {plan.blood_group} needed on {needed_on}."
    )

    req = BloodRequest(
        hospital_id=plan.hospital_id,
        requester_user_id=plan.requester_user_id,
        request_code=f"PLAN-{plan.id}-{index + 1:02d}",
        patient_name=plan.patient_name,
        blood_group=plan.blood_group,
        units_needed=plan.units_per_session,
        units_fulfilled=0,
        urgency=plan.urgency,
        radius_km=plan.radius_km,
        latitude=plan.latitude,
        longitude=plan.longitude,
        status=RequestStatus.OPEN.value,
        hospital_name_manual=hosp_label,
        hospital_address=hospital.address if hospital else None,
        contact_phone=plan.contact_phone or (hospital.contact_phone if hospital else None),
        emergency_description=summary,
        message_text=summary[:500],
        required_at=starts_at,
        tracking_stage="Routed to Blood Bank" if routed_to_bank else "Finding Donors",
        source_preference=plan.source_preference,
        plan_id=plan.id,
        plan_session_number=index + 1,
    )
    db.add(req)
    db.flush()

    if not routed_to_bank:
        reference = max(ist_date(datetime.now(timezone.utc)), ist_date(starts_at))
        alert_compatible_donors(
            db,
            request_id=req.id,
            blood_group=plan.blood_group,
            units_needed=plan.units_per_session,
            latitude=plan.latitude,
            longitude=plan.longitude,
            reference_date=reference,
            hospital_label=hosp_label,
            patient_label=patient,
            title_prefix="Scheduled",
            exclude_user_id=plan.requester_user_id,
        )
    return req


def materialize_due_sessions(
    db: Session, plan: RecurringNeedPlan, *, now: datetime | None = None
) -> list[BloodRequest]:
    """Create requests for every session due within LEAD_DAYS. Caller commits."""
    if plan.status != PlanStatus.ACTIVE.value:
        return []
    moment = to_utc(now or datetime.now(timezone.utc))
    horizon = moment + timedelta(days=LEAD_DAYS)
    created: list[BloodRequest] = []
    while plan.sessions_created < plan.total_sessions:
        index = plan.sessions_created
        starts_at = session_start_utc(plan, index)
        if starts_at > horizon:
            break
        created.append(_create_session_request(db, plan, index, starts_at))
        plan.sessions_created = index + 1
    if plan.sessions_created >= plan.total_sessions:
        plan.status = PlanStatus.COMPLETED.value
    db.flush()
    return created


def materialize_all_active(db: Session, *, now: datetime | None = None) -> int:
    """Scheduled-job entry point: materialize due sessions for every active plan."""
    plans = db.scalars(
        select(RecurringNeedPlan).where(RecurringNeedPlan.status == PlanStatus.ACTIVE.value)
    ).all()
    created = 0
    for plan in plans:
        created += len(materialize_due_sessions(db, plan, now=now))
    db.commit()
    return created


def set_plan_status(db: Session, plan: RecurringNeedPlan, status: str) -> None:
    """Pause, resume or cancel a plan. Cancelling closes its open sessions."""
    if plan.status == PlanStatus.COMPLETED.value:
        raise PlanError("A completed plan cannot be changed.")
    if plan.status == PlanStatus.CANCELLED.value and status != PlanStatus.CANCELLED.value:
        raise PlanError("A cancelled plan cannot be resumed. Create a new plan instead.")
    if status == PlanStatus.CANCELLED.value:
        plan.status = PlanStatus.CANCELLED.value
        open_sessions = db.scalars(
            select(BloodRequest).where(
                BloodRequest.plan_id == plan.id,
                BloodRequest.status == RequestStatus.OPEN.value,
            )
        ).all()
        for req in open_sessions:
            req.status = RequestStatus.CLOSED.value
            req.tracking_stage = "Request Cancelled"
        db.flush()
        return
    if status not in (PlanStatus.ACTIVE.value, PlanStatus.PAUSED.value):
        raise PlanError("Unknown plan status.")
    plan.status = status
    db.flush()


def plan_sessions(db: Session, plan: RecurringNeedPlan) -> list[BloodRequest]:
    return list(
        db.scalars(
            select(BloodRequest)
            .where(BloodRequest.plan_id == plan.id)
            .order_by(BloodRequest.plan_session_number)
        ).all()
    )


def serialize_plan(db: Session, plan: RecurringNeedPlan, hospital_name: str) -> dict[str, object]:
    sessions = plan_sessions(db, plan)
    next_index = plan.sessions_created
    next_at = (
        session_start_utc(plan, next_index).isoformat()
        if plan.status in (PlanStatus.ACTIVE.value, PlanStatus.PAUSED.value)
        and next_index < plan.total_sessions
        else None
    )
    return {
        "id": plan.id,
        "hospital_name": hospital_name,
        "patient_name": plan.patient_name,
        "blood_group": plan.blood_group,
        "units_per_session": plan.units_per_session,
        "frequency_days": plan.frequency_days,
        "total_sessions": plan.total_sessions,
        "sessions_created": plan.sessions_created,
        "session_time": plan.session_time,
        "start_date": plan.start_date.isoformat(),
        "end_date": plan.end_date.isoformat() if plan.end_date else None,
        "source_preference": plan.source_preference,
        "urgency": plan.urgency,
        "radius_km": plan.radius_km,
        "status": plan.status,
        "next_session_at": next_at,
        "sessions": [
            {
                "request_id": s.id,
                "session_number": s.plan_session_number,
                "required_at": to_utc(s.required_at).isoformat() if s.required_at else None,
                "status": s.status,
                "tracking_stage": s.tracking_stage,
                "units_fulfilled": s.units_fulfilled,
                "proof_status": s.proof_status,
            }
            for s in sessions
        ],
    }


# --- Proof of need ---------------------------------------------------------------------------


def validate_proof(content: bytes, content_type: str | None, max_bytes: int) -> str:
    """Check size, type and file signature. Returns the file extension to store with."""
    if not content:
        raise ProofError("The file is empty.")
    if len(content) > max_bytes:
        raise ProofError(f"The file is larger than {max_bytes // (1024 * 1024)} MB.")
    if content_type not in PROOF_TYPES:
        raise ProofError("Upload a PDF, JPG or PNG file.")
    extension, signature = PROOF_TYPES[content_type]
    if not content.startswith(signature):
        raise ProofError("The file contents do not match its type.")
    return extension


def save_proof(
    db: Session,
    req: BloodRequest,
    *,
    content: bytes,
    filename: str | None,
    content_type: str | None,
    storage_dir: Path,
    max_bytes: int,
    now: datetime | None = None,
) -> None:
    """Store a proof-of-need file privately and mark the request as submitted. Caller commits."""
    if req.proof_status == ProofStatus.VERIFIED.value:
        raise ProofError("Verified proof cannot be replaced. Ask an administrator.")
    extension = validate_proof(content, content_type, max_bytes)

    storage_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}.{extension}"
    (storage_dir / stored_name).write_bytes(content)

    previous = req.proof_stored_name
    req.proof_stored_name = stored_name
    req.proof_file_name = Path(filename or "proof").name[:255]
    req.proof_content_type = content_type
    req.proof_uploaded_at = to_utc(now or datetime.now(timezone.utc))
    req.proof_status = ProofStatus.SUBMITTED.value
    req.proof_reviewed_at = None
    req.proof_review_note = None
    db.flush()

    if previous:
        (storage_dir / previous).unlink(missing_ok=True)


def proof_file_path(req: BloodRequest, storage_dir: Path) -> Path:
    if not req.proof_stored_name:
        raise ProofError("No proof of need has been uploaded for this request.")
    return storage_dir / req.proof_stored_name


def review_proof(
    db: Session,
    req: BloodRequest,
    *,
    decision: str,
    note: str | None,
    now: datetime | None = None,
) -> None:
    """Verify or reject submitted proof. Rejecting closes the request and tells notified donors."""
    if req.proof_status != ProofStatus.SUBMITTED.value:
        raise ProofError("Only submitted proof can be reviewed.")
    moment = to_utc(now or datetime.now(timezone.utc))
    req.proof_reviewed_at = moment
    req.proof_review_note = (note or "").strip() or None

    if decision == "verify":
        req.proof_status = ProofStatus.VERIFIED.value
        db.flush()
        return

    req.proof_status = ProofStatus.REJECTED.value
    reason = req.proof_review_note or "The proof of need could not be verified."
    if req.status == RequestStatus.OPEN.value:
        req.status = RequestStatus.CLOSED.value
        req.tracking_stage = "Proof Rejected"
    if req.requester_user_id is not None:
        db.add(
            UserNotification(
                user_id=req.requester_user_id,
                request_id=req.id,
                title="Proof of need was not accepted",
                message=f"Request {req.request_code or req.id} was closed. {reason}",
            )
        )
    responses = db.scalars(
        select(DonorResponse).where(
            DonorResponse.request_id == req.id,
            DonorResponse.status == DonorResponseStatus.NOTIFIED.value,
        )
    ).all()
    for response in responses:
        donor = response.donor
        if donor is None:
            continue
        db.add(
            UserNotification(
                user_id=donor.user_id,
                request_id=req.id,
                title="Blood request withdrawn",
                message=f"Request {req.request_code or req.id} was withdrawn. Please do not travel for it.",
            )
        )
    db.flush()
