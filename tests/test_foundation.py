"""Step 1 verification tests for Blood Donor Match setup and local SQLite database."""

from datetime import date
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import PROJECT_ROOT, Settings
from app.database import DatabaseInitializationError, init_db
from app.main import create_app
from app.models import (
    BiologicalSex,
    BloodGroup,
    BloodRequest,
    DonorProfile,
    DonorResponse,
    DonorResponseStatus,
    Hospital,
    RequestStatus,
    RequestUrgency,
    User,
    UserRole,
)
from seed import generate_random_10digit_phone


def _make_user(
    *,
    name: str = "Test User",
    email: str = "user@example.com",
    phone: str = "+917348261905",
    role: str = UserRole.DONOR.value,
) -> User:
    return User(
        name=name,
        email=email,
        phone=phone,
        password_hash="hashed_placeholder_pw",
        role=role,
        is_active=True,
    )


def _make_donor_profile(user_id: int) -> DonorProfile:
    return DonorProfile(
        user_id=user_id,
        blood_group=BloodGroup.O_NEG.value,
        sex=BiologicalSex.MALE.value,
        dob=date(1996, 5, 14),
        weight_kg=68.5,
        latitude=12.9716,
        longitude=77.5946,
        last_donation_date=date(2026, 1, 10),
        deferred_until=None,
        available=True,
    )


def _make_hospital(user_id: int, name: str = "City General Hospital") -> Hospital:
    return Hospital(
        user_id=user_id,
        name=name,
        latitude=12.9750,
        longitude=77.5990,
        verified=True,
    )


def _make_blood_request(hospital_id: int) -> BloodRequest:
    return BloodRequest(
        hospital_id=hospital_id,
        blood_group=BloodGroup.O_POS.value,
        units_needed=3,
        units_fulfilled=0,
        urgency=RequestUrgency.CRITICAL.value,
        radius_km=10.0,
        latitude=12.9750,
        longitude=77.5990,
        status=RequestStatus.OPEN.value,
    )


def test_generated_phones_are_unique_indian_mobile_numbers(
    db_session: Session,
) -> None:
    first = generate_random_10digit_phone(db_session)
    assert len(first) == 13
    assert first.startswith("+91")
    assert first[3] in "6789"

    db_session.add(_make_user(phone=first))
    db_session.flush()

    next_phone = generate_random_10digit_phone(db_session)
    assert next_phone != first
    assert len(next_phone) == 13
    assert next_phone.startswith("+91")
    assert db_session.scalar(
        select(User.id).where(User.phone == next_phone)
    ) is None


# 1. Application initializes
def test_application_initializes_and_serves_health_and_docs(
    test_settings: Settings,
    temp_db_path: Path,
) -> None:
    app = create_app(test_settings)
    with TestClient(app) as client:
        health_res = client.get("/health")
        assert health_res.status_code == 200
        payload = health_res.json()
        assert payload["status"] == "ok"
        assert payload["database"] == "connected"
        assert payload["foreign_keys_enabled"] is True

        docs_res = client.get("/docs")
        assert docs_res.status_code == 200
        assert "Swagger UI" in docs_res.text

    assert temp_db_path.is_file()


def test_meaningful_error_when_database_initialization_fails(tmp_path: Path) -> None:
    invalid_db_dir = tmp_path / "directory_not_a_db_file"
    invalid_db_dir.mkdir(parents=True, exist_ok=True)

    bad_settings = Settings(app_env="testing", database_path=invalid_db_dir)
    broken_app = create_app(bad_settings)

    with pytest.raises(DatabaseInitializationError, match="directory"):
        with TestClient(broken_app):
            pass


# 2. SQLite database is created (and resolved independently of CWD)
def test_sqlite_database_and_parent_directory_created_automatically(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    nested_db = tmp_path / "nested_storage" / "data" / "blood_donor_match.db"
    assert not nested_db.parent.exists()

    init_settings = Settings(app_env="testing", database_path=nested_db)
    app = create_app(init_settings)
    with TestClient(app):
        assert nested_db.parent.is_dir()
        assert nested_db.is_file()

    # Verify default Settings path derives from PROJECT_ROOT, never terminal CWD
    elsewhere = tmp_path / "arbitrary_working_dir"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.delenv("DATABASE_PATH", raising=False)
    default_settings = Settings(_env_file=None)
    assert default_settings.database_path == (
        PROJECT_ROOT / "data" / "blood_donor_match.db"
    ).resolve()


def test_cli_database_initialization_creates_all_tables(tmp_path: Path) -> None:
    cli_db = tmp_path / "cli_data" / "cli_test.db"
    env = os.environ.copy()
    env["DATABASE_PATH"] = str(cli_db)
    result = subprocess.run(
        [sys.executable, "-m", "app.database"],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Database initialized successfully" in result.stdout
    assert cli_db.is_file()
    assert cli_db.stat().st_size > 0
    with sqlite3.connect(cli_db) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert {
        "users",
        "donor_profiles",
        "hospitals",
        "blood_requests",
        "donor_responses",
    }.issubset(tables)


# 3. All expected tables exist
def test_all_expected_tables_exist(db_engine: Engine) -> None:
    inspector = inspect(db_engine)
    existing_tables = set(inspector.get_table_names())
    expected_tables = {
        "users",
        "donor_profiles",
        "hospitals",
        "blood_requests",
        "donor_responses",
    }
    assert expected_tables.issubset(existing_tables)


# 4. Foreign keys work
def test_foreign_key_constraints_are_enforced(db_session: Session) -> None:
    # DonorProfile referencing non-existent User
    db_session.add(_make_donor_profile(user_id=99999))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Hospital referencing non-existent User
    db_session.add(_make_hospital(user_id=99999))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # BloodRequest referencing non-existent Hospital
    db_session.add(_make_blood_request(hospital_id=99999))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # DonorResponse referencing non-existent Request / DonorProfile
    db_session.add(
        DonorResponse(
            request_id=99999,
            donor_id=99999,
            status=DonorResponseStatus.NOTIFIED.value,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# 5. Duplicate donor profiles are rejected
def test_duplicate_donor_profiles_are_rejected(db_session: Session) -> None:
    donor_user = _make_user(
        name="Donor One",
        email="donor1@example.com",
        phone="+919000000001",
        role=UserRole.DONOR.value,
    )
    db_session.add(donor_user)
    db_session.commit()

    first_profile = _make_donor_profile(user_id=donor_user.id)
    db_session.add(first_profile)
    db_session.commit()

    duplicate_profile = _make_donor_profile(user_id=donor_user.id)
    db_session.add(duplicate_profile)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# 6. Duplicate hospital profiles (and cross-role profiles) are rejected
def test_duplicate_hospital_profiles_and_role_mismatch_are_rejected(
    db_session: Session,
) -> None:
    hospital_user = _make_user(
        name="Hospital Admin",
        email="hospital1@example.com",
        phone="+919000000002",
        role=UserRole.HOSPITAL.value,
    )
    db_session.add(hospital_user)
    db_session.commit()

    first_hospital = _make_hospital(user_id=hospital_user.id, name="Metro Blood Bank")
    db_session.add(first_hospital)
    db_session.commit()

    duplicate_hospital = _make_hospital(
        user_id=hospital_user.id,
        name="Second Metro Branch",
    )
    db_session.add(duplicate_hospital)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # A hospital user cannot also create a donor profile
    cross_role_donor = _make_donor_profile(user_id=hospital_user.id)
    db_session.add(cross_role_donor)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# 7. Duplicate donor responses for the same request are rejected
def test_duplicate_donor_responses_for_same_request_are_rejected(
    db_session: Session,
) -> None:
    donor_user = _make_user(
        name="Donor Two",
        email="donor2@example.com",
        phone="+919000000003",
        role=UserRole.DONOR.value,
    )
    hospital_user = _make_user(
        name="Hospital Two",
        email="hospital2@example.com",
        phone="+919000000004",
        role=UserRole.HOSPITAL.value,
    )
    db_session.add_all([donor_user, hospital_user])
    db_session.commit()

    donor_profile = _make_donor_profile(user_id=donor_user.id)
    hospital = _make_hospital(user_id=hospital_user.id)
    db_session.add_all([donor_profile, hospital])
    db_session.commit()

    blood_request = _make_blood_request(hospital_id=hospital.id)
    db_session.add(blood_request)
    db_session.commit()

    first_response = DonorResponse(
        request_id=blood_request.id,
        donor_id=donor_profile.id,
        status=DonorResponseStatus.NOTIFIED.value,
    )
    db_session.add(first_response)
    db_session.commit()

    duplicate_response = DonorResponse(
        request_id=blood_request.id,
        donor_id=donor_profile.id,
        status=DonorResponseStatus.ACCEPTED.value,
    )
    db_session.add(duplicate_response)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# 8. Existing database records survive application restarts
def test_existing_records_survive_application_restarts(
    test_settings: Settings,
    temp_db_path: Path,
) -> None:
    # First application lifecycle: start, insert full relational graph, shut down
    first_app = create_app(test_settings)
    with TestClient(first_app) as client:
        assert client.get("/health").status_code == 200
        with first_app.state.session_factory() as session:
            donor_user = _make_user(
                name="Persistent Donor",
                email="persist.donor@example.com",
                phone="+919000000005",
                role=UserRole.DONOR.value,
            )
            hospital_user = _make_user(
                name="Persistent Hospital",
                email="persist.hospital@example.com",
                phone="+919000000006",
                role=UserRole.HOSPITAL.value,
            )
            session.add_all([donor_user, hospital_user])
            session.commit()

            donor = _make_donor_profile(user_id=donor_user.id)
            hospital = _make_hospital(user_id=hospital_user.id, name="Persistent Care")
            session.add_all([donor, hospital])
            session.commit()

            req = _make_blood_request(hospital_id=hospital.id)
            session.add(req)
            session.commit()

            resp = DonorResponse(
                request_id=req.id,
                donor_id=donor.id,
                status=DonorResponseStatus.ACCEPTED.value,
            )
            session.add(resp)
            session.commit()

    # Confirm DB file still exists after shutdown
    assert temp_db_path.is_file()

    # Second application lifecycle: fresh app + engine restart against the same DB file
    restarted_app = create_app(test_settings)
    with TestClient(restarted_app) as client:
        assert client.get("/health").status_code == 200
        # Calling init_db again must be completely non-destructive
        init_db(
            target_engine=restarted_app.state.engine,
            database_path=temp_db_path,
        )
        with restarted_app.state.session_factory() as session:
            assert session.query(User).count() == 2
            assert session.query(DonorProfile).count() == 1
            assert session.query(Hospital).count() == 1
            assert session.query(BloodRequest).count() == 1
            saved_resp = session.query(DonorResponse).one()
            assert saved_resp.status == DonorResponseStatus.ACCEPTED.value
            assert saved_resp.donor.user.email == "persist.donor@example.com"
            assert saved_resp.request.hospital.name == "Persistent Care"
