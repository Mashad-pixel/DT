# Blood Donor Match (Vitalink)

A local-first web platform that helps hospitals find blood donors quickly during urgent shortages. A hospital posts an urgent request, and the system returns donors who are **blood-group compatible**, **eligible to donate today**, and **within the search radius**, ranked by distance. Donors can accept or decline requests, and the public website supports emergency requests without an account.

Built with FastAPI, SQLAlchemy 2.x, and SQLite. The frontend is plain HTML, CSS, and JavaScript served by the same application.

> **Disclaimer:** This application screens for blood-group compatibility and preliminary eligibility only. It does not clear anyone to donate. All donors must complete medical screening at a licensed blood donation centre or hospital.

---

## Features

- **Three roles:** donors, hospitals, and administrators, with strict role separation.
- **Donor profiles:** blood group, sex, date of birth, weight, location, last donation date, temporary deferral, and availability.
- **Preliminary eligibility:** an explained result listing every rule a donor fails, plus the next eligible date.
- **Hospital profiles and urgent requests:** post a request, view matched donors and their responses, update units fulfilled, or close the request.
- **Donor inbox:** donors see requests they have been matched to, and can accept, decline, or cancel.
- **Matching engine:** compatibility, eligibility, availability, a 24-hour commitment cooldown, radius search with automatic expansion, and ranking.
- **Public website hub:** ask for blood, register as a donor, search nearby donors and blood banks, and track emergency requests. Includes a demo data generator.
- **Live location sharing (emergency flow):** when a donor accepts an emergency request, the requester and donor see each other's coordinates until the request is marked as accepted.
- **Issue reports:** a feedback form that stores user-reported problems.

---

## Needed-by Time, Source, Proof of Need and Recurring Needs

- **When is it needed?** Requests can be needed within 6 hours, tomorrow at 9 AM, or at a chosen date and time. Donors are checked for eligibility on the day the blood is needed.
- **Where should it come from?** Blood bank or donors (default), blood bank only (no donor alerts), or donors only.
- **Proof of need.** Upload a prescription, referral letter or bill (PDF, JPG or PNG, up to 5 MB). Files are checked by type and signature and stored in `data/proofs/` (or `PROOF_STORAGE_DIR`), never on the public website. Administrators verify or reject them. Rejecting closes the request and withdraws it from donors who were alerted.
- **Recurring plans.** A hospital can plan a standing need, such as regular transfusions: units per session, a repeat interval in days, and a number of sessions or an end date. Sessions are created about 7 days before each date. Each session checks donor eligibility on its own date, so the same donor is not asked again too soon. Plan times are India Standard Time.

Before production, decide where proof files are kept. On Render's free plan the disk is temporary and files are lost on restart. Use a persistent disk or external private storage.

## Technology Stack

| Area | Technology |
|------|-----------|
| Backend | Python 3.11+, FastAPI, Uvicorn |
| Database | SQLite 3 via SQLAlchemy 2.x (file-based, no separate server) |
| Validation | Pydantic 2.x, pydantic-settings |
| Password hashing | Passlib with Argon2id (`argon2-cffi`) |
| Authentication | JWT (`python-jose`, HS256, 48-hour access tokens by default) with server-side session tracking |
| Frontend | HTML, CSS, vanilla JavaScript |
| Maps | Leaflet with OpenStreetMap tiles |
| Testing | pytest, FastAPI TestClient (`httpx`) |

---

## Project Structure

```
DT-main/
├── app/
│   ├── main.py                  # FastAPI app factory, startup, error handling, routes
│   ├── config.py                # Settings loaded from .env with validation
│   ├── database.py              # SQLite engine, sessions, and safe initialization
│   ├── migrate.py               # Non-destructive schema migrations
│   ├── models.py                # SQLAlchemy models, constraints, and role triggers
│   ├── schemas.py               # Pydantic request and response models
│   ├── routers/
│   │   ├── auth.py              # Register, login, logout, current user
│   │   ├── donors.py            # Donor profile, eligibility, availability, inbox
│   │   ├── hospitals.py         # Hospital profile and location
│   │   ├── requests.py          # Urgent blood requests and donor responses
│   │   └── public_hub.py        # Public website API (/api/hub)
│   ├── security/
│   │   ├── jwt.py               # Token creation and verification
│   │   ├── passwords.py         # Argon2id hashing
│   │   ├── dependencies.py      # Current-user and role dependencies
│   │   ├── rate_limit.py        # Sliding-window login rate limiter
│   │   └── create_admin.py      # Command-line administrator creation
│   └── services/
│       ├── compatibility.py     # Blood-group compatibility rules
│       ├── eligibility.py       # Donor eligibility rules
│       ├── geo.py               # Distance calculation and bounding boxes
│       ├── matching.py          # Donor matching pipeline
│       ├── request_service.py   # Request creation, matching, and responses
│       ├── profile_service.py   # Donor and hospital profile logic
│       └── auth_service.py      # Registration, login, and lockout logic
├── frontend/
│   ├── index.html               # Single-page website (served at /, /donor, /hospital)
│   ├── app.js
│   └── styles.css
├── tests/                       # Automated test suite
├── seed.py                      # Demo hospitals, donors, and requests
├── requirements.txt
├── render.yaml                  # Render deployment blueprint
├── .env.example                 # Configuration template
└── .gitignore
```

---

## Quick Start (Windows PowerShell)

```powershell
# 1. Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
python -m pip install -r requirements.txt

# 3. Create a local .env file with a generated secret (skip if .env already exists)
$secret = python -c "import secrets; print(secrets.token_urlsafe(48))"
if (-not (Test-Path .env)) {
    (Get-Content .env.example) -replace 'replace-with-local-random-secret-key', $secret | Set-Content -Encoding UTF8 .env
}

# 4. Apply database migrations (non-destructive)
python -m app.migrate

# 5. Start the server
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# 6. Run the test suite (uses isolated temporary databases)
pytest -v
```

On macOS or Linux, replace the activation and secret-generation lines with the usual equivalents (`source .venv/bin/activate`, and `cp .env.example .env` followed by editing `SECRET_KEY`).

### Where to open the app

| URL | What it is |
|-----|-----------|
| http://127.0.0.1:8000/ | Public website |
| http://127.0.0.1:8000/donor | Donor view of the website |
| http://127.0.0.1:8000/hospital | Hospital view of the website |
| http://127.0.0.1:8000/docs | Interactive Swagger UI |
| http://127.0.0.1:8000/redoc | ReDoc API reference |
| http://127.0.0.1:8000/health | Health check (API and database) |

---

## Configuration

Copy `.env.example` to `.env` and adjust as needed. `.env` is git-ignored and must never be committed.

| Variable | Default | Purpose |
|----------|---------|---------|
| `APP_ENV` | `development` | `development`, `testing`, or `production` |
| `DEBUG` | `false` | Enables SQL echo logging when `true` |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | Local bind address and port |
| `DATABASE_PATH` | `data/blood_donor_match.db` | SQLite file, relative to the project root |
| `SECRET_KEY` | *(required)* | JWT signing secret, at least 32 characters. Placeholder values are rejected at startup |
| `JWT_ALGORITHM` | `HS256` | Only `HS256` is supported |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `2880` | Access token lifetime (48 hours by default) |
| `PUBLIC_BASE_URL` | *(empty)* | Public address of the deployment, for example `https://your-app.onrender.com` |
| `WHATSAPP_ACCESS_TOKEN` | *(empty)* | WhatsApp Cloud API token. Leave empty to stay fully local |
| `WHATSAPP_PHONE_NUMBER_ID` | *(empty)* | Phone number ID from Meta's WhatsApp Manager |
| `WHATSAPP_APP_SECRET` | *(empty)* | Meta app secret, used to verify webhook signatures |
| `WHATSAPP_VERIFY_TOKEN` | *(empty)* | Any random string you also enter in Meta when subscribing the webhook |
| `WHATSAPP_EMERGENCY_TEMPLATE` | `blood_need_accept_reject` | Name of the approved template with Accept and Reject buttons |
| `WHATSAPP_TEMPLATE_LANGUAGE` | `en` | Language code of that template |
| `MAX_FAILED_LOGIN_ATTEMPTS` | `5` | Failed logins before a temporary lockout |
| `ACCOUNT_LOCKOUT_MINUTES` | `15` | Length of the lockout |
| `ENABLE_DEMO_DATA` | *(on in development, off in production)* | Load demo accounts and sample data. Set `true` to demo production, `false` to turn off |
| `DEMO_TEST_PHONE` | *(empty)* | Indian mobile for WhatsApp testing; assigned to the demo donor only |
| `LOGIN_RATE_LIMIT_ATTEMPTS` | `10` | Login attempts allowed per window |
| `LOGIN_RATE_LIMIT_WINDOW_SECONDS` | `60` | Rate-limit window length |

---

Settings for proof of need: `PROOF_STORAGE_DIR` (default `data/proofs`) and `PROOF_MAX_BYTES` (default 5 MB, between 64 KB and 20 MB).

## Database

- The SQLite file is created automatically at `data/blood_donor_match.db` on first start.
- Schema changes are applied by `python -m app.migrate`, and also on each startup. Migrations only add tables and columns. They never drop tables or delete records.
- Foreign keys are enforced, and triggers prevent changing a user's role after creation.
- Back up the `data/` folder before upgrading, and never run tests against your real database (the test suite uses temporary files).

---

## Demo Data

Demo data is controlled by one setting, `ENABLE_DEMO_DATA`:

- **Local development (default):** on. The server loads the demo dataset at startup, before the first request, so the site is never empty. It adds only what is missing, so it is safe to restart.
- **Production (default):** off. Nothing is seeded and the demo endpoints return 404.
- **Override:** set `ENABLE_DEMO_DATA=true` to demonstrate a production deployment, or `false` to run any environment with no sample data.

For WhatsApp testing, set `DEMO_TEST_PHONE` in your local `.env` to an Indian mobile number. The demo donor (Aarav Kulkarni) then uses that number, so invitations you send to the demo donor reach your phone. The number is never written into the source code. Unset, the demo donor gets a random number.

A ready-made database with the demo dataset is included at `data/blood_donor_match.db`, so the demo works as soon as the project is unzipped. Startup only adds demo records that are missing and never changes what is already there. To start again from the original demo data, stop the server, delete `data/blood_donor_match.db`, and start it once more.

The dataset contains 6 hospitals, 36 donors across all eight blood groups, and 6 urgent blood requests. The sign-in screen shows the demo accounts as one-click buttons whenever demo data is on.

Demo accounts (both use the same password):

| Role | Email | Password |
|------|-------|----------|
| Hospital | `hospital@bloodmatch.org` | `DemoUser#2026` |
| Donor | `donor@bloodmatch.org` | `DemoUser#2026` |

You can also seed or add data at any time:

- `POST /demo/seed` loads the base dataset if it is missing (safe to repeat).
- `GET /demo/status` reports whether demo data is on and lists the demo accounts.
- `POST /api/hub/generate-demo` adds a fresh batch of donors and requests near a chosen location.

**Change or remove the demo accounts before any public deployment.**

---

## Creating an Administrator

Administrators cannot be created through the public registration API. Use the command-line tool instead (see `app/security/create_admin.py` for the arguments it asks for).

---

## Matching Rules

### Blood-group compatibility (red-cell transfusion)

Each row is the **recipient** group. The values are the **donor** groups that can give to it.

| Recipient | Can receive from |
|-----------|------------------|
| O− | O− |
| O+ | O−, O+ |
| A− | O−, A− |
| A+ | O−, O+, A−, A+ |
| B− | O−, B− |
| B+ | O−, O+, B−, B+ |
| AB− | O−, A−, B−, AB− |
| AB+ | All eight groups |

### Donor eligibility (preliminary)

A donor is eligible only when every rule passes. The API lists every rule that fails.

| Rule | Value |
|------|-------|
| Age | 18 to 65 years inclusive |
| Weight | At least 50 kg |
| Waiting period after last donation | 90 days (male), 120 days (female). The day the wait ends counts as eligible |
| Temporary deferral | Blocked while today is before `deferred_until`; eligible from that date |
| Availability | Donor must have availability turned on |
| Commitment cooldown | A donor who accepted an open request, or accepted one within the last 24 hours, is not matched again |

These values live in `app/services/eligibility.py` and `app/services/matching.py`. Confirm them against the guideline your blood bank follows.

### Matching pipeline

1. Pre-filter in SQL: active donor accounts, available donors, compatible blood groups, and a bounding box around the request.
2. Apply the eligibility and cooldown rules in Python.
3. Keep donors within the request's radius.
4. If fewer than 5 donors match and the radius is under 25 km, search again up to 25 km.
5. Rank by distance, then by longest time since last donation (never-donated donors first). Return up to 20 donors.

The response records the effective radius and whether it was expanded.

---

## API Reference

### Authentication

| Method | Endpoint | Access | Purpose |
|--------|----------|--------|---------|
| `POST` | `/auth/register` | Public | Register a `donor` or `hospital` account (administrators cannot be self-registered) |
| `POST` | `/auth/login` | Public | Receive a JWT (48 hours by default). Rate-limited, with temporary lockout after repeated failures |
| `POST` | `/auth/logout` | Authenticated | Revoke the current session |
| `GET` | `/auth/me` | Authenticated | Current user's account details |

### Donor

| Method | Endpoint | Access | Purpose |
|--------|----------|--------|---------|
| `GET` | `/donors/me` | Donor | Own profile |
| `PUT` | `/donors/me` | Donor | Create or replace own profile (send all required fields) |
| `GET` | `/donors/me/eligibility` | Donor | Preliminary eligibility with reasons and next eligible date |
| `PATCH` | `/donors/me/availability` | Donor | Turn availability on or off |
| `GET` | `/donors/me/inbox` | Donor | Urgent requests matched to this donor |

### Hospital

| Method | Endpoint | Access | Purpose |
|--------|----------|--------|---------|
| `GET` | `/hospitals/me` | Hospital | Own profile |
| `PUT` | `/hospitals/me` | Hospital | Create or update name and location |
| `PATCH` | `/hospitals/me/location` | Hospital | Update coordinates |

Verification status is controlled by administrators and cannot be changed through these endpoints.

### Urgent blood requests

| Method | Endpoint | Access | Purpose |
|--------|----------|--------|---------|
| `POST` | `/requests` | Hospital | Post an urgent request and run matching |
| `GET` | `/requests` | Hospital | List own requests, newest first |
| `GET` | `/requests/{id}/matches` | Hospital | Matched donors and their response statuses |
| `PATCH` | `/requests/{id}` | Hospital | Update units fulfilled or close the request |
| `POST` | `/requests/{id}/respond` | Donor | Accept, decline, or cancel a matched request |

### System

| Method | Endpoint | Access | Purpose |
|--------|----------|--------|---------|
| `GET` | `/health` | Public | API and database check |
| `POST` | `/demo/seed` | Public | Load the base demo dataset if missing |

### Public website hub (`/api/hub`)

These endpoints support the website without an account. **See the security notes below before exposing them.**

| Method | Endpoint | Purpose |
|--------|----------|---------|
| `GET` | `/api/hub/overview` | Live statistics, requests, and the donor directory |
| `GET` | `/api/hub/search-donors` | Nearest compatible eligible donors, with excluded donors and reasons |
| `POST` | `/api/hub/ask-blood` | Post an urgent request from the website |
| `POST` | `/api/hub/donate-register` | Register a donor from the website and link to open requests |
| `POST` | `/api/hub/donate-fulfill` | Commit one unit from a donor to an open request |
| `POST` | `/api/hub/generate-demo` | Seed the demo dataset, or add a batch of demo donors and requests |
| `GET` | `/api/hub/search-banks` | Hospitals and blood banks within a radius (default 7 km) |
| `GET` | `/api/hub/donors-within-5km` | Compatible eligible donors within 5 km |
| `POST` | `/api/hub/emergency-contact-donor` | Create a tracked emergency request for one donor and build a WhatsApp message |
| `GET` | `/api/hub/request-session/{request_id}` | Emergency request status and shared locations (only while accepted) |
| `POST` | `/api/hub/donor-decision` | Invited donor accepts (starts location sharing) or declines an emergency request |
| `GET` / `POST` | `/api/whatsapp/webhook` | Meta webhook: verification handshake and signed Accept / Reject events |
| `POST` | `/api/hub/complete-blood-accepted` | Ends location sharing and marks the request fulfilled |
| `POST` / `GET` | `/api/hub/issues` | Submit or list user-reported issues |

Interactive documentation for every endpoint is at `/docs`.

---

### Needed-by, proof of need and recurring plans

| Method | Path | Who | Purpose |
|--------|------|-----|---------|
| `POST` | `/api/needs/requests/{id}/proof` | Request owner or admin | Upload a PDF, JPG or PNG proof of need (max `PROOF_MAX_BYTES`) |
| `GET` | `/api/needs/requests/{id}/proof` | Request owner or admin | Download the uploaded proof |
| `GET` | `/api/needs/admin/proofs?proof_status=submitted` | Admin | List proofs by status |
| `POST` | `/api/needs/admin/requests/{id}/proof-review` | Admin | `{"decision": "verify"}` or `{"decision": "reject", "note": "..."}` |
| `POST` | `/api/needs/plans` | Hospital | Create a recurring need plan |
| `GET` | `/api/needs/plans` | Hospital | List the hospital's plans (creates sessions that are due) |
| `PATCH` | `/api/needs/plans/{id}` | Hospital | `{"status": "paused" \| "active" \| "cancelled"}` |
| `POST` | `/api/needs/plans/{id}/materialize` | Hospital | Create sessions that are due now |
| `POST` | `/api/needs/admin/materialize-all` | Admin | For a scheduler: create due sessions for every active plan |

Request creation (`POST /requests` and `POST /api/platform/emergency-requests`) accepts `source_preference` (`bank`, `donor` or `either`) and a needed-by time (`required_at`).

## Security

- Passwords are hashed with Argon2id and never returned by any API.
- JWT access tokens expire after `ACCESS_TOKEN_EXPIRE_MINUTES` (48 hours by default). Each token is tied to a server-side session, so logout revokes it immediately.
- Login is rate-limited (HTTP 429) and temporarily locked after repeated failed attempts. Both are stored in SQLite.
- Users cannot change their own role, and the database rejects role changes.
- Each profile and request is accessed only through the logged-in user's own ID. Mismatched ID parameters are rejected with HTTP 403.
- Role-restricted routes return 403 for the wrong role and 401 when no valid token is sent.
- Validation errors never echo passwords or secrets back to the client.

---

## Testing

```powershell
pytest -v
```

The test suite covers:

- Authentication, sessions, lockout, and rate limiting
- Donor and hospital profiles, validation, and isolation between accounts
- Eligibility boundaries (age, weight, waiting periods, deferrals)
- Blood-group compatibility and matching, including radius expansion and the cooldown
- Urgent request workflow and donor responses
- Database initialization and schema integrity
- Frontend delivery

Every test uses a temporary database and never touches `data/blood_donor_match.db`.

---

## WhatsApp Accept / Reject Buttons

When an emergency request is sent to a donor, the donor receives a WhatsApp message with two buttons, **Accept** and **Reject**. Tapping a button records the answer inside WhatsApp, and the donor never opens the website. The requester sees the answer in the app.

### How it works

1. The server sends an approved **template** with two quick-reply buttons through the WhatsApp Business Cloud API.
2. Each button carries a signed payload that names the request, the donor and the action. A payload altered or forwarded to another phone is ignored.
3. Meta calls `POST /api/whatsapp/webhook`. The server checks Meta's `X-Hub-Signature-256` header, confirms the sender is the invited donor, and records the decision.
4. A typed `accept` or `reject` also works, matched to the donor's most recent pending invitation.

### Setup (once)

1. Create a Meta app with the WhatsApp product, and connect a WhatsApp Business number.
2. Create a **Utility** or **Marketing** template named `blood_need_accept_reject` in your chosen language. Use seven body variables in this order: patient (name, age, sex), blood group, packs and litres, hospital name, hospital location, reason, requester phone. Add two **Quick Reply** buttons, titled `Accept` and `Reject`. Meta must approve the template before it can be sent.
3. Fill in `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET` and `WHATSAPP_VERIFY_TOKEN`. On Render, add them under the service's environment settings.
4. In the Meta app, set the webhook callback URL to `https://<your-host>/api/whatsapp/webhook` with the verify token, and subscribe to the `messages` field.

If the Cloud API is not configured, or a send fails, the app returns a plain WhatsApp chat link with the message text and no website links.

### Security notes

- Button payloads are signed with the server's `SECRET_KEY`, so they cannot be forged or reused for another request.
- Webhook events without a valid Meta signature are rejected, and the webhook is disabled until `WHATSAPP_APP_SECRET` is set.
- Only donors who were invited to a request can accept or decline it, on the website or in WhatsApp.

---

## Deployment (Render)

`render.yaml` defines the web service:

- **Build command:** `pip install -r requirements.txt`
- **Start command:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- **Health check:** `/health`
- **Environment:** `APP_ENV=production`, and `SECRET_KEY` generated by Render

Before deploying:

1. Keep `ENABLE_DEMO_DATA` as `false` unless you are deliberately running a public demo, and change the demo accounts before any real use (see Demo Data).
2. Restrict or remove the public hub endpoints that expose personal data (see Known Limitations).
3. Check Render's documentation on file storage. SQLite data on a free instance may not persist across redeploys or restarts, so use a persistent disk or a hosted database for real use.

---

## Known Limitations and Security Notes

These matter before any real or public use:

- **Personal data is public.** `GET /api/hub/overview`, `GET /api/hub/search-donors`, `GET /api/hub/donors-within-5km`, and `GET /api/hub/request-session/{id}` return donor names, phone numbers, and locations without authentication. Donor location should only be shared after a donor accepts a request. These endpoints should require login and return only what each role needs.
- **Public write endpoints.** `POST /demo/seed`, `POST /api/hub/generate-demo`, `POST /api/hub/ask-blood`, `POST /api/hub/donate-register`, and `POST /api/hub/emergency-contact-donor` can be called by anyone and create records. Add authentication, rate limiting, and abuse protection before deployment.
- **Demo credentials.** The seeded accounts use a known password, so they are unsafe on any internet-facing deployment.
- **WhatsApp buttons need Meta's cloud.** Tappable Accept and Reject buttons are only possible through the WhatsApp Business Cloud API. Without the variables above, the app sends a plain chat link with no buttons, and the donor's reply is not processed automatically. There are no SMS or push notifications.
- **Not yet implemented:** hospital verification by administrators, blood-bank inventory, a native mobile app, and machine-learning response prediction.
- **Single-file database.** SQLite suits local use and small deployments, but is not designed for many concurrent writers.
- **Eligibility rules are configurable constants** and must be validated against your local guideline.

---

## Contributing

- Keep business logic in `app/services/` and free of FastAPI imports, so it can be tested without a server.
- Add or update tests for any change to compatibility, eligibility, matching, or request rules.
- Never commit `.env`, database files, or real personal data.

---

*Blood Donor Match screens for compatibility and preliminary eligibility. It does not replace medical assessment. Final screening always takes place at a licensed blood donation centre or hospital.*
