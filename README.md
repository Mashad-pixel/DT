# DT
# Blood Donor Match

Local-first FastAPI + SQLAlchemy 2.x + SQLite backend for matching urgent hospital blood requests with compatible, eligible donors nearby.

## Local Storage & Security Architecture

All application data and authentication sessions stay strictly on your local machine:

- **Database Engine:** SQLite 3 (via SQLAlchemy 2.x) at `data/blood_donor_match.db`
- **Password Hashing:** Passlib with **Argon2id** (`argon2-cffi`)
- **JWT Authentication:** `python-jose` (`HS256`, 30-minute access tokens) backed by server-side `auth_sessions` JTI tracking for real session revocation on logout
- **Abuse Protection:** Sliding-window login rate limiting (`429`) and SQLite-persisted temporary account lockout after repeated failed logins
- **Role-Based Authorization:** Strict role separation (`donor`, `hospital`, `admin`), immutable user roles, and protected local CLI setup for administrators

## Windows PowerShell Setup & Commands

Run all commands from the `blood-donor-match` project directory:

```powershell
Set-Location .\blood-donor-match

# 1. Activate the virtual environment
.\.venv\Scripts\Activate.ps1

# 2. Install or update dependencies
python -m pip install -r requirements.txt

# 3. Generate a strong JWT signing secret and create local .env (if not present)
$secret = python -c "import secrets; print(secrets.token_urlsafe(48))"
if (-not (Test-Path .env)) {
    (Get-Content .env.example) -replace 'replace-with-local-random-secret-key', $secret | Set-Content -Encoding UTF8 .env
}

# 4. Run non-destructive SQLite schema migrations
python -m app.migrate

# 5. Optional: Create a local administrator account (interactive password prompt)
python -m app.security.create_admin --name "System Admin" --email "admin@example.com" --phone "+919876543210"

# 6. Start the FastAPI server
.\run-server.bat

# 7. Run all Step 1, 2 and 3 tests (isolated temporary SQLite databases)
pytest -v
```

If your terminal is in the workspace folder (`dt`), one level above
`blood-donor-match`, start the server with:

```powershell
.\blood-donor-match\run-server.bat
```

## API Endpoints

| Method | Endpoint | Access | Purpose |
|--------|----------|--------|---------|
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
