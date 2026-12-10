"""End-to-end tests for frontend serving, compatibility, matching, inbox, and fulfillment."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.compatibility import COMPATIBLE_DONORS, can_donate

TEST_PW = "SafeMatch#2026"


def _register_and_login(
    client: TestClient,
    *,
    name: str,
    email: str,
    phone: str,
    role: str,
) -> dict[str, str]:
    reg = client.post(
        "/auth/register",
        json={
            "name": name,
            "email": email,
            "phone": phone,
            "password": TEST_PW,
            "confirm_password": TEST_PW,
            "role": role,
        },
    )
    assert reg.status_code == 201
    tok = client.post(
        "/auth/login",
        json={"email": email, "password": TEST_PW},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def test_frontend_html_and_static_assets_are_served(temp_db_path: Path) -> None:
    import re

    emoji_pattern = re.compile(
        "[\U0001F300-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B50]+"
    )

    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        index_res = client.get("/")
        assert index_res.status_code == 200
        assert "text/html" in index_res.headers["content-type"]
        assert "Vitalink" in index_res.text
        assert "Redoin" not in index_res.text
        assert "Redobin" not in index_res.text
        assert "theme-status-label" not in index_res.text
        assert "EMERGENCY USE ONLY" in index_res.text
        assert "qualified doctor" in index_res.text
        assert "blood-theme-switch" in index_res.text
        assert "blood-wave-sweep" in index_res.text
        assert "auth-blood-sack-loader" in index_res.text
        assert "phone-prefix-91" in index_res.text
        assert "API Docs" not in index_res.text
        assert "SQLite Ready" not in index_res.text
        assert "/static/app.js" in index_res.text
        assert emoji_pattern.findall(index_res.text) == []

        css_res = client.get("/static/styles.css")
        assert css_res.status_code == 200
        assert "--primary: #C62828" in css_res.text
        assert "--bg: #FFE4E9" in css_res.text
        assert "--bg: #260509" in css_res.text
        assert "blood-sack-loader" in css_res.text
        assert "dragging-knob" in css_res.text
        assert "sweep-wave-right" in css_res.text
        assert emoji_pattern.findall(css_res.text) == []

        js_res = client.get("/static/app.js")
        assert js_res.status_code == 200
        assert "wavePhysicsEngine" in js_res.text
        assert "toggleBloodWaveTheme" in js_res.text
        assert "runWithBloodSackLoader" in js_res.text
        assert "scrollToPageTop" in js_res.text
        assert "LAPTOP_CACHE_KEY" in js_res.text
        assert "setPointerCapture" in js_res.text
        assert "loadDonorDashboard" in js_res.text
        assert emoji_pattern.findall(js_res.text) == []


def test_red_cell_compatibility_matrix() -> None:
    all_groups = list(COMPATIBLE_DONORS.keys())
    for recipient in all_groups:
        assert can_donate("O-", recipient) is True
    for donor in all_groups:
        assert can_donate(donor, "AB+") is True
    assert can_donate("A+", "O+") is False
    assert can_donate("B-", "A+") is False
    assert can_donate("O+", "O-") is False


def test_full_matching_privacy_accept_cancel_and_fulfillment_flow(
    temp_db_path: Path,
) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        hosp_hdr = _register_and_login(
            client,
            name="Metro Trauma Hospital",
            email="metro@example.com",
            phone="+918011112222",
            role="hospital",
        )
        assert (
            client.put(
                "/hospitals/me",
                headers=hosp_hdr,
                json={
                    "name": "Metro Trauma Hospital",
                    "latitude": 12.9716,
                    "longitude": 77.5946,
                },
            ).status_code
            == 200
        )

        # Eligible nearby O- donor (~1.2 km away)
        d1_hdr = _register_and_login(
            client,
            name="Eligible O-Neg Donor",
            email="d1@example.com",
            phone="+919800000001",
            role="donor",
        )
        assert (
            client.put(
                "/donors/me",
                headers=d1_hdr,
                json={
                    "blood_group": "O-",
                    "sex": "male",
                    "dob": "1996-04-10",
                    "weight_kg": 70.0,
                    "latitude": 12.9780,
                    "longitude": 77.6010,
                    "last_donation_date": "2025-10-01",
                    "deferred_until": None,
                    "available": True,
                },
            ).status_code
            == 200
        )

        # Incompatible AB+ donor nearby (must NOT match A- request)
        d2_hdr = _register_and_login(
            client,
            name="Incompatible AB+ Donor",
            email="d2@example.com",
            phone="+919800000002",
            role="donor",
        )
        client.put(
            "/donors/me",
            headers=d2_hdr,
            json={
                "blood_group": "AB+",
                "sex": "female",
                "dob": "1995-08-20",
                "weight_kg": 60.0,
                "latitude": 12.9720,
                "longitude": 77.5950,
                "available": True,
            },
        )

        # Farther A- donor (~16 km away -> matched via 10->25 km radius expansion!)
        d3_hdr = _register_and_login(
            client,
            name="Outer Ring A-Neg Donor",
            email="d3@example.com",
            phone="+919800000003",
            role="donor",
        )
        client.put(
            "/donors/me",
            headers=d3_hdr,
            json={
                "blood_group": "A-",
                "sex": "female",
                "dob": "1993-02-12",
                "weight_kg": 58.0,
                "latitude": 13.1100,
                "longitude": 77.6100,
                "available": True,
            },
        )

        # Hospital posts urgent A- request (1 unit needed, 10 km initial radius)
        req_res = client.post(
            "/requests",
            headers=hosp_hdr,
            json={
                "blood_group": "A-",
                "units_needed": 1,
                "urgency": "critical",
                "radius_km": 10.0,
            },
        )
        assert req_res.status_code == 201
        req_summary = req_res.json()
        req_id = req_summary["id"]
        assert req_summary["radius_expanded"] is True
        assert req_summary["effective_radius_km"] == 25.0
        assert req_summary["matched_count"] == 2  # d1 (O-) and d3 (A-), NOT d2 (AB+)

        # Before acceptance, donor name and phone are hidden from hospital
        matches_before = client.get(
            f"/requests/{req_id}/matches",
            headers=hosp_hdr,
        ).json()
        assert len(matches_before["matches"]) == 2
        assert matches_before["matches"][0]["donor_name"] is None
        assert matches_before["matches"][0]["donor_phone"] is None
        assert matches_before["matches"][0]["location_precision"] == "approximate"

        # Donor 1 sees the request in inbox and accepts -> fulfills the 1-unit request
        inbox = client.get("/donors/me/inbox", headers=d1_hdr).json()
        assert len(inbox) == 1
        assert inbox[0]["request_id"] == req_id

        accept_res = client.post(
            f"/requests/{req_id}/respond",
            headers=d1_hdr,
            json={"action": "accept"},
        )
        assert accept_res.status_code == 200
        assert accept_res.json()["request_status"] == "fulfilled"
        assert accept_res.json()["units_fulfilled"] == 1

        # Hospital now sees Donor 1's exact contact details
        matches_after = client.get(
            f"/requests/{req_id}/matches",
            headers=hosp_hdr,
        ).json()
        accepted_entry = matches_after["matches"][0]
        assert accepted_entry["status"] == "accepted"
        assert accepted_entry["donor_name"] == "Eligible O-Neg Donor"
        assert accepted_entry["donor_phone"] == "+919800000001"
        assert accepted_entry["location_precision"] == "exact"

        # Donor 1 cancels commitment -> request re-opens cleanly
        cancel_res = client.post(
            f"/requests/{req_id}/respond",
            headers=d1_hdr,
            json={"action": "cancel"},
        )
        assert cancel_res.status_code == 200
        assert cancel_res.json()["request_status"] == "open"
        assert cancel_res.json()["units_fulfilled"] == 0


def test_demo_seed_endpoint_is_idempotent(temp_db_path: Path) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        first = client.post("/demo/seed")
        assert first.status_code == 200
        assert first.json()["seeded"] is True

        second = client.post("/demo/seed")
        assert second.status_code == 200
        assert second.json()["seeded"] is False


def test_public_hub_ask_blood_donate_search_nearest_and_demo_batches(
    temp_db_path: Path,
) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        # 1. Seed base demo users + add an extra fake demo batch
        seed_base = client.post("/api/hub/generate-demo", json={"mode": "ensure"})
        assert seed_base.status_code == 200
        assert seed_base.json()["donors_added"] == 36
        assert seed_base.json()["requests_added"] == 6

        seed_extra = client.post("/api/hub/generate-demo", json={"mode": "add_batch"})
        assert seed_extra.status_code == 200
        assert seed_extra.json()["donors_added"] == 8
        assert seed_extra.json()["requests_added"] == 2

        overview = client.get("/api/hub/overview").json()
        assert overview["stats"]["total_donors"] == 44
        # 6 seeded open requests + 2 seeded historical fulfilled requests + 2 extra batch requests.
        assert len(overview["requests"]) == 10

        # 2. Search nearest donors for O+ (returns ranked eligible + excluded reasons)
        search = client.get(
            "/api/hub/search-donors?blood_group=O%2B&latitude=12.9716&longitude=77.5946&radius_km=15"
        )
        assert search.status_code == 200
        s_body = search.json()
        assert len(s_body["matched_donors"]) > 0
        assert len(s_body["excluded_nearby_donors"]) > 0
        distances = [d["distance_km"] for d in s_body["matched_donors"]]
        assert distances == sorted(distances)

        # 3. Ask for blood directly from the website
        ask_res = client.post(
            "/api/hub/ask-blood",
            json={
                "requester_name": "Sunrise Emergency ICU",
                "contact_phone": "+919845099888",
                "blood_group": "A+",
                "units_needed": 1,
                "urgency": "critical",
                "radius_km": 10.0,
                "latitude": 12.9716,
                "longitude": 77.5946,
            },
        )
        assert ask_res.status_code == 201
        req_id = ask_res.json()["id"]

        # 4. Register a brand-new O- donor from the website and fulfill the request
        reg_donor = client.post(
            "/api/hub/donate-register",
            json={
                "name": "Website Volunteer Donor",
                "phone": "+919888777666",
                "blood_group": "O-",
                "sex": "male",
                "dob": "1997-03-10",
                "weight_kg": 71.0,
                "latitude": 12.9725,
                "longitude": 77.5955,
            },
        )
        assert reg_donor.status_code == 201
        new_donor_id = reg_donor.json()["donor_id"]
        assert reg_donor.json()["eligible_today"] is True

        fulfill_res = client.post(
            "/api/hub/donate-fulfill",
            json={"request_id": req_id, "donor_id": new_donor_id},
        )
        assert fulfill_res.status_code == 200
        assert fulfill_res.json()["request_status"] == "fulfilled"
        assert fulfill_res.json()["units_fulfilled"] == 1


def test_redobin_7km_bank_miss_5km_donor_whatsapp_and_live_location_lifecycle(
    temp_db_path: Path,
) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        # User at (15.0000, 75.0000) — seed demo batch without nearby banks (>7km away)
        seed_res = client.post(
            "/api/hub/generate-demo",
            json={
                "mode": "add_batch",
                "latitude": 15.0000,
                "longitude": 75.0000,
                "include_nearby_bank": False,
            },
        )
        assert seed_res.status_code == 200

        # 1. Search blood banks within 7 km -> must report no bank nearby
        banks = client.get(
            "/api/hub/search-banks?latitude=15.0000&longitude=75.0000&radius_km=7.0"
        ).json()
        assert banks["banks_found"] is False
        assert banks["count"] == 0

        # 2. Search individual donors within 5 km for A+ blood
        donors_5km = client.get(
            "/api/hub/donors-within-5km?blood_group=A%2B&latitude=15.0000&longitude=75.0000&radius_km=5.0"
        ).json()
        assert donors_5km["count"] >= 1
        chosen = donors_5km["donors"][0]
        assert chosen["distance_km"] <= 5.0

        # 3. Choose donor -> generates WhatsApp message ("A+ blood, 8 packs, male and 24yrs old")
        contact_res = client.post(
            "/api/hub/emergency-contact-donor",
            json={
                "requester_name": "Rohan Patient",
                "contact_phone": "+919812345678",
                "blood_group": "A+",
                "units_needed": 8,
                "patient_sex": "male",
                "patient_age": 24,
                "latitude": 15.0000,
                "longitude": 75.0000,
                "donor_id": chosen["donor_id"],
            },
        )
        assert contact_res.status_code == 201
        c_body = contact_res.json()
        req_id = c_body["request_id"]
        assert "A+ blood, 8 packs, male and 24yrs old" in c_body["message_text"]
        assert len(c_body["whatsapp_digits"]) >= 10

        # 4. Before donor accepts, live locations are NOT shared
        before = client.get(f"/api/hub/request-session/{req_id}").json()
        assert before["location_sharing_active"] is False
        assert before["shared_locations"] is None

        # 5. Donor accepts -> mutual location sharing becomes active
        accepted = client.post(
            "/api/hub/donor-decision",
            json={
                "request_id": req_id,
                "donor_id": chosen["donor_id"],
                "decision": "accept",
            },
        ).json()
        assert accepted["location_sharing_active"] is True
        assert accepted["shared_locations"] is not None
        assert accepted["shared_locations"]["requester"]["latitude"] == 15.0

        # 6. User clicks 'Blood Accepted' -> location sharing ends immediately
        ended = client.post(
            "/api/hub/complete-blood-accepted",
            json={"request_id": req_id},
        )
        assert ended.status_code == 200
        assert ended.json()["location_sharing_active"] is False

        after = client.get(f"/api/hub/request-session/{req_id}").json()
        assert after["location_sharing_active"] is False
        assert after["shared_locations"] is None
        assert after["request_status"] == "fulfilled"

        # 7. Settings drawer Issue reporting saves & lists issues
        issue_res = client.post(
            "/api/hub/issues",
            json={
                "reporter_name": "Mobile Tester",
                "description": "Map pin loaded slightly slowly on 3G.",
            },
        )
        assert issue_res.status_code == 201
        issues_list = client.get("/api/hub/issues").json()
        assert any("Map pin loaded" in item["description"] for item in issues_list)


def test_platform_signup_10_field_request_tracking_find_donors_whatsapp_and_badges(
    temp_db_path: Path,
) -> None:
    from datetime import datetime, timedelta, timezone

    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        # 1. Sign up Requester & Donor via /api/platform/signup
        req_signup = client.post(
            "/api/platform/signup",
            json={
                "name": "Meera Requester",
                "email": "meera.req@example.com",
                "phone": "+919870011223",
                "password": TEST_PW,
                "confirm_password": TEST_PW,
                "gender": "female",
                "blood_group": "A+",
                "city": "Bengaluru",
                "location_consent": True,
                "latitude": 12.9716,
                "longitude": 77.5946,
            },
        )
        assert req_signup.status_code == 201
        req_hdr = {"Authorization": f"Bearer {req_signup.json()['access_token']}"}

        don_signup = client.post(
            "/api/platform/signup",
            json={
                "name": "Vikram Volunteer",
                "email": "vikram.don@example.com",
                "phone": "+919870099887",
                "password": TEST_PW,
                "confirm_password": TEST_PW,
                "gender": "male",
                "blood_group": "O-",
                "city": "Bengaluru",
                "location_consent": True,
                "latitude": 12.9750,
                "longitude": 77.5980,
            },
        )
        assert don_signup.status_code == 201

        # 2. Forgot Password + Reset Password flow
        fp = client.post(
            "/api/platform/forgot-password",
            json={"email": "vikram.don@example.com"},
        )
        assert fp.status_code == 200
        reset_tok = fp.json()["reset_token"]
        assert reset_tok is not None

        new_pw = "NewSafe#2027"
        rp = client.post(
            "/api/platform/reset-password",
            json={
                "token": reset_tok,
                "new_password": new_pw,
                "confirm_password": new_pw,
            },
        )
        assert rp.status_code == 200

        don_login = client.post(
            "/auth/login",
            json={"email": "vikram.don@example.com", "password": new_pw},
        )
        assert don_login.status_code == 200
        don_hdr = {"Authorization": f"Bearer {don_login.json()['access_token']}"}

        # 3. Donor registers in Donate Your Blood section
        don_reg = client.post(
            "/api/platform/donor-register",
            headers=don_hdr,
            json={
                "full_name": "Vikram Volunteer",
                "age": 27,
                "blood_group": "O-",
                "gender": "male",
                "phone": "+919870099887",
                "city": "Bengaluru",
                "latitude": 12.9750,
                "longitude": 77.5980,
                "last_donation_date": None,
                "available": True,
                "contact_consent": True,
            },
        )
        assert don_reg.status_code == 200
        donor_id = don_reg.json()["donor_id"]

        # 4. Requester submits 10-field Emergency Blood Request (manual hospital fallback)
        future_iso = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
        er_res = client.post(
            "/api/platform/emergency-requests",
            headers=req_hdr,
            json={
                "patient_name": "Arjun Patient",
                "patient_age": 34,
                "patient_gender": "Male",
                "blood_group": "A+",
                "units_needed": 2,
                "hospital_id": None,
                "manual_hospital_name": "Sunrise Trauma Care Hospital",
                "hospital_location": "MG Road, Bengaluru",
                "contact_phone": "+919870011223",
                "emergency_description": "Urgent surgery requiring 2 units of packed RBCs.",
                "required_at": future_iso,
                "urgency": "critical",
                "latitude": 12.9716,
                "longitude": 77.5946,
            },
        )
        assert er_res.status_code == 201
        er_body = er_res.json()
        req_id = er_body["request"]["id"]
        assert er_body["request"]["request_code"].startswith("REQ-")
        assert "URGENT BLOOD REQUIREMENT" in er_body["summary_text"]
        assert er_body["notified_donors_count"] >= 1

        # 5. Donor receives in-app notification & marks read
        notifs = client.get("/api/platform/notifications", headers=don_hdr).json()
        assert notifs["unread_count"] >= 1
        assert (
            client.post("/api/platform/notifications/read-all", headers=don_hdr).status_code
            == 200
        )

        # 6. Find Donors within 5 km — privacy-safe (no phone, offset approx coordinates)
        fd_res = client.get(
            "/api/platform/find-donors?blood_group=A%2B&latitude=12.9716&longitude=77.5946&radius_km=5.0"
        )
        assert fd_res.status_code == 200
        found = fd_res.json()["donors"]
        assert len(found) == 1
        card = found[0]
        assert "phone" not in card
        assert card["approx_latitude"] != 12.9750
        assert card["can_contact_whatsapp"] is True
        assert card["packs_donated"] >= 1
        assert card["liters_provided"] == round(card["packs_donated"] * 0.45, 2)
        assert 1.0 <= card["availability_rating"] <= 5.0
        assert len(card["donor_nature"]) > 0
        assert len(card["description"]) > 0
        assert len(card["donor_review"]) > 0
        assert card["estimated_minutes"] >= 3
        assert card["traffic_status"] in ("Heavy Area Traffic", "Moderate Traffic", "Clear Roads")

        # Update donor review, nature & availability rating
        rev_res = client.post(
            f"/api/platform/donors/{donor_id}/review",
            headers=req_hdr,
            json={
                "availability_rating": 4.9,
                "donor_nature": "Sarcastic but Helpful",
                "donor_review": "Made a sarcastic joke in traffic, arrived in 12 mins and donated!",
            },
        )
        assert rev_res.status_code == 200
        assert rev_res.json()["donor_nature"] == "Sarcastic but Helpful"

        # 7. WhatsApp routing to the matched donor's own 10-digit number with Accept / Reject responder link
        wa_res = client.post(
            "/api/platform/contact-whatsapp",
            headers=req_hdr,
            json={
                "donor_id": donor_id,
                "request_id": req_id,
                "blood_group": "A+",
                "units_needed": 2,
                "patient_age": 34,
                "hospital_name": "Sunrise Trauma Care Hospital",
                "hospital_location": "MG Road, Bengaluru",
                "origin_url": "http://localhost:8000",
            },
        )
        assert wa_res.status_code == 200
        wa_body = wa_res.json()
        assert wa_body["whatsapp_url"].startswith("https://wa.me/919870099887?text=")
        assert wa_body["delivery"] == "manual"
        assert "http" not in wa_body["prefilled_message"]
        assert "respond_url" not in wa_body

        # 8. Donor accepts emergency request -> Requester marks Request Fulfilled -> Verified Badge earned
        resp_res = client.post(
            f"/api/platform/donor-respond/{req_id}?action=accept",
            headers=don_hdr,
        )
        assert resp_res.status_code == 200
        assert resp_res.json()["tracking_stage"] == "Donation Coordinated"

        fulfill_track = client.patch(
            f"/api/platform/requests/{req_id}/tracking",
            headers=req_hdr,
            json={"tracking_stage": "Request Fulfilled"},
        )
        assert fulfill_track.status_code == 200
        assert fulfill_track.json()["status"] == "fulfilled"

        # 9. Verify Donor Dashboard shows verified donation, times_contacted=1, and earned First-Time Donor badge
        dd = client.get("/api/platform/donor-dashboard", headers=don_hdr).json()
        assert dd["registered"] is True
        assert dd["profile"]["times_contacted"] == 1
        assert dd["profile"]["verified_donations_count"] == 1
        first_badge = next(b for b in dd["badges"] if b["key"] == "first_time")
        assert first_badge["earned"] is True

        # 10. Real database statistics reflect fulfilled request and registered donor
        dash = client.get("/api/platform/dashboard").json()
        assert dash["stats"]["fulfilled_requests"] == 1
        assert dash["stats"]["total_registered_donors"] == 1


def test_india_91_binary_gender_24h_session_auto_hospital_and_saved_profile_request(
    temp_db_path: Path,
) -> None:
    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        # 1. Non-binary / missing gender & non-10-digit mobile are rejected on platform signup
        bad_gender = client.post(
            "/api/platform/signup",
            json={
                "name": "Invalid Gender User",
                "email": "badg@example.com",
                "phone": "7348261905",
                "password": TEST_PW,
                "confirm_password": TEST_PW,
                "age": 23,
                "gender": "other",
                "blood_group": "B+",
                "city": "Mumbai",
                "location_consent": True,
            },
        )
        assert bad_gender.status_code == 422

        bad_phone = client.post(
            "/api/platform/signup",
            json={
                "name": "Bad Phone User",
                "email": "badp@example.com",
                "phone": "+14155550199",
                "password": TEST_PW,
                "confirm_password": TEST_PW,
                "age": 23,
                "gender": "male",
                "blood_group": "B+",
                "city": "Mumbai",
                "location_consent": True,
            },
        )
        assert bad_phone.status_code == 422

        # 2. Valid 10-digit Indian mobile auto-normalizes to +91 and issues >=24h session
        signup = client.post(
            "/api/platform/signup",
            json={
                "name": "Kavya Nair",
                "email": "kavya@example.com",
                "phone": "9845012345",
                "password": TEST_PW,
                "confirm_password": TEST_PW,
                "age": 26,
                "gender": "female",
                "blood_group": "B+",
                "city": "Bengaluru",
                "location_consent": True,
                "latitude": 12.9716,
                "longitude": 77.5946,
            },
        )
        assert signup.status_code == 201
        s_body = signup.json()
        assert s_body["expires_in"] >= 86400  # >= 24 hours
        assert s_body["user"]["phone"] == "+919845012345"
        assert s_body["user"]["phone_digits"] == "9845012345"
        assert s_body["user"]["age"] == 26
        assert s_body["user"]["gender"] == "female"
        hdr = {"Authorization": f"Bearer {s_body['access_token']}"}

        # 3. Auto-suggest nearest hospital endpoint works without manual input
        sug = client.get("/api/platform/suggest-hospital?latitude=12.9716&longitude=77.5946")
        assert sug.status_code == 200
        assert sug.json()["suggested"] is not None

        # 4. Submit emergency request with the patient's details entered in the form (never copied from the requester's profile)
        er = client.post(
            "/api/platform/emergency-requests",
            headers=hdr,
            json={"blood_group": "O+", "patient_age": 26, "patient_gender": "female",
                "patient_name": "Kavya Nair",
                "units_needed": 4,
                "latitude": 12.9716,
                "longitude": 77.5946,
            },
        )
        assert er.status_code == 201
        er_data = er.json()
        req_card = er_data["request"]
        assert req_card["patient_name"] == "Kavya Nair"
        assert req_card["patient_age"] == 26
        assert req_card["patient_gender"] == "female"
        # The blood group entered on the form is used. The requester profile (B+) is not.
        assert req_card["blood_group"] == "O+"
        assert req_card["units_needed"] == 4
        assert "Kavya Nair" in req_card["emergency_description"]
        assert "4 pack(s)" in req_card["emergency_description"]
        assert "O+" in req_card["emergency_description"]
        assert "26 yrs" in req_card["emergency_description"]
        assert "Female" in req_card["emergency_description"]

        # 5. One-tap donor activation also reuses saved login details without asking again
        don = client.post(
            "/api/platform/donor-register",
            headers=hdr,
            json={
                "latitude": 12.9720,
                "longitude": 77.5950,
                "available": True,
                "contact_consent": True,
            },
        )
        assert don.status_code == 200
        dd = client.get("/api/platform/donor-dashboard", headers=hdr).json()
        assert dd["registered"] is True
        assert dd["profile"]["full_name"] == "Kavya Nair"
        assert dd["profile"]["blood_group"] == "B+"
        assert dd["profile"]["gender"] == "female"


def test_pre_deploy_five_critical_flows_and_random_10digit_numbers(
    temp_db_path: Path,
) -> None:
    """Comprehensive pre-deployment safety verification across all 5 critical flows + random 10-digit numbers."""
    import re
    import secrets

    phone_e164_re = re.compile(r"^\+91[6-9]\d{9}$")

    def _rand_10() -> str:
        return f"{secrets.choice('6789')}{secrets.randbelow(1_000_000_000):09d}"

    settings = Settings(app_env="testing", database_path=temp_db_path)
    with TestClient(create_app(settings)) as client:
        # 0. Verify random 10-digit phone generation across demo seed + batch generator
        assert client.post("/demo/seed").status_code == 200
        assert (
            client.post("/api/hub/generate-demo", json={"mode": "add_batch"}).status_code
            == 200
        )
        overview = client.get("/api/hub/overview").json()
        donor_phones = [d["phone"] for d in overview["donors"]]
        assert len(donor_phones) == 44
        assert len(set(donor_phones)) == 44  # 100% unique random numbers
        for ph in donor_phones:
            assert phone_e164_re.match(ph), f"Invalid random phone format: {ph}"
            assert "8971371152" not in ph
            assert not ph.startswith("+9198450100")

        # 1. FLOW 1 — Donor Registration, Logout & Login with random 10-digit numbers
        d1_ten = _rand_10()
        d2_ten = _rand_10()
        d3_incompat_ten = _rand_10()
        req_ten = _rand_10()
        while len({d1_ten, d2_ten, d3_incompat_ten, req_ten}) < 4:
            d2_ten = _rand_10()
            d3_incompat_ten = _rand_10()
            req_ten = _rand_10()

        # Center at remote test coordinates (18.5204, 73.8567 - Pune) away from Bengaluru demo pins
        lat0, lon0 = 18.5204, 73.8567

        d1_signup = client.post(
            "/api/platform/signup",
            json={
                "name": "Aarav O-Neg Donor",
                "email": "aarav.oneg@example.com",
                "phone": d1_ten,
                "password": TEST_PW,
                "confirm_password": TEST_PW,
                "age": 28,
                "gender": "male",
                "blood_group": "O-",
                "city": "Pune",
                "location_consent": True,
                "latitude": lat0 + 0.010,  # ~1.1 km away (inside 5 km)
                "longitude": lon0 + 0.010,
            },
        )
        assert d1_signup.status_code == 201
        d1_tok = d1_signup.json()["access_token"]
        assert client.post("/auth/logout", headers={"Authorization": f"Bearer {d1_tok}"}).status_code == 200

        # Re-login and activate Donor 1
        d1_login = client.post(
            "/auth/login",
            json={"email": "aarav.oneg@example.com", "password": TEST_PW},
        )
        assert d1_login.status_code == 200
        d1_hdr = {"Authorization": f"Bearer {d1_login.json()['access_token']}"}
        d1_reg = client.post(
            "/api/platform/donor-register",
            headers=d1_hdr,
            json={
                "latitude": lat0 + 0.010,
                "longitude": lon0 + 0.010,
                "available": True,
                "contact_consent": True,
            },
        )
        assert d1_reg.status_code == 200
        d1_id = d1_reg.json()["donor_id"]

        # Second compatible donor (A+, ~2.2 km away) to test rejection without killing Donor 1's live location
        d2_signup = client.post(
            "/api/platform/signup",
            json={
                "name": "Diya A-Pos Donor",
                "email": "diya.apos@example.com",
                "phone": d2_ten,
                "password": TEST_PW,
                "confirm_password": TEST_PW,
                "age": 25,
                "gender": "female",
                "blood_group": "A+",
                "city": "Pune",
                "location_consent": True,
                "latitude": lat0 + 0.018,
                "longitude": lon0 + 0.012,
            },
        )
        assert d2_signup.status_code == 201
        d2_hdr = {"Authorization": f"Bearer {d2_signup.json()['access_token']}"}
        d2_id = client.post(
            "/api/platform/donor-register",
            headers=d2_hdr,
            json={
                "latitude": lat0 + 0.018,
                "longitude": lon0 + 0.012,
                "available": True,
                "contact_consent": True,
            },
        ).json()["donor_id"]

        # Incompatible donor (B+, ~0.9 km away) — must NEVER match A+ recipient or receive WhatsApp for A+
        d3_signup = client.post(
            "/api/platform/signup",
            json={
                "name": "Kabir B-Pos Incompatible",
                "email": "kabir.bpos@example.com",
                "phone": d3_incompat_ten,
                "password": TEST_PW,
                "confirm_password": TEST_PW,
                "age": 30,
                "gender": "male",
                "blood_group": "B+",
                "city": "Pune",
                "location_consent": True,
                "latitude": lat0 + 0.005,
                "longitude": lon0 + 0.005,
            },
        )
        assert d3_signup.status_code == 201
        d3_hdr = {"Authorization": f"Bearer {d3_signup.json()['access_token']}"}
        d3_id = client.post(
            "/api/platform/donor-register",
            headers=d3_hdr,
            json={
                "latitude": lat0 + 0.005,
                "longitude": lon0 + 0.005,
                "available": True,
                "contact_consent": True,
            },
        ).json()["donor_id"]

        # 2. FLOW 2 — Hospital Blood Request Creation & Validation
        req_signup = client.post(
            "/api/platform/signup",
            json={
                "name": "Neha Patient",
                "email": "neha.patient@example.com",
                "phone": req_ten,
                "password": TEST_PW,
                "confirm_password": TEST_PW,
                "age": 29,
                "gender": "female",
                "blood_group": "A+",
                "city": "Pune",
                "location_consent": True,
                "latitude": lat0,
                "longitude": lon0,
            },
        )
        assert req_signup.status_code == 201
        req_hdr = {"Authorization": f"Bearer {req_signup.json()['access_token']}"}

        er_res = client.post(
            "/api/platform/emergency-requests",
            headers=req_hdr,
            json={"patient_age": 40, "patient_gender": "male", 
                "blood_group": "A+",
                "units_needed": 2,
                "manual_hospital_name": "Pune Trauma & Cardiac Institute",
                "hospital_location": "Shivajinagar, Pune",
                "latitude": lat0,
                "longitude": lon0,
            },
        )
        assert er_res.status_code == 201
        req_id = er_res.json()["request"]["id"]
        assert er_res.json()["notified_donors_count"] == 2  # d1 (O-) and d2 (A+), NOT d3 (B+)

        # 3. FLOW 3 — GPS-Based Donor Matching & Privacy Protection
        gps_5km = client.get(
            f"/api/platform/find-donors?blood_group=A%2B&latitude={lat0}&longitude={lon0}&radius_km=5.0"
        )
        assert gps_5km.status_code == 200
        matched_cards = gps_5km.json()["donors"]
        matched_ids = [c["donor_id"] for c in matched_cards]
        assert d1_id in matched_ids and d2_id in matched_ids
        assert d3_id not in matched_ids  # Incompatible B+ strictly excluded
        for card in matched_cards:
            assert "phone" not in card  # Phone kept private on discovery cards
            assert card["approximate_distance_km"] <= 5.0

        # 4. FLOW 4 — WhatsApp Routing, Incompatible Guard, Acceptance & Multi-Donor Rejection Guard
        # Attempting to WhatsApp incompatible B+ donor for an A+ need MUST fail with 400
        bad_wa = client.post(
            "/api/platform/contact-whatsapp",
            headers=req_hdr,
            json={
                "donor_id": d3_id,
                "request_id": req_id,
                "blood_group": "A+",
                "units_needed": 2,
                "latitude": lat0,
                "longitude": lon0,
            },
        )
        assert bad_wa.status_code == 400

        # Contacting Donor 1 & Donor 2 routes strictly to each donor's own 10-digit WhatsApp number
        wa1 = client.post(
            "/api/platform/contact-whatsapp",
            headers=req_hdr,
            json={
                "donor_id": d1_id,
                "request_id": req_id,
                "blood_group": "A+",
                "units_needed": 2,
                "latitude": lat0,
                "longitude": lon0,
            },
        )
        assert wa1.status_code == 200
        assert wa1.json()["whatsapp_url"].startswith(f"https://wa.me/91{d1_ten}?text=")

        wa2 = client.post(
            "/api/platform/contact-whatsapp",
            headers=req_hdr,
            json={
                "donor_id": d2_id,
                "request_id": req_id,
                "blood_group": "A+",
                "units_needed": 2,
                "latitude": lat0,
                "longitude": lon0,
            },
        )
        assert wa2.status_code == 200
        assert wa2.json()["whatsapp_url"].startswith(f"https://wa.me/91{d2_ten}?text=")

        # 5. FLOW 5 — Live Location Sharing Lifecycle (Before Accept -> Accept -> Other Decline -> Complete)
        sess_before = client.get(f"/api/hub/request-session/{req_id}").json()
        assert sess_before["location_sharing_active"] is False
        assert sess_before["shared_locations"] is None

        # Donor 1 clicks ACCEPT via WhatsApp responder link
        acc_res = client.post(
            "/api/hub/donor-decision",
            json={"request_id": req_id, "donor_id": d1_id, "decision": "accept"},
        )
        assert acc_res.status_code == 200
        assert acc_res.json()["location_sharing_active"] is True
        assert acc_res.json()["shared_locations"]["donor"]["phone"] == f"+91{d1_ten}"
        assert acc_res.json()["shared_locations"]["requester"]["latitude"] == lat0

        # Donor 2 clicks DECLINE — MUST NOT turn off Donor 1's active live location sharing!
        dec_res = client.post(
            "/api/hub/donor-decision",
            json={"request_id": req_id, "donor_id": d2_id, "decision": "decline"},
        )
        assert dec_res.status_code == 200
        sess_still_live = client.get(f"/api/hub/request-session/{req_id}").json()
        assert sess_still_live["location_sharing_active"] is True
        assert sess_still_live["shared_locations"]["donor"]["name"] == "Aarav O-Neg Donor"

        # Requester clicks 'Blood Accepted' -> terminates live location sharing & credits Donor 1
        fin_res = client.post(
            "/api/hub/complete-blood-accepted",
            json={"request_id": req_id},
        )
        assert fin_res.status_code == 200
        assert fin_res.json()["location_sharing_active"] is False

        sess_after = client.get(f"/api/hub/request-session/{req_id}").json()
        assert sess_after["location_sharing_active"] is False
        assert sess_after["shared_locations"] is None
        assert sess_after["request_status"] == "fulfilled"

        d1_dash = client.get("/api/platform/donor-dashboard", headers=d1_hdr).json()
        assert d1_dash["profile"]["verified_donations_count"] == 1





