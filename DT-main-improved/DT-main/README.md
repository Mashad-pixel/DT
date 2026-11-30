# Blood Donor Match

FastAPI + SQLAlchemy 2.x + SQLite backend for matching urgent hospital blood requests with compatible, eligible donors nearby.

## Architecture & Security

- **Database Engine:** SQLite 3 (via SQLAlchemy 2.x) at `data/blood_donor_match.db` (created and migrated non-destructively on startup)
- **Password Hashing:** Passlib with **Argon2id** (`argon2-cffi`)
- **JWT Authentication:** `python-jose` (`HS256`, 30-minute access tokens) backed by server-side `auth_sessions` JTI tracking for real session revocation on logout
- **Abuse Protection:** Sliding-window login rate limiting (`429`) and SQLite-persisted temporary account lockout after repeated failed logins
- **Role-Based Authorization:** Strict role separation (`donor`, `hospital`, `admin`), immutable user roles, and protected CLI setup for administrators

## Local Setup (Windows PowerShell)

```powershell
# 1. Create and activate the virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
python -m pip install -r requirements.txt

# 3. Generate a strong JWT signing secret and create local .env (if not present)
$secret = python -c "import secrets; print(secrets.token_urlsafe(48))"
if (-not (Test-Path .env)) {
    (Get-Content .env.example) -replace 'replace-with-local-random-secret-key', $secret | Set-Content -Encoding UTF8 .env
}

# 4. Run non-destructive SQLite schema migrations
python -m app.migrate

# 5. Start the FastAPI server locally
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# 6. Run the full test suite (isolated temporary SQLite databases)
pytest -v
```

## Demo Data Safety

- Demo data is seeded automatically only in `development`, never in `production`.
- Demo phone numbers are randomized, deliberately non-routable placeholders beginning with `+91000`; the UI and API block calls and WhatsApp actions for these records.
- Demo-seeding endpoints are disabled in production.
- Do not use generated demo profiles as real donor or hospital records.
- If you already have an older local database containing the previous fixed demo contacts, remove that local demo database and reseed it to regenerate the demo records; the seed process intentionally does not overwrite existing account contact details.

## Render Deployment

- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- **Health Check Path:** `/health`
- **Environment Variables:** `APP_ENV=production` and a 32+ character `SECRET_KEY` (auto-configured if deploying via `render.yaml`)

## API Endpoints

| Method | Endpoint | Access | Purpose |
|--------|----------|--------|---------|
| `GET` | `/` | Public | Service status and documentation links |
| `GET` | `/health` | Public | API and SQLite connectivity check |
| `POST` | `/auth/register` | Public | Register a `donor` or `hospital` account |
| `POST` | `/auth/login` | Public | Authenticate and receive a 30-minute JWT |
| `POST` | `/auth/logout` | Authenticated | Revoke the current session JTI in SQLite |
| `GET` | `/auth/me` | Authenticated | Retrieve current authenticated user profile |
| `GET` | `/donors/me` | Donor | Get own donor profile |
| `PUT` | `/donors/me` | Donor | Create or replace own donor profile (upsert) |
| `GET` | `/donors/me/eligibility` | Donor | Preliminary eligibility with reasons (not medical clearance) |
| `PATCH` | `/donors/me/availability` | Donor | Enable or disable availability |
| `GET` | `/hospitals/me` | Hospital | Get own hospital profile |
| `PUT` | `/hospitals/me` | Hospital | Create or update own hospital profile |
| `PATCH` | `/hospitals/me/location` | Hospital | Update hospital coordinates |
| `GET` | `/docs` | Public | Interactive Swagger UI |
