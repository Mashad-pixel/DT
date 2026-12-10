"""SQLAlchemy 2.x ORM models for Blood Donor Match."""

from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DDL,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    event,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utc_now() -> datetime:
    """Return current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class UserRole(StrEnum):
    DONOR = "donor"
    HOSPITAL = "hospital"
    ADMIN = "admin"


class BloodGroup(StrEnum):
    O_NEG = "O-"
    O_POS = "O+"
    A_NEG = "A-"
    A_POS = "A+"
    B_NEG = "B-"
    B_POS = "B+"
    AB_NEG = "AB-"
    AB_POS = "AB+"


class BiologicalSex(StrEnum):
    MALE = "male"
    FEMALE = "female"


class RequestUrgency(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    NORMAL = "normal"


class RequestStatus(StrEnum):
    OPEN = "open"
    FULFILLED = "fulfilled"
    CLOSED = "closed"


class SourcePreference(StrEnum):
    BANK = "bank"
    DONOR = "donor"
    EITHER = "either"


class ProofStatus(StrEnum):
    NONE = "none"
    SUBMITTED = "submitted"
    VERIFIED = "verified"
    REJECTED = "rejected"


class PlanStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


MAX_PLAN_SESSIONS: int = 104


class DonorResponseStatus(StrEnum):
    NOTIFIED = "notified"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    CANCELLED = "cancelled"


BLOOD_GROUP_SQL_VALUES = "('O-', 'O+', 'A-', 'A+', 'B-', 'B+', 'AB-', 'AB+')"


class User(Base):
    """Account entity representing a donor, hospital account, or administrator."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('donor', 'hospital', 'admin')",
            name="ck_users_role_valid",
        ),
        CheckConstraint(
            "failed_login_attempts >= 0",
            name="ck_users_failed_attempts_non_negative",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    phone: Mapped[str] = mapped_column(String(30), nullable=False, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("1"),
    )
    failed_login_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    locked_until: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    last_login_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    age: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    gender: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    blood_group: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    location_consent: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("0"),
    )
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )

    donor_profile: Mapped[Optional["DonorProfile"]] = relationship(
        "DonorProfile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    hospital: Mapped[Optional["Hospital"]] = relationship(
        "Hospital",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    auth_sessions: Mapped[list["AuthSession"]] = relationship(
        "AuthSession",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AuthSession(Base):
    """Server-side authentication session bound to a JWT's unique JTI claim."""

    __tablename__ = "auth_sessions"
    __table_args__ = (
        UniqueConstraint("token_jti", name="uq_auth_sessions_token_jti"),
        Index(
            "ix_auth_sessions_user_active",
            "user_id",
            "revoked_at",
            "expires_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_jti: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )

    user: Mapped["User"] = relationship("User", back_populates="auth_sessions")


class DonorProfile(Base):
    """One-to-one donor profile associated with a donor-role User."""

    __tablename__ = "donor_profiles"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_donor_profiles_user_id"),
        CheckConstraint(
            f"blood_group IN {BLOOD_GROUP_SQL_VALUES}",
            name="ck_donor_profiles_blood_group_valid",
        ),
        CheckConstraint(
            "sex IN ('male', 'female')",
            name="ck_donor_profiles_sex_valid",
        ),
        CheckConstraint("weight_kg > 0", name="ck_donor_profiles_weight_positive"),
        CheckConstraint(
            "latitude >= -90.0 AND latitude <= 90.0",
            name="ck_donor_profiles_latitude_range",
        ),
        CheckConstraint(
            "longitude >= -180.0 AND longitude <= 180.0",
            name="ck_donor_profiles_longitude_range",
        ),
        Index("ix_donor_profiles_group_available", "blood_group", "available"),
        Index("ix_donor_profiles_coordinates", "latitude", "longitude"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    blood_group: Mapped[str] = mapped_column(String(5), nullable=False, index=True)
    sex: Mapped[str] = mapped_column(String(10), nullable=False)
    dob: Mapped[date] = mapped_column(Date, nullable=False)
    weight_kg: Mapped[float] = mapped_column(Float, nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    last_donation_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    deferred_until: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    available: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("1"),
        index=True,
    )
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    contact_consent: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("1"),
    )
    verified_donor: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("0"),
    )
    verified_donations_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    times_contacted: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    bio: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)
    packs_donated: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    availability_rating: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=4.7,
        server_default=text("4.7"),
    )
    donor_nature: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    donor_review: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
    )

    user: Mapped["User"] = relationship("User", back_populates="donor_profile")
    responses: Mapped[list["DonorResponse"]] = relationship(
        "DonorResponse",
        back_populates="donor",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Hospital(Base):
    """One-to-one hospital profile associated with a hospital-role User."""

    __tablename__ = "hospitals"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_hospitals_user_id"),
        CheckConstraint(
            "latitude >= -90.0 AND latitude <= 90.0",
            name="ck_hospitals_latitude_range",
        ),
        CheckConstraint(
            "longitude >= -180.0 AND longitude <= 180.0",
            name="ck_hospitals_longitude_range",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    verified: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("0"),
    )
    address: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    contact_phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )

    user: Mapped["User"] = relationship("User", back_populates="hospital")
    blood_requests: Mapped[list["BloodRequest"]] = relationship(
        "BloodRequest",
        back_populates="hospital",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class BloodRequest(Base):
    """Urgent blood request posted by a hospital."""

    __tablename__ = "blood_requests"
    __table_args__ = (
        CheckConstraint(
            f"blood_group IN {BLOOD_GROUP_SQL_VALUES}",
            name="ck_blood_requests_blood_group_valid",
        ),
        CheckConstraint("units_needed >= 1", name="ck_blood_requests_units_needed_min"),
        CheckConstraint(
            "units_fulfilled >= 0",
            name="ck_blood_requests_units_fulfilled_non_negative",
        ),
        CheckConstraint(
            "urgency IN ('critical', 'high', 'normal')",
            name="ck_blood_requests_urgency_valid",
        ),
        CheckConstraint("radius_km > 0", name="ck_blood_requests_radius_positive"),
        CheckConstraint(
            "latitude >= -90.0 AND latitude <= 90.0",
            name="ck_blood_requests_latitude_range",
        ),
        CheckConstraint(
            "longitude >= -180.0 AND longitude <= 180.0",
            name="ck_blood_requests_longitude_range",
        ),
        CheckConstraint(
            "status IN ('open', 'fulfilled', 'closed')",
            name="ck_blood_requests_status_valid",
        ),
        Index("ix_blood_requests_status_group", "status", "blood_group"),
        CheckConstraint(
            "source_preference IN ('bank', 'donor', 'either')",
            name="ck_blood_requests_source_preference_valid",
        ),
        CheckConstraint(
            "proof_status IN ('none', 'submitted', 'verified', 'rejected')",
            name="ck_blood_requests_proof_status_valid",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    blood_group: Mapped[str] = mapped_column(String(5), nullable=False, index=True)
    units_needed: Mapped[int] = mapped_column(Integer, nullable=False)
    units_fulfilled: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    urgency: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=RequestUrgency.NORMAL.value,
        server_default=text("'normal'"),
        index=True,
    )
    radius_km: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=10.0,
        server_default=text("10.0"),
    )
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=RequestStatus.OPEN.value,
        server_default=text("'open'"),
        index=True,
    )
    patient_age: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    patient_sex: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    message_text: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    location_sharing_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("0"),
    )
    requester_user_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    request_code: Mapped[Optional[str]] = mapped_column(
        String(32),
        nullable=True,
        index=True,
    )
    patient_name: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    hospital_name_manual: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    hospital_address: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    contact_phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    emergency_description: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    required_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    tracking_stage: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default="Request Submitted",
        server_default=text("'Request Submitted'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )

    source_preference: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default=SourcePreference.EITHER.value,
        server_default=text("'either'"),
    )
    proof_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=ProofStatus.NONE.value,
        server_default=text("'none'"),
        index=True,
    )
    proof_file_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    proof_stored_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    proof_content_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    proof_uploaded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    proof_reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    proof_review_note: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    plan_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("recurring_need_plans.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    plan_session_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    hospital: Mapped["Hospital"] = relationship("Hospital", back_populates="blood_requests")
    donor_responses: Mapped[list["DonorResponse"]] = relationship(
        "DonorResponse",
        back_populates="request",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class RecurringNeedPlan(Base):
    """A hospital's standing need for blood: units every N days, for a set number of sessions.

    Sessions are created as ordinary BloodRequest rows shortly before each date, so donors are
    asked only close to the time they are needed and each session is checked for eligibility
    on its own date.
    """

    __tablename__ = "recurring_need_plans"
    __table_args__ = (
        CheckConstraint(
            f"blood_group IN {BLOOD_GROUP_SQL_VALUES}",
            name="ck_recurring_need_plans_blood_group_valid",
        ),
        CheckConstraint("units_per_session >= 1", name="ck_recurring_need_plans_units_min"),
        CheckConstraint("frequency_days >= 1", name="ck_recurring_need_plans_frequency_min"),
        CheckConstraint(
            f"total_sessions >= 1 AND total_sessions <= {MAX_PLAN_SESSIONS}",
            name="ck_recurring_need_plans_sessions_range",
        ),
        CheckConstraint(
            "sessions_created >= 0 AND sessions_created <= total_sessions",
            name="ck_recurring_need_plans_created_range",
        ),
        CheckConstraint(
            "source_preference IN ('bank', 'donor', 'either')",
            name="ck_recurring_need_plans_source_valid",
        ),
        CheckConstraint(
            "status IN ('active', 'paused', 'cancelled', 'completed')",
            name="ck_recurring_need_plans_status_valid",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    requester_user_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    patient_name: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    blood_group: Mapped[str] = mapped_column(String(5), nullable=False)
    units_per_session: Mapped[int] = mapped_column(Integer, nullable=False)
    frequency_days: Mapped[int] = mapped_column(Integer, nullable=False)
    total_sessions: Mapped[int] = mapped_column(Integer, nullable=False)
    sessions_created: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    session_time: Mapped[str] = mapped_column(
        String(5), nullable=False, default="09:00", server_default=text("'09:00'")
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    source_preference: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default=SourcePreference.EITHER.value,
        server_default=text("'either'"),
    )
    urgency: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=RequestUrgency.NORMAL.value,
        server_default=text("'normal'"),
    )
    radius_km: Mapped[float] = mapped_column(
        Float, nullable=False, default=10.0, server_default=text("10.0")
    )
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    contact_phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=PlanStatus.ACTIVE.value,
        server_default=text("'active'"),
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )


class DonorResponse(Base):
    """Tracks notification and donor response status for a specific BloodRequest."""

    __tablename__ = "donor_responses"
    __table_args__ = (
        UniqueConstraint(
            "request_id",
            "donor_id",
            name="uq_donor_responses_request_donor",
        ),
        CheckConstraint(
            "status IN ('notified', 'accepted', 'declined', 'cancelled')",
            name="ck_donor_responses_status_valid",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("blood_requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    donor_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("donor_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=DonorResponseStatus.NOTIFIED.value,
        server_default=text("'notified'"),
        index=True,
    )
    responded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    request: Mapped["BloodRequest"] = relationship(
        "BloodRequest",
        back_populates="donor_responses",
    )
    donor: Mapped["DonorProfile"] = relationship(
        "DonorProfile",
        back_populates="responses",
    )


class IssueReport(Base):
    """User-submitted app issues from the Vitalink settings drawer."""

    __tablename__ = "issue_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    reporter_name: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    description: Mapped[str] = mapped_column(String(1000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )


class PasswordResetToken(Base):
    """Short-lived hashed password reset token stored in SQLite."""

    __tablename__ = "password_reset_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )


class DonationRecord(Base):
    """Verified blood donation history record used to award donor badges."""

    __tablename__ = "donation_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    donor_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("donor_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    request_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("blood_requests.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    hospital_name: Mapped[str] = mapped_column(String(200), nullable=False)
    units_donated: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    donated_on: Mapped[date] = mapped_column(Date, nullable=False)
    verified: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("1"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )


class UserNotification(Base):
    """In-app emergency alert delivered only to consenting compatible nearby donors."""

    __tablename__ = "user_notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    request_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("blood_requests.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(String(600), nullable=False)
    is_read: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("0"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )


# SQLite triggers ensuring role-profile alignment and strict role immutability.
SQLITE_INTEGRITY_TRIGGERS: tuple[str, ...] = (
    """
    CREATE TRIGGER IF NOT EXISTS trg_donor_profiles_enforce_role_insert
    BEFORE INSERT ON donor_profiles
    FOR EACH ROW
    WHEN EXISTS (SELECT 1 FROM users WHERE id = NEW.user_id AND role != 'donor')
    BEGIN
        SELECT RAISE(ABORT, 'DonorProfile requires a User with role=donor');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_donor_profiles_enforce_role_update
    BEFORE UPDATE OF user_id ON donor_profiles
    FOR EACH ROW
    WHEN EXISTS (SELECT 1 FROM users WHERE id = NEW.user_id AND role != 'donor')
    BEGIN
        SELECT RAISE(ABORT, 'DonorProfile requires a User with role=donor');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_hospitals_enforce_role_insert
    BEFORE INSERT ON hospitals
    FOR EACH ROW
    WHEN EXISTS (SELECT 1 FROM users WHERE id = NEW.user_id AND role != 'hospital')
    BEGIN
        SELECT RAISE(ABORT, 'Hospital requires a User with role=hospital');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_hospitals_enforce_role_update
    BEFORE UPDATE OF user_id ON hospitals
    FOR EACH ROW
    WHEN EXISTS (SELECT 1 FROM users WHERE id = NEW.user_id AND role != 'hospital')
    BEGIN
        SELECT RAISE(ABORT, 'Hospital requires a User with role=hospital');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_users_prevent_conflicting_role_change
    BEFORE UPDATE OF role ON users
    FOR EACH ROW
    WHEN (NEW.role != 'donor' AND EXISTS (SELECT 1 FROM donor_profiles WHERE user_id = OLD.id))
      OR (NEW.role != 'hospital' AND EXISTS (SELECT 1 FROM hospitals WHERE user_id = OLD.id))
    BEGIN
        SELECT RAISE(ABORT, 'Cannot change User role while an existing role profile is attached');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_users_prevent_role_mutation
    BEFORE UPDATE OF role ON users
    FOR EACH ROW
    WHEN OLD.role != NEW.role
    BEGIN
        SELECT RAISE(ABORT, 'User role cannot be modified after account creation');
    END;
    """,
)

for _trigger_sql in SQLITE_INTEGRITY_TRIGGERS:
    event.listen(
        Base.metadata,
        "after_create",
        DDL(_trigger_sql).execute_if(dialect="sqlite"),
    )
