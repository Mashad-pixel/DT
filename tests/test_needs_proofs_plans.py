"""Tests for needed-by dates, source preference, proof of need, and recurring need plans."""

from datetime import date, datetime, timedelta
import itertools
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.database import build_session_factory, build_sqlite_engine, init_db
from app.main import create_app
from app.services.auth_service import create_admin_user
from app.services.schedule import IST

PW = "SafeMatch#2026"
_PHONES = itertools.count(100000000)


def _phone() -> str:
    """Unique valid Indian mobile number per account (starts with 9, ten digits)."""
    return f"+919{next(_PHONES):09d}"[:13]
PDF_BYTES = b"%PDF-1.4\n% test proof of need\n%%EOF\n"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _login(client: TestClient, email: str) -> dict[str, str]:
    token = client.post("/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _register(client: TestClient, *, name: str, email: str, phone: str, role: str) -> dict[str, str]:
    reg = client.post(
        "/auth/register",
        json={
            "name": name,
            "email": email,
            "phone": phone,
            "password": PW,
            "confirm_password": PW,
            "role": role,
        },
    )
    assert reg.status_code == 201, reg.text
    return _login(client, email)


def _hospital(client: TestClient, email: str, lat: float, lon: float) -> dict[str, str]:
    headers = _register(client, name=f"Hospital {email}", email=email, phone=_phone(), role="hospital")
    put = client.put("/hospitals/me", headers=headers, json={"name": f"Hospital {email}", "latitude": lat, "longitude": lon})
    assert put.status_code == 200, put.text
    return headers


def _donor(client: TestClient, email: str, phone: str, *, last_donation: str | None, lat: float, lon: float) -> dict[str, str]:
    headers = _register(client, name=f"Donor {email}", email=email, phone=phone, role="donor")
    put = client.put(
        "/donors/me",
        headers=headers,
        json={
            "blood_group": "O-",
            "sex": "male",
            "dob": "1996-04-10",
            "weight_kg": 70.0,
            "latitude": lat,
            "longitude": lon,
            "last_donation_date": last_donation,
            "deferred_until": None,
            "available": True,
        },
    )
    assert put.status_code == 200, put.text
    return headers


def _admin(temp_db_path: Path, client_factory) -> dict[str, str]:
    """Create an administrator directly in the database, then log in through the API."""
    engine = build_sqlite_engine(temp_db_path)
    init_db(target_engine=engine, database_path=temp_db_path)
    factory = build_session_factory(engine)
    with factory() as session:
        create_admin_user(
            session,
            name="Platform Admin",
            email="admin@example.com",
            phone="+919000000099",
            password=PW,
            confirm_password=PW,
        )
        session.commit()
    engine.dispose()
    return _login(client_factory(), "admin@example.com")


def _today_ist() -> date:
    return datetime.now(IST).date()


def _post_request(client: TestClient, headers: dict[str, str], **extra) -> dict:
    body = {
        "blood_group": "O-",
        "units_needed": 2,
        "urgency": "critical",
        "radius_km": 10.0,
        "latitude": 12.9716,
        "longitude": 77.5946,
    }
    body.update(extra)
    res = client.post("/requests", headers=headers, json=body)
    assert res.status_code == 201, res.text
    return res.json()


# --- Needed-by date and source preference --------------------------------------------------------


def test_source_bank_routes_without_alerting_donors(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "h1@example.com", 12.9716, 77.5946)
        _donor(client, "d1@example.com", "+919800000011", last_donation=None, lat=12.9720, lon=77.5950)

        bank = _post_request(client, hosp, source_preference="bank")
        assert bank["source_preference"] == "bank"
        assert bank["matched_count"] == 0
        assert bank["tracking_stage"] == "Routed to Blood Bank"

        donor = _post_request(client, hosp, source_preference="donor")
        assert donor["source_preference"] == "donor"
        assert donor["matched_count"] == 1
        assert donor["tracking_stage"] == "Request Submitted"


def test_default_source_preference_is_either(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "h2@example.com", 12.9716, 77.5946)
        created = _post_request(client, hosp)
        assert created["source_preference"] == "either"


def test_needed_by_date_checks_donor_eligibility_on_that_day(temp_db_path: Path) -> None:
    """A donor who donated 60 days ago is not eligible today (male wait is 90 days) but is by day 35."""
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "h3@example.com", 12.9716, 77.5946)
        last = (date.today() - timedelta(days=60)).isoformat()
        _donor(client, "d3@example.com", "+919800000013", last_donation=last, lat=12.9720, lon=77.5950)

        today_need = _post_request(client, hosp)
        assert today_need["matched_count"] == 0

        later = datetime.now(IST) + timedelta(days=35)
        later_need = _post_request(client, hosp, required_at=later.isoformat())
        assert later_need["matched_count"] == 1
        assert later_need["required_at"] is not None


# --- Proof of need -------------------------------------------------------------------------------


def test_proof_upload_checks_type_and_signature(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "h4@example.com", 12.9716, 77.5946)
        req = _post_request(client, hosp)
        url = f"/api/needs/requests/{req['id']}/proof"

        wrong_type = client.post(url, headers=hosp, files={"file": ("note.exe", PDF_BYTES, "application/x-msdownload")})
        assert wrong_type.status_code == 400

        fake_pdf = client.post(url, headers=hosp, files={"file": ("note.pdf", b"not really a pdf", "application/pdf")})
        assert fake_pdf.status_code == 400

        ok = client.post(url, headers=hosp, files={"file": ("prescription.pdf", PDF_BYTES, "application/pdf")})
        assert ok.status_code == 201, ok.text
        assert ok.json()["proof_status"] == "submitted"
        assert ok.json()["proof_file_name"] == "prescription.pdf"

        download = client.get(url, headers=hosp)
        assert download.status_code == 200
        assert download.content == PDF_BYTES

        other = _hospital(client, "h4b@example.com", 13.0, 77.6)
        assert client.get(url, headers=other).status_code == 403
        assert client.post(url, headers=other, files={"file": ("x.png", PNG_BYTES, "image/png")}).status_code == 403


def test_proof_size_limit_is_enforced(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_max_bytes=64 * 1024, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "h5@example.com", 12.9716, 77.5946)
        req = _post_request(client, hosp)
        too_big = b"%PDF-" + b"0" * (64 * 1024)
        res = client.post(f"/api/needs/requests/{req['id']}/proof", headers=hosp, files={"file": ("big.pdf", too_big, "application/pdf")})
        assert res.status_code == 400
        assert "larger" in res.json()["detail"]


def test_admin_verifies_or_rejects_proof_and_rejection_withdraws_request(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        admin = _admin(temp_db_path, lambda: client)
        hosp = _hospital(client, "h6@example.com", 12.9716, 77.5946)
        donor = _donor(client, "d6@example.com", "+919800000016", last_donation=None, lat=12.9720, lon=77.5950)

        approved = _post_request(client, hosp)
        client.post(f"/api/needs/requests/{approved['id']}/proof", headers=hosp, files={"file": ("rx.png", PNG_BYTES, "image/png")})

        pending = client.get("/api/needs/admin/proofs", headers=admin).json()
        assert any(item["request_id"] == approved["id"] for item in pending)

        verified = client.post(
            f"/api/needs/admin/requests/{approved['id']}/proof-review",
            headers=admin,
            json={"decision": "verify"},
        )
        assert verified.status_code == 200
        assert verified.json()["proof_status"] == "verified"

        # Verified proof cannot be replaced by the hospital.
        replace = client.post(
            f"/api/needs/requests/{approved['id']}/proof",
            headers=hosp,
            files={"file": ("rx2.pdf", PDF_BYTES, "application/pdf")},
        )
        assert replace.status_code == 400

        # Rejection needs a reason, then closes the request and withdraws it from donors.
        to_reject = _post_request(client, hosp)
        client.post(f"/api/needs/requests/{to_reject['id']}/proof", headers=hosp, files={"file": ("bill.pdf", PDF_BYTES, "application/pdf")})
        no_reason = client.post(
            f"/api/needs/admin/requests/{to_reject['id']}/proof-review",
            headers=admin,
            json={"decision": "reject"},
        )
        assert no_reason.status_code == 422

        rejected = client.post(
            f"/api/needs/admin/requests/{to_reject['id']}/proof-review",
            headers=admin,
            json={"decision": "reject", "note": "Document does not name the patient."},
        )
        assert rejected.status_code == 200
        assert rejected.json()["proof_status"] == "rejected"
        assert rejected.json()["request_status"] == "closed"

        notes = client.get("/api/platform/notifications", headers=donor)
        assert notes.status_code == 200
        assert "withdrawn" in notes.text


def test_only_administrators_review_proof(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "h7@example.com", 12.9716, 77.5946)
        req = _post_request(client, hosp)
        res = client.post(f"/api/needs/admin/requests/{req['id']}/proof-review", headers=hosp, json={"decision": "verify"})
        assert res.status_code == 403


# --- Recurring need plans ------------------------------------------------------------------------


def _plan_payload(**overrides) -> dict:
    start = _today_ist() + timedelta(days=1)
    body = {
        "patient_name": "Asha",
        "blood_group": "B+",
        "units_per_session": 2,
        "frequency_days": 14,
        "total_sessions": 4,
        "start_date": start.isoformat(),
        "session_time": "09:00",
        "source_preference": "either",
        "urgency": "high",
        "radius_km": 10.0,
    }
    body.update(overrides)
    return body


def test_plan_creates_only_sessions_inside_the_lead_window(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "h8@example.com", 12.9716, 77.5946)
        plan = client.post("/api/needs/plans", headers=hosp, json=_plan_payload())
        assert plan.status_code == 201, plan.text
        body = plan.json()
        assert body["total_sessions"] == 4
        # Session 1 is tomorrow (inside 7 days). Sessions 2 to 4 are 14+ days away and wait.
        assert body["sessions_created"] == 1
        assert [s["session_number"] for s in body["sessions"]] == [1]
        assert body["next_session_at"] is not None
        assert body["status"] == "active"


def test_plan_end_date_sets_number_of_sessions(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "h9@example.com", 12.9716, 77.5946)
        start = _today_ist() + timedelta(days=1)
        end = start + timedelta(days=21)
        body = client.post(
            "/api/needs/plans",
            headers=hosp,
            json=_plan_payload(total_sessions=None, end_date=end.isoformat(), frequency_days=7),
        ).json()
        assert body["total_sessions"] == 4  # days 0, 7, 14, 21
        assert body["end_date"] == end.isoformat()


def test_plan_validation_rejects_bad_durations(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "h10@example.com", 12.9716, 77.5946)
        neither = _plan_payload(total_sessions=None)
        assert client.post("/api/needs/plans", headers=hosp, json=neither).status_code == 422
        zero_freq = _plan_payload(frequency_days=0)
        assert client.post("/api/needs/plans", headers=hosp, json=zero_freq).status_code == 422
        too_many = _plan_payload(total_sessions=105)
        assert client.post("/api/needs/plans", headers=hosp, json=too_many).status_code == 422
        start = _today_ist() + timedelta(days=5)
        backwards = _plan_payload(total_sessions=None, end_date=(start - timedelta(days=1)).isoformat(), start_date=start.isoformat())
        assert client.post("/api/needs/plans", headers=hosp, json=backwards).status_code == 422


def test_pause_resume_and_cancel_a_plan(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "h11@example.com", 12.9716, 77.5946)
        plan = client.post("/api/needs/plans", headers=hosp, json=_plan_payload()).json()
        plan_id = plan["id"]
        assert plan["sessions_created"] == 1

        paused = client.patch(f"/api/needs/plans/{plan_id}", headers=hosp, json={"status": "paused"})
        assert paused.status_code == 200
        assert paused.json()["status"] == "paused"

        cancelled = client.patch(f"/api/needs/plans/{plan_id}", headers=hosp, json={"status": "cancelled"})
        assert cancelled.status_code == 200
        body = cancelled.json()
        assert body["status"] == "cancelled"
        first_session = body["sessions"][0]
        assert first_session["status"] == "closed"
        assert first_session["tracking_stage"] == "Request Cancelled"


def test_plans_are_private_to_their_hospital_and_donors_cannot_create_them(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        owner = _hospital(client, "h12@example.com", 12.9716, 77.5946)
        other = _hospital(client, "h12b@example.com", 13.0, 77.6)
        donor = _donor(client, "d12@example.com", "+919800000112", last_donation=None, lat=12.9720, lon=77.5950)

        plan_id = client.post("/api/needs/plans", headers=owner, json=_plan_payload()).json()["id"]
        assert client.patch(f"/api/needs/plans/{plan_id}", headers=other, json={"status": "paused"}).status_code == 404
        assert client.post("/api/needs/plans", headers=donor, json=_plan_payload()).status_code == 403
        assert client.get("/api/needs/plans", headers=other).json() == []


def test_admin_materialize_all_runs_for_scheduler(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        admin = _admin(temp_db_path, lambda: client)
        res = client.post("/api/needs/admin/materialize-all", headers=admin)
        assert res.status_code == 200
        assert res.json()["sessions_created_now"] == 0


def test_emergency_request_requires_patient_details_and_never_guesses(temp_db_path: Path) -> None:
    """Blood group, age and gender must come from the form. The requester's own details are not used."""
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        headers = _register(client, name="Family Member", email="family@example.com", phone=_phone(), role="donor")
        base = {
            "units_needed": 2,
            "latitude": 12.9716,
            "longitude": 77.5946,
            "emergency_description": "Road accident, heavy bleeding, surgery today.",
        }
        no_group = client.post("/api/platform/emergency-requests", headers=headers, json={**base, "patient_age": 40, "patient_gender": "male"})
        assert no_group.status_code == 422
        assert "blood group" in no_group.json()["detail"]

        no_age = client.post("/api/platform/emergency-requests", headers=headers, json={**base, "blood_group": "A+", "patient_gender": "male"})
        assert no_age.status_code == 422
        assert "age" in no_age.json()["detail"]

        no_gender = client.post("/api/platform/emergency-requests", headers=headers, json={**base, "blood_group": "A+", "patient_age": 40})
        assert no_gender.status_code == 422
        assert "gender" in no_gender.json()["detail"]

        complete = client.post(
            "/api/platform/emergency-requests",
            headers=headers,
            json={**base, "blood_group": "A+", "patient_age": 40, "patient_gender": "male", "patient_name": "Ravi"},
        )
        assert complete.status_code == 201, complete.text
        card = complete.json()["request"]
        assert card["blood_group"] == "A+"
        assert card["patient_age"] == 40
        assert card["patient_name"] == "Ravi"
        assert card["patient_name"] != "Family Member"


def test_profile_returns_unknown_details_as_null(temp_db_path: Path) -> None:
    """An account without these details must not be shown with invented ones."""
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        headers = _register(client, name="Hospital Only", email="onlyhosp@example.com", phone=_phone(), role="hospital")
        profile = client.get("/api/platform/profile", headers=headers)
        assert profile.status_code == 200
        body = profile.json()
        assert body["blood_group"] is None
        assert body["age"] is None
        assert body["gender"] is None


# --- Regression tests for bugs found in review ----------------------------------------------------


def test_cancelled_plan_cannot_be_resumed(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "reg1@example.com", 12.9716, 77.5946)
        plan_id = client.post("/api/needs/plans", headers=hosp, json=_plan_payload()).json()["id"]
        assert client.patch(f"/api/needs/plans/{plan_id}", headers=hosp, json={"status": "cancelled"}).status_code == 200
        resumed = client.patch(f"/api/needs/plans/{plan_id}", headers=hosp, json={"status": "active"})
        assert resumed.status_code == 409
        assert "cannot be resumed" in resumed.json()["detail"]


def test_plan_end_date_is_the_real_last_session(temp_db_path: Path) -> None:
    """When the session count is smaller than the end date allows, the stored end date is the last session."""
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "reg2@example.com", 12.9716, 77.5946)
        start = _today_ist() + timedelta(days=1)
        body = client.post(
            "/api/needs/plans",
            headers=hosp,
            json=_plan_payload(start_date=start.isoformat(), frequency_days=7, total_sessions=2, end_date=(start + timedelta(days=60)).isoformat()),
        ).json()
        assert body["total_sessions"] == 2
        assert body["end_date"] == (start + timedelta(days=7)).isoformat()


def test_first_session_cannot_be_in_the_past(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "reg3@example.com", 12.9716, 77.5946)
        past = _today_ist() - timedelta(days=3)
        res = client.post("/api/needs/plans", headers=hosp, json=_plan_payload(start_date=past.isoformat()))
        assert res.status_code == 422
        assert "in the past" in res.text


def test_needed_by_time_must_be_future_and_within_a_year(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        hosp = _hospital(client, "reg4@example.com", 12.9716, 77.5946)
        past = (datetime.now(IST) - timedelta(hours=2)).isoformat()
        far = (datetime.now(IST) + timedelta(days=400)).isoformat()
        for value in (past, far):
            res = client.post(
                "/requests",
                headers=hosp,
                json={"blood_group": "O-", "units_needed": 1, "urgency": "normal", "radius_km": 5.0,
                      "latitude": 12.9716, "longitude": 77.5946, "required_at": value},
            )
            assert res.status_code == 422, res.text


def test_emergency_needed_by_time_in_the_past_is_rejected(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path, proof_storage_dir=temp_db_path.parent / "proofs")
    with TestClient(create_app(settings)) as client:
        headers = _register(client, name="Past Time", email="past@example.com", phone=_phone(), role="donor")
        res = client.post(
            "/api/platform/emergency-requests",
            headers=headers,
            json={"units_needed": 1, "latitude": 12.9716, "longitude": 77.5946,
                  "emergency_description": "Needs blood today, time check.", "blood_group": "A+",
                  "patient_age": 30, "patient_gender": "female",
                  "required_at": (datetime.now(IST) - timedelta(hours=1)).isoformat()},
        )
        assert res.status_code == 422
