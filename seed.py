"""Demo dataset and batch generator for Blood Donor Match (donors + urgent blood requests)."""

from datetime import date, datetime, timedelta, timezone
import random
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal, engine, init_db
from app.models import (
    BiologicalSex,
    BloodGroup,
    BloodRequest,
    DonationRecord,
    DonorProfile,
    DonorResponse,
    DonorResponseStatus,
    Hospital,
    IssueReport,
    RequestStatus,
    RequestUrgency,
    User,
    UserNotification,
    UserRole,
)
from app.schemas import BloodRequestCreate
from app.security.passwords import hash_password
from app.services.request_service import create_urgent_request

DEMO_PASSWORD = "DemoUser#2026"
DEMO_CONTACT_PHONE = "+919036042601"
DEMO_HOSPITAL_EMAIL = "hospital@bloodmatch.org"
DEMO_HOSPITAL_ALT_EMAIL = "stjohns@bloodmatch.org"
DEMO_DONOR_EMAIL = "donor@bloodmatch.org"
DEMO_DONOR_ALT_EMAIL = "donor05@bloodmatch.org"
DEMO_ADMIN_EMAIL = "admin@bloodmatch.org"
_BASE_LAT = 12.9716
_BASE_LON = 77.5946

# 6 realistic hospitals / trauma centers needing blood across the city
_DEMO_HOSPITALS: tuple[tuple[str, str, float, float], ...] = (
    ("City Trauma & Blood Center", DEMO_HOSPITAL_EMAIL, 0.000, 0.000),
    ("St. John's Emergency Care", DEMO_HOSPITAL_ALT_EMAIL, -0.028, 0.024),
    ("Manipal Critical Care Unit", "manipal@bloodmatch.org", 0.016, 0.048),
    ("Apollo Heart & Surgery Institute", "apollo@bloodmatch.org", -0.042, -0.012),
    ("Victoria Public Blood Bank", "victoria@bloodmatch.org", -0.008, -0.022),
    ("Aster Maternal & Neonatal Wing", "aster@bloodmatch.org", 0.046, -0.005),
)

# Initial urgent requests (email, blood_group, units_needed, urgency, radius_km)
_INITIAL_REQUESTS: tuple[tuple[str, str, int, str, float], ...] = (
    (DEMO_HOSPITAL_EMAIL, "O-", 2, "critical", 15.0),
    (DEMO_HOSPITAL_ALT_EMAIL, "O+", 3, "critical", 10.0),
    ("manipal@bloodmatch.org", "A+", 2, "high", 10.0),
    ("apollo@bloodmatch.org", "B+", 4, "high", 12.0),
    ("victoria@bloodmatch.org", "A-", 2, "critical", 15.0),
    ("aster@bloodmatch.org", "AB+", 2, "normal", 10.0),
)

# 36 realistic donors across all 8 blood groups (mix of eligible, recent donors, and deferred)
_DEMO_DONORS: tuple[tuple[str, str, str, str, int, float, float, float, int | None, int | None], ...] = (
    ("Aarav Kulkarni", DEMO_DONOR_EMAIL, "O-", "male", 28, 72.0, 0.008, 0.010, 140, None),
    ("Meera Nair", "donor02@bloodmatch.org", "O-", "female", 31, 58.0, -0.012, 0.006, None, None),
    ("Rohan Deshmukh", "donor03@bloodmatch.org", "O-", "male", 35, 78.0, 0.019, -0.015, 200, None),
    ("Ananya Iyer", "donor04@bloodmatch.org", "O-", "female", 26, 54.0, -0.025, -0.018, 45, None),
    ("Karthik Shetty", DEMO_DONOR_ALT_EMAIL, "O+", "male", 29, 74.0, 0.011, 0.014, 110, None),
    ("Divya Menon", "donor06@bloodmatch.org", "O+", "female", 24, 55.0, -0.009, 0.021, 160, None),
    ("Siddharth Rao", "donor07@bloodmatch.org", "O+", "male", 41, 81.0, 0.028, 0.009, None, None),
    ("Pooja Hegde", "donor08@bloodmatch.org", "O+", "female", 33, 61.0, -0.031, 0.012, 180, 14),
    ("Vikram Reddy", "donor09@bloodmatch.org", "O+", "male", 22, 66.0, 0.015, -0.022, 95, None),
    ("Neha Joshi", "donor10@bloodmatch.org", "A-", "female", 27, 57.0, 0.006, -0.011, 150, None),
    ("Arjun Bhat", "donor11@bloodmatch.org", "A-", "male", 38, 76.0, -0.017, -0.008, None, None),
    ("Sneha Patil", "donor12@bloodmatch.org", "A-", "female", 30, 53.0, 0.042, 0.031, 210, None),
    ("Pranav Kamath", "donor13@bloodmatch.org", "A-", "male", 25, 69.0, -0.014, 0.027, 30, None),
    ("Kavya Krishnan", "donor14@bloodmatch.org", "A+", "female", 29, 59.0, 0.007, 0.005, 130, None),
    ("Nikhil Gowda", "donor15@bloodmatch.org", "A+", "male", 34, 79.0, -0.011, -0.014, 100, None),
    ("Ritu Verma", "donor16@bloodmatch.org", "A+", "female", 23, 52.0, 0.022, 0.018, None, None),
    ("Harish Pai", "donor17@bloodmatch.org", "A+", "male", 45, 83.0, -0.029, 0.024, 300, None),
    ("Aditi Kulkarni", "donor18@bloodmatch.org", "A+", "female", 21, 47.5, 0.010, -0.009, None, None),
    ("Varun Srinivas", "donor19@bloodmatch.org", "B-", "male", 32, 73.0, 0.013, -0.006, 120, None),
    ("Lakshmi Murthy", "donor20@bloodmatch.org", "B-", "female", 36, 62.0, -0.020, 0.015, None, None),
    ("Deepak Nambiar", "donor21@bloodmatch.org", "B-", "male", 27, 70.0, 0.055, -0.040, 190, None),
    ("Shruti Bose", "donor22@bloodmatch.org", "B-", "female", 29, 56.0, -0.008, -0.019, 80, None),
    ("Akash Pillai", "donor23@bloodmatch.org", "B+", "male", 30, 75.0, 0.005, 0.012, 105, None),
    ("Tanvi Chawla", "donor24@bloodmatch.org", "B+", "female", 26, 58.0, -0.016, 0.009, 145, None),
    ("Gaurav Mishra", "donor25@bloodmatch.org", "B+", "male", 39, 82.0, 0.024, -0.017, None, None),
    ("Nandini Das", "donor26@bloodmatch.org", "B+", "female", 33, 60.0, -0.022, -0.025, 220, None),
    ("Manish Tiwari", "donor27@bloodmatch.org", "B+", "male", 24, 67.0, 0.031, 0.022, 60, None),
    ("Ishita Banerjee", "donor28@bloodmatch.org", "AB-", "female", 28, 55.0, 0.012, 0.008, 175, None),
    ("Suresh Kumar", "donor29@bloodmatch.org", "AB-", "male", 42, 77.0, -0.018, -0.012, None, None),
    ("Rashmi Shenoy", "donor30@bloodmatch.org", "AB-", "female", 31, 57.0, 0.068, 0.052, 160, None),
    ("Kiran Nadkarni", "donor31@bloodmatch.org", "AB-", "male", 37, 74.0, -0.045, 0.038, 250, None),
    ("Swati Prabhu", "donor32@bloodmatch.org", "AB+", "female", 25, 54.0, 0.009, -0.007, 140, None),
    ("Abhishek Jain", "donor33@bloodmatch.org", "AB+", "male", 33, 76.0, -0.013, 0.016, 95, None),
    ("Pallavi Holla", "donor34@bloodmatch.org", "AB+", "female", 29, 60.0, 0.021, -0.013, None, None),
    ("Naveen Acharya", "donor35@bloodmatch.org", "AB+", "male", 48, 84.0, -0.027, -0.020, 185, None),
    ("Bhavana Kini", "donor36@bloodmatch.org", "O-", "female", 34, 59.0, 0.016, 0.019, 155, None),
)

_FIRST_NAMES: tuple[str, ...] = (
    "Riya", "Kabir", "Anushka", "Dev", "Tara", "Yash", "Sana", "Vihaan",
    "Zoya", "Reyansh", "Myra", "Aditya", "Nisha", "Kunal", "Ira", "farhan",
)
_LAST_NAMES: tuple[str, ...] = (
    "Sharma", "Kapoor", "Menon", "Reddy", "hebbal", "Patel", "Verma", "Rao",
    "Shetty", "Bhat", "Kulkarni", "Joshi", "Malhotra", "Nair", "Gowda", "shah",
)
_CLINIC_NAMES: tuple[str, ...] = (
    "Fortis Emergency Trauma Wing",
    "Narayana Health Blood Center",
    "Columbia Asia Critical Care",
    "Baptist Hospital Surgical ICU",
    "Sakra World Emergency Unit",
    "Bowring Care Blood Bank",
)

_CACHED_DEMO_HASH: str | None = None


def generate_random_10digit_phone(db: Session) -> str:
    """Return a unique, randomly generated Indian mobile number in +91 form."""
    while True:
        phone = f"+91{secrets.choice('6789')}{secrets.randbelow(1_000_000_000):09d}"
        if db.scalar(select(User.id).where(User.phone == phone)) is None:
            return phone


def demo_donor_phone(db: Session) -> str:
    """Return the number for the demo donor: DEMO_TEST_PHONE when set and free, else DEMO_CONTACT_PHONE."""
    test_phone = get_settings().demo_test_phone
    if test_phone and db.scalar(select(User.id).where(User.phone == test_phone)) is None:
        return test_phone
    if db.scalar(select(User.id).where(User.phone == DEMO_CONTACT_PHONE)) is None:
        return DEMO_CONTACT_PHONE
    return generate_random_10digit_phone(db)


def _get_demo_hash() -> str:
    global _CACHED_DEMO_HASH
    if _CACHED_DEMO_HASH is None:
        _CACHED_DEMO_HASH = hash_password(DEMO_PASSWORD)
    return _CACHED_DEMO_HASH


def seed_demo_dataset(db: Session) -> dict[str, object]:
    """Insert initial demo admin, 6 hospitals, 36 donors, requests, donation history, notifications, and issues."""
    existing_demo = db.scalar(
        select(User).where(User.email == DEMO_HOSPITAL_EMAIL)
    )
    if existing_demo is not None:
        return {
            "seeded": False,
            "donors_added": 0,
            "requests_added": 0,
            "message": "Base demo dataset is already initialized.",
            "demo_hospital_email": DEMO_HOSPITAL_EMAIL,
            "demo_donor_email": DEMO_DONOR_EMAIL,
            "demo_admin_email": DEMO_ADMIN_EMAIL,
            "demo_password": DEMO_PASSWORD,
        }

    shared_hash = _get_demo_hash()
    today = date.today()
    now_utc = datetime.now(timezone.utc)

    # 1. Demo Administrator
    admin_user = db.scalar(select(User).where(User.email == DEMO_ADMIN_EMAIL))
    if admin_user is None:
        admin_user = User(
            name="Dr. Kavita Rao",
            email=DEMO_ADMIN_EMAIL,
            phone=generate_random_10digit_phone(db),
            password_hash=shared_hash,
            role=UserRole.ADMIN.value,
            is_active=True,
        )
        db.add(admin_user)
        db.flush()

    # 2. Demo Hospitals
    hospital_users_by_email: dict[str, User] = {}
    hospital_profiles_by_email: dict[str, Hospital] = {}
    for h_name, h_email, dlat, dlon in _DEMO_HOSPITALS:
        existing_u = db.scalar(select(User).where(User.email == h_email))
        if existing_u is not None:
            hospital_users_by_email[h_email] = existing_u
            existing_h = db.scalar(select(Hospital).where(Hospital.user_id == existing_u.id))
            if existing_h is not None:
                hospital_profiles_by_email[h_email] = existing_h
            continue

        h_phone = generate_random_10digit_phone(db)
        h_user = User(
            name=h_name,
            email=h_email,
            phone=h_phone,
            password_hash=shared_hash,
            role=UserRole.HOSPITAL.value,
            is_active=True,
        )
        db.add(h_user)
        db.flush()
        h_profile = Hospital(
            user_id=h_user.id,
            name=h_name,
            latitude=round(_BASE_LAT + dlat, 6),
            longitude=round(_BASE_LON + dlon, 6),
            verified=True,
            address=f"{h_name}, Bengaluru Medical Corridor",
            city="Bengaluru",
            contact_phone=DEMO_CONTACT_PHONE,
        )
        db.add(h_profile)
        db.flush()
        hospital_users_by_email[h_email] = h_user
        hospital_profiles_by_email[h_email] = h_profile

    db.flush()

    # 3. Demo Donors (36) + Verified Donation History Records
    created_donors = 0
    donor_profiles_by_email: dict[str, DonorProfile] = {}
    donor_users_by_email: dict[str, User] = {}
    hospital_names = [item[0] for item in _DEMO_HOSPITALS]

    natures = (
        "Kind & Calm",
        "Sarcastic but Helpful",
        "Annoyed if Called Late, Still Helps",
        "Rude on Phone, Punctual at Hospital",
        "Cheerful & Supportive",
        "Direct & No-Nonsense",
        "Quiet & Dependable",
        "Impatient with Traffic, Generous",
    )
    bios = (
        "Local IT engineer working near the metro corridor; keeps ID ready for trauma calls.",
        "Postgraduate researcher who donates whole blood regularly at verified blood banks.",
        "Small business owner nearby; prefers clear hospital ward instructions before leaving.",
        "Fitness trainer with steady hemoglobin levels and quick two-wheeler commute.",
        "Bank officer available during daytime and evening surgical emergencies.",
        "Design consultant who volunteers for rare blood-group emergency requests.",
    )
    reviews = (
        "Reached our hospital blood bank in 14 minutes and stayed calm throughout screening.",
        "Made a couple of sarcastic jokes in the waiting area, but showed up fast and saved the day.",
        "Sounded slightly annoyed at first call, yet arrived right on time and donated 1 pack.",
        "Blunt and brief on the phone, but was the first donor to reach the ICU counter.",
        "Very kind to our family and followed every hospital instruction patiently.",
        "Reliable volunteer—kept us updated on traffic while riding to the hospital.",
    )
    ratings = (4.9, 4.6, 3.9, 4.1, 5.0, 4.5, 4.8, 4.3)

    for (
        raw_name,
        email,
        group,
        sex,
        age,
        weight_kg,
        dlat,
        dlon,
        days_since_don,
        deferred_days,
    ) in _DEMO_DONORS:
        existing_donor = db.scalar(select(User).where(User.email == email))
        if existing_donor is not None:
            donor_users_by_email[email] = existing_donor
            existing_prof = db.scalar(
                select(DonorProfile).where(DonorProfile.user_id == existing_donor.id)
            )
            if existing_prof is not None:
                donor_profiles_by_email[email] = existing_prof
            continue
        phone = demo_donor_phone(db) if email == DEMO_DONOR_EMAIL else generate_random_10digit_phone(db)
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

        ver_cnt = 2 if days_since_don and days_since_don >= 150 else (1 if days_since_don else 0)
        packs_cnt = (created_donors % 8) + 2 if days_since_don is not None else 1
        idx_mod = created_donors
        profile = DonorProfile(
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
            city="Bengaluru",
            contact_consent=True,
            verified_donor=(days_since_don is not None),
            verified_donations_count=ver_cnt,
            packs_donated=packs_cnt,
            availability_rating=ratings[idx_mod % len(ratings)],
            donor_nature=natures[idx_mod % len(natures)],
            bio=bios[idx_mod % len(bios)],
            donor_review=reviews[idx_mod % len(reviews)],
        )
        db.add(profile)
        db.flush()

        if last_don is not None and ver_cnt >= 1:
            db.add(
                DonationRecord(
                    donor_id=profile.id,
                    request_id=None,
                    hospital_name=hospital_names[idx_mod % len(hospital_names)],
                    units_donated=1,
                    donated_on=last_don,
                    verified=True,
                )
            )
            if ver_cnt >= 2:
                db.add(
                    DonationRecord(
                        donor_id=profile.id,
                        request_id=None,
                        hospital_name=hospital_names[(idx_mod + 2) % len(hospital_names)],
                        units_donated=1,
                        donated_on=last_don - timedelta(days=180),
                        verified=True,
                    )
                )

        donor_users_by_email[email] = donor_user
        donor_profiles_by_email[email] = profile
        created_donors += 1

    db.commit()

    # 4. Active Urgent Blood Requests (6 open)
    created_requests = 0
    open_requests_by_hospital: dict[str, BloodRequest] = {}
    for h_email, group, units, urgency, radius in _INITIAL_REQUESTS:
        h_user = hospital_users_by_email.get(h_email)
        if h_user is None:
            continue
        req_obj = create_urgent_request(
            db,
            user_id=h_user.id,
            data=BloodRequestCreate(
                blood_group=BloodGroup(group),
                units_needed=units,
                urgency=RequestUrgency(urgency),
                radius_km=radius,
            ),
        )
        open_requests_by_hospital[h_email] = req_obj
        created_requests += 1

    # Add realistic partial acceptance / declined responses on 2 open requests
    # (never touching donor@bloodmatch.org, donor05@bloodmatch.org, or deferred donors)
    stjohns_req = open_requests_by_hospital.get(DEMO_HOSPITAL_ALT_EMAIL)
    divya_prof = donor_profiles_by_email.get("donor06@bloodmatch.org")
    vikram_prof = donor_profiles_by_email.get("donor09@bloodmatch.org")
    if stjohns_req is not None and divya_prof is not None and vikram_prof is not None:
        resp_divya = db.scalar(
            select(DonorResponse).where(
                DonorResponse.request_id == stjohns_req.id,
                DonorResponse.donor_id == divya_prof.id,
            )
        )
        if resp_divya is not None:
            resp_divya.status = DonorResponseStatus.ACCEPTED.value
            resp_divya.responded_at = now_utc - timedelta(hours=2)
            stjohns_row = db.get(BloodRequest, stjohns_req.id)
            stjohns_row.units_fulfilled = 1
            stjohns_row.tracking_stage = "Donation Coordinated"
        resp_vikram = db.scalar(
            select(DonorResponse).where(
                DonorResponse.request_id == stjohns_req.id,
                DonorResponse.donor_id == vikram_prof.id,
            )
        )
        if resp_vikram is not None:
            resp_vikram.status = DonorResponseStatus.DECLINED.value
            resp_vikram.responded_at = now_utc - timedelta(hours=1)

    apollo_req = open_requests_by_hospital.get("apollo@bloodmatch.org")
    tanvi_prof = donor_profiles_by_email.get("donor24@bloodmatch.org")
    if apollo_req is not None and tanvi_prof is not None:
        resp_tanvi = db.scalar(
            select(DonorResponse).where(
                DonorResponse.request_id == apollo_req.id,
                DonorResponse.donor_id == tanvi_prof.id,
            )
        )
        if resp_tanvi is not None:
            resp_tanvi.status = DonorResponseStatus.ACCEPTED.value
            resp_tanvi.responded_at = now_utc - timedelta(hours=3)
            apollo_row = db.get(BloodRequest, apollo_req.id)
            apollo_row.units_fulfilled = 1
            apollo_row.tracking_stage = "Donation Coordinated"

    # 5. Historical Fulfilled Blood Requests (2 fulfilled)
    city_hosp = hospital_profiles_by_email.get(DEMO_HOSPITAL_EMAIL)
    city_user = hospital_users_by_email.get(DEMO_HOSPITAL_EMAIL)
    rohan_prof = donor_profiles_by_email.get("donor03@bloodmatch.org")
    if city_hosp is not None and city_user is not None and rohan_prof is not None:
        fulfilled_1 = BloodRequest(
            hospital_id=city_hosp.id,
            requester_user_id=city_user.id,
            blood_group=BloodGroup.O_NEG.value,
            units_needed=2,
            units_fulfilled=2,
            urgency=RequestUrgency.CRITICAL.value,
            radius_km=12.0,
            latitude=city_hosp.latitude,
            longitude=city_hosp.longitude,
            status=RequestStatus.FULFILLED.value,
            request_code="REQ-DEMO-101",
            hospital_name_manual=city_hosp.name,
            hospital_address=city_hosp.address,
            contact_phone=DEMO_CONTACT_PHONE,
            emergency_description="Trauma surgery completed with verified O- donor support.",
            tracking_stage="Request Fulfilled",
            created_at=now_utc - timedelta(days=12),
        )
        db.add(fulfilled_1)
        db.flush()
        db.add(
            DonorResponse(
                request_id=fulfilled_1.id,
                donor_id=rohan_prof.id,
                status=DonorResponseStatus.ACCEPTED.value,
                responded_at=now_utc - timedelta(days=12),
            )
        )
        db.add(
            DonationRecord(
                donor_id=rohan_prof.id,
                request_id=fulfilled_1.id,
                hospital_name=city_hosp.name,
                units_donated=2,
                donated_on=today - timedelta(days=12),
                verified=True,
            )
        )

    manipal_hosp = hospital_profiles_by_email.get("manipal@bloodmatch.org")
    manipal_user = hospital_users_by_email.get("manipal@bloodmatch.org")
    harish_prof = donor_profiles_by_email.get("donor17@bloodmatch.org")
    if manipal_hosp is not None and manipal_user is not None and harish_prof is not None:
        fulfilled_2 = BloodRequest(
            hospital_id=manipal_hosp.id,
            requester_user_id=manipal_user.id,
            blood_group=BloodGroup.A_POS.value,
            units_needed=2,
            units_fulfilled=2,
            urgency=RequestUrgency.HIGH.value,
            radius_km=10.0,
            latitude=manipal_hosp.latitude,
            longitude=manipal_hosp.longitude,
            status=RequestStatus.FULFILLED.value,
            request_code="REQ-DEMO-102",
            hospital_name_manual=manipal_hosp.name,
            hospital_address=manipal_hosp.address,
            contact_phone=DEMO_CONTACT_PHONE,
            emergency_description="Cardiac surgical unit requirement fulfilled.",
            tracking_stage="Request Fulfilled",
            created_at=now_utc - timedelta(days=20),
        )
        db.add(fulfilled_2)
        db.flush()
        db.add(
            DonorResponse(
                request_id=fulfilled_2.id,
                donor_id=harish_prof.id,
                status=DonorResponseStatus.ACCEPTED.value,
                responded_at=now_utc - timedelta(days=20),
            )
        )
        db.add(
            DonationRecord(
                donor_id=harish_prof.id,
                request_id=fulfilled_2.id,
                hospital_name=manipal_hosp.name,
                units_donated=2,
                donated_on=today - timedelta(days=20),
                verified=True,
            )
        )

    # 6. In-App Notifications for Demo Users
    demo_donor_user = donor_users_by_email.get(DEMO_DONOR_EMAIL)
    demo_donor_alt_user = donor_users_by_email.get(DEMO_DONOR_ALT_EMAIL)
    city_req = open_requests_by_hospital.get(DEMO_HOSPITAL_EMAIL)

    if demo_donor_user is not None:
        db.add(
            UserNotification(
                user_id=demo_donor_user.id,
                request_id=city_req.id if city_req is not None else None,
                title="Urgent O- Blood Needed Nearby",
                message=(
                    "City Trauma & Blood Center (1.3 km away) needs 2 units of O- blood. "
                    "Tap to review the request and respond."
                ),
                is_read=False,
            )
        )
        db.add(
            UserNotification(
                user_id=demo_donor_user.id,
                request_id=None,
                title="Badge Unlocked: First-Time Donor",
                message="Your verified blood donation at City Trauma & Blood Center has been recorded.",
                is_read=True,
            )
        )

    if demo_donor_alt_user is not None:
        db.add(
            UserNotification(
                user_id=demo_donor_alt_user.id,
                request_id=stjohns_req.id if stjohns_req is not None else None,
                title="Critical O+ Match at St. John's Emergency Care",
                message="3 units of O+ blood requested within 10 km. You are eligible to donate today.",
                is_read=False,
            )
        )

    if city_user is not None:
        db.add(
            UserNotification(
                user_id=city_user.id,
                request_id=city_req.id if city_req is not None else None,
                title="Compatible Donors Notified",
                message="Nearby eligible O- donors have been alerted for your critical request.",
                is_read=False,
            )
        )

    if admin_user is not None:
        db.add(
            UserNotification(
                user_id=admin_user.id,
                request_id=None,
                title="Demo Platform Ready",
                message="6 verified hospitals, 36 donors, and 6 active urgent requests are loaded.",
                is_read=False,
            )
        )

    # 7. Sample Issue Reports
    sample_issues = [
        (
            demo_donor_user.id if demo_donor_user is not None else None,
            "Aarav Kulkarni",
            "Map pin distance looks accurate around MG Road metro; would love dark mode persistence.",
        ),
        (
            city_user.id if city_user is not None else None,
            "City Trauma & Blood Center",
            "Request tracking stage updates quickly when donors accept via WhatsApp.",
        ),
        (
            demo_donor_alt_user.id if demo_donor_alt_user is not None else None,
            "Karthik Shetty",
            "Donation checklist checkboxes saved cleanly on mobile browser.",
        ),
    ]
    for uid, reporter, desc in sample_issues:
        db.add(IssueReport(user_id=uid, reporter_name=reporter, description=desc))

    db.commit()

    return {
        "seeded": True,
        "donors_added": created_donors,
        "requests_added": created_requests,
        "message": (
            f"Loaded {created_donors} demo donors, {len(hospital_users_by_email)} hospitals, "
            f"1 admin, {created_requests} open requests, and historical demo records."
        ),
        "demo_hospital_email": DEMO_HOSPITAL_EMAIL,
        "demo_donor_email": DEMO_DONOR_EMAIL,
        "demo_admin_email": DEMO_ADMIN_EMAIL,
        "demo_password": DEMO_PASSWORD,
    }


def generate_extra_demo_batch(
    db: Session,
    *,
    donor_count: int = 8,
    request_count: int = 2,
    center_lat: float | None = None,
    center_lon: float | None = None,
    include_nearby_bank: bool = False,
) -> dict[str, object]:
    """Ensure base demo data exists, then generate an additional batch of realistic donors & requests."""
    base_res = seed_demo_dataset(db)
    if base_res["seeded"] and center_lat is None and center_lon is None:
        return base_res

    anchor_lat = center_lat if center_lat is not None else _BASE_LAT
    anchor_lon = center_lon if center_lon is not None else _BASE_LON

    shared_hash = _get_demo_hash()
    today = date.today()
    rng = random.Random()
    all_groups = [g.value for g in BloodGroup]

    added_donors = 0
    for idx in range(donor_count):
        token = uuid.uuid4().hex[:6]
        first = rng.choice(_FIRST_NAMES).capitalize()
        last = rng.choice(_LAST_NAMES).capitalize()
        sex = rng.choice([BiologicalSex.MALE.value, BiologicalSex.FEMALE.value])
        # Guarantee at least two universal O- and A+/O+ donors within 5 km
        group = "O-" if idx == 0 else ("A+" if idx == 1 else rng.choice(all_groups))
        age = rng.randint(19, 55)
        weight = round(rng.uniform(54.0, 86.0), 1)
        # Keep generated donors strictly within ~0.8 km - 4.2 km (inside 5 km radius!)
        dlat = rng.uniform(-0.026, 0.026)
        dlon = rng.uniform(-0.026, 0.026)
        days_ago = rng.choice([None, 135, 170, 220])
        phone = generate_random_10digit_phone(db)

        u = User(
            name=f"{first} {last}",
            email=f"demo.donor.{token}@bloodmatch.org",
            phone=phone,
            password_hash=shared_hash,
            role=UserRole.DONOR.value,
            is_active=True,
        )
        db.add(u)
        db.flush()

        db.add(
            DonorProfile(
                user_id=u.id,
                blood_group=group,
                sex=sex,
                dob=date(today.year - age, rng.randint(1, 12), rng.randint(1, 28)),
                weight_kg=weight,
                latitude=round(anchor_lat + dlat, 6),
                longitude=round(anchor_lon + dlon, 6),
                last_donation_date=(today - timedelta(days=days_ago)) if days_ago else None,
                deferred_until=None,
                available=True,
            )
        )
        added_donors += 1

    db.commit()

    added_requests = 0
    for _ in range(request_count):
        token = uuid.uuid4().hex[:6]
        clinic_title = f"{rng.choice(_CLINIC_NAMES)} ({token[:3].upper()})"
        phone = generate_random_10digit_phone(db)

        # Place banks outside 7 km (~9-12 km away) by default so user can test 7km bank miss -> 5km donor fallback,
        # unless include_nearby_bank=True
        if include_nearby_bank:
            bank_dlat = rng.uniform(-0.025, 0.025)
            bank_dlon = rng.uniform(-0.025, 0.025)
        else:
            bank_dlat = rng.choice([-1, 1]) * rng.uniform(0.085, 0.11)
            bank_dlon = rng.choice([-1, 1]) * rng.uniform(0.05, 0.08)

        h_user = User(
            name=clinic_title,
            email=f"clinic.{token}@bloodmatch.org",
            phone=phone,
            password_hash=shared_hash,
            role=UserRole.HOSPITAL.value,
            is_active=True,
        )
        db.add(h_user)
        db.flush()
        db.add(
            Hospital(
                user_id=h_user.id,
                name=clinic_title,
                latitude=round(anchor_lat + bank_dlat, 6),
                longitude=round(anchor_lon + bank_dlon, 6),
                verified=True,
            )
        )
        db.commit()

        create_urgent_request(
            db,
            user_id=h_user.id,
            data=BloodRequestCreate(
                blood_group=BloodGroup(rng.choice(all_groups)),
                units_needed=rng.randint(1, 4),
                urgency=rng.choice(
                    [RequestUrgency.CRITICAL, RequestUrgency.HIGH, RequestUrgency.NORMAL]
                ),
                radius_km=rng.choice([10.0, 15.0]),
            ),
        )
        added_requests += 1

    return {
        "seeded": True,
        "donors_added": added_donors,
        "requests_added": added_requests,
        "message": f"Added {added_donors} new demo donors (<5 km) and {added_requests} urgent blood requests!",
        "demo_hospital_email": DEMO_HOSPITAL_EMAIL,
        "demo_donor_email": DEMO_DONOR_EMAIL,
        "demo_admin_email": DEMO_ADMIN_EMAIL,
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
            print(f"  Demo Admin    -> {result['demo_admin_email']} / {result['demo_password']}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
