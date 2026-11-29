"""Idempotent demo dataset seeder for Blood Donor Match (36 donors, 2 hospitals, 2 requests)."""

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal, engine, init_db
from app.models import (
    BiologicalSex,
    BloodGroup,
    DonorProfile,
    Hospital,
    RequestUrgency,
    User,
    UserRole,
)
from app.schemas import BloodRequestCreate
from app.security.passwords import hash_password
from app.services.request_service import create_urgent_request

DEMO_PASSWORD = "DemoUser#2026"
DEMO_HOSPITAL_EMAIL = "hospital@bloodmatch.org"
DEMO_DONOR_EMAIL = "donor@bloodmatch.org"

# 36 realistic donors distributed around central Bengaluru (12.9716, 77.5946)
_DEMO_DONORS: tuple[tuple[str, str, str, str, str, int, float, float, float, int | None, int | None], ...] = (
    # (name, email, phone, group, sex, age, weight_kg, dlat, dlon, days_since_donation, deferred_days)
    ("Aarav Kulkarni", DEMO_DONOR_EMAIL, "+919845010001", "O-", "male", 28, 72.0, 0.008, 0.010, 140, None),
    ("Meera Nair", "donor02@bloodmatch.org", "+919845010002", "O-", "female", 31, 58.0, -0.012, 0.006, None, None),
    ("Rohan Deshmukh", "donor03@bloodmatch.org", "+919845010003", "O-", "male", 35, 78.0, 0.019, -0.015, 200, None),
    ("Ananya Iyer", "donor04@bloodmatch.org", "+919845010004", "O-", "female", 26, 54.0, -0.025, -0.018, 45, None),  # recent donation (ineligible)
    ("Karthik Shetty", "donor05@bloodmatch.org", "+919845010005", "O+", "male", 29, 74.0, 0.011, 0.014, 110, None),
    ("Divya Menon", "donor06@bloodmatch.org", "+919845010006", "O+", "female", 24, 55.0, -0.009, 0.021, 160, None),
    ("Siddharth Rao", "donor07@bloodmatch.org", "+919845010007", "O+", "male", 41, 81.0, 0.028, 0.009, None, None),
    ("Pooja Hegde", "donor08@bloodmatch.org", "+919845010008", "O+", "female", 33, 61.0, -0.031, 0.012, 180, 14),  # deferred (ineligible)
    ("Vikram Reddy", "donor09@bloodmatch.org", "+919845010009", "O+", "male", 22, 66.0, 0.015, -0.022, 95, None),
    ("Neha Joshi", "donor10@bloodmatch.org", "+919845010010", "A-", "female", 27, 57.0, 0.006, -0.011, 150, None),
    ("Arjun Bhat", "donor11@bloodmatch.org", "+919845010011", "A-", "male", 38, 76.0, -0.017, -0.008, None, None),
    ("Sneha Patil", "donor12@bloodmatch.org", "+919845010012", "A-", "female", 30, 53.0, 0.042, 0.031, 210, None),
    ("Pranav Kamath", "donor13@bloodmatch.org", "+919845010013", "A-", "male", 25, 69.0, -0.014, 0.027, 30, None),  # recent (ineligible)
    ("Kavya Krishnan", "donor14@bloodmatch.org", "+919845010014", "A+", "female", 29, 59.0, 0.007, 0.005, 130, None),
    ("Nikhil Gowda", "donor15@bloodmatch.org", "+919845010015", "A+", "male", 34, 79.0, -0.011, -0.014, 100, None),
    ("Ritu Verma", "donor16@bloodmatch.org", "+919845010016", "A+", "female", 23, 52.0, 0.022, 0.018, None, None),
    ("Harish Pai", "donor17@bloodmatch.org", "+919845010017", "A+", "male", 45, 83.0, -0.029, 0.024, 300, None),
    ("Aditi Kulkarni", "donor18@bloodmatch.org", "+919845010018", "A+", "female", 21, 47.5, 0.010, -0.009, None, None),  # underweight (ineligible)
    ("Varun Srinivas", "donor19@bloodmatch.org", "+919845010019", "B-", "male", 32, 73.0, 0.013, -0.006, 120, None),
    ("Lakshmi Murthy", "donor20@bloodmatch.org", "+919845010020", "B-", "female", 36, 62.0, -0.020, 0.015, None, None),
    ("Deepak Nambiar", "donor21@bloodmatch.org", "+919845010021", "B-", "male", 27, 70.0, 0.055, -0.040, 190, None),
    ("Shruti Bose", "donor22@bloodmatch.org", "+919845010022", "B-", "female", 29, 56.0, -0.008, -0.019, 80, None),  # female <120d (ineligible)
    ("akash Pillai", "donor23@bloodmatch.org", "+919845010023", "B+", "male", 30, 75.0, 0.005, 0.012, 105, None),
    ("Tanvi Chawla", "donor24@bloodmatch.org", "+919845010024", "B+", "female", 26, 58.0, -0.016, 0.009, 145, None),
    ("Gaurav Mishra", "donor25@bloodmatch.org", "+919845010025", "B+", "male", 39, 82.0, 0.024, -0.017, None, None),
    ("Nandini Das", "donor26@bloodmatch.org", "+919845010026", "B+", "female", 33, 60.0, -0.022, -0.025, 220, None),
    ("Manish Tiwari", "donor27@bloodmatch.org", "+919845010027", "B+", "male", 24, 67.0, 0.031, 0.022, 60, None),  # recent (ineligible)
    ("Ishita Banerjee", "donor28@bloodmatch.org", "+919845010028", "AB-", "female", 28, 55.0, 0.012, 0.008, 175, None),
    ("Suresh Kumar", "donor29@bloodmatch.org", "+919845010029", "AB-", "male", 42, 77.0, -0.018, -0.012, None, None),
    ("rashmi Shenoy", "donor30@bloodmatch.org", "+919845010030", "AB-", "female", 31, 57.0, 0.068, 0.052, 160, None),
    ("kiran Nadkarni", "donor31@bloodmatch.org", "+919845010031", "AB-", "male", 37, 74.0, -0.045, 0.038, 250, None),
    ("Swati Prabhu", "donor32@bloodmatch.org", "+919845010032", "AB+", "female", 25, 54.0, 0.009, -0.007, 140, None),
    ("Abhishek Jain", "donor33@bloodmatch.org", "+919845010033", "AB+", "male", 33, 76.0, -0.013, 0.016, 95, None),
    ("Pallavi Holla", "donor34@bloodmatch.org", "+919845010034", "AB+", "female", 29, 60.0, 0.021, -0.013, None, None),
    ("Naveen Acharya", "donor35@bloodmatch.org", "+919845010035", "AB+", "male", 48, 84.0, -0.027, -0.020, 185, None),
    ("Bhavana Kini", "donor36@bloodmatch.org", "+919845010036", "O-", "female", 34, 59.0, 0.016, 0.019, 155, None),
)

_BASE_LAT = 12.9716
_BASE_LON = 77.5946


def seed_demo_dataset(db: Session) -> dict[str, object]:
    """Insert demo hospitals, 36 donors, and initial urgent requests if not already present."""
    existing_demo = db.scalar(
        select(User).where(User.email == DEMO_HOSPITAL_EMAIL)
    )
    if existing_demo is not None:
        return {
            "seeded": False,
            "message": "Demo dataset is already initialized.",
            "demo_hospital_email": DEMO_HOSPITAL_EMAIL,
            "demo_donor_email": DEMO_DONOR_EMAIL,
            "demo_password": DEMO_PASSWORD,
        }

    shared_hash = hash_password(DEMO_PASSWORD)
    today = date.today()

    # 1. Create two demo hospitals
    hosp_user_1 = User(
        name="City Trauma & Blood Center",
        email=DEMO_HOSPITAL_EMAIL,
        phone="+918040001001",
        password_hash=shared_hash,
        role=UserRole.HOSPITAL.value,
        is_active=True,
    )
    hosp_user_2 = User(
        name="St. John's Emergency Care",
        email="stjohns@bloodmatch.org",
        phone="+918040001002",
        password_hash=shared_hash,
        role=UserRole.HOSPITAL.value,
        is_active=True,
    )
    db.add_all([hosp_user_1, hosp_user_2])
    db.flush()

    hosp_1 = Hospital(
        user_id=hosp_user_1.id,
        name="City Trauma & Blood Center",
        latitude=_BASE_LAT,
        longitude=_BASE_LON,
        verified=True,
    )
    hosp_2 = Hospital(
        user_id=hosp_user_2.id,
        name="St. John's Emergency Care",
        latitude=_BASE_LAT - 0.028,
        longitude=_BASE_LON + 0.024,
        verified=True,
    )
    db.add_all([hosp_1, hosp_2])
    db.flush()

    # 2. Create 36 demo donors across all 8 blood groups
    created_donors = 0
    for (
        raw_name,
        email,
        phone,
        group,
        sex,
        age,
        weight_kg,
        dlat,
        dlon,
        days_since_don,
        deferred_days,
    ) in _DEMO_DONORS:
        if db.scalar(select(User.id).where(User.email == email)) is not None:
            continue
        donor_user = User(
            name=raw_name[:1].upper() + raw_name[1:],
            email=email,
            phone=phone,
            password_hash=shared_hash,
            role=UserRole.DONOR.value,
            is_active=True,
        )
        db.add(donor_user)
        db.flush()

        dob = date(today.year - age, 6, 15)
        last_don = (
            today - timedelta(days=days_since_don)
            if days_since_don is not None
            else None
        )
        deferred_until = (
            today + timedelta(days=deferred_days)
            if deferred_days is not None
            else None
        )

        db.add(
            DonorProfile(
                user_id=donor_user.id,
                blood_group=BloodGroup(group).value,
                sex=BiologicalSex(sex).value,
                dob=dob,
                weight_kg=weight_kg,
                latitude=round(_BASE_LAT + dlat, 6),
                longitude=round(_BASE_LON + dlon, 6),
                last_donation_date=last_don,
                deferred_until=deferred_until,
                available=True,
            )
        )
        created_donors += 1

    db.commit()

    # 3. Post two realistic urgent blood requests so both Hospital & Donor dashboards have live data
    create_urgent_request(
        db,
        user_id=hosp_user_1.id,
        data=BloodRequestCreate(
            blood_group=BloodGroup.O_POS,
            units_needed=3,
            urgency=RequestUrgency.CRITICAL,
            radius_km=10.0,
        ),
    )
    create_urgent_request(
        db,
        user_id=hosp_user_2.id,
        data=BloodRequestCreate(
            blood_group=BloodGroup.A_POS,
            units_needed=2,
            urgency=RequestUrgency.HIGH,
            radius_km=10.0,
        ),
    )

    return {
        "seeded": True,
        "message": f"Seeded {created_donors} donors, 2 hospitals, and 2 active urgent requests.",
        "demo_hospital_email": DEMO_HOSPITAL_EMAIL,
        "demo_donor_email": DEMO_DONOR_EMAIL,
        "demo_password": DEMO_PASSWORD,
    }


def main() -> None:
    init_db()
    try:
        with SessionLocal() as db:
            result = seed_demo_dataset(db)
            print(result["message"])
            print(f"  Demo Hospital -> {result['demo_hospital_email']} / {result['demo_password']}")
            print(f"  Demo Donor    -> {result['demo_donor_email']} / {result['demo_password']}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
