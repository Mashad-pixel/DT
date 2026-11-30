"""Comprehensive Step 2 tests for authentication, JWT sessions, lockout, and RBAC."""

import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

from fastapi import Depends
from fastapi.testclient import TestClient
from jose import jwt
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.database import build_session_factory, build_sqlite_engine
from app.main import create_app
from app.migrate import run_migrations
from app.models import AuthSession, User, UserRole
from app.security import (
    ensure_same_user_or_admin,
    require_admin,
    require_donor,
    require_hospital,
    require_roles,
    verify_password,
)
from app.security.create_admin import main as create_admin_cli_main
from app.services.auth_service import create_admin_user

VALID_PASSWORD = "SafeDonor#Pass2026"
OTHER_PASSWORD = "OtherSafe#Pass2026"


@pytest.fixture()
def auth_settings(temp_db_path: Path) -> Settings:
    """Test settings with explicit 30-minute JWT expiry and deterministic lockout limits."""
    return Settings(
        app_env="testing",
        database_path=temp_db_path,
        secret_key="test-only-cryptographic-signing-secret-key-for-hs256-suite",
        jwt_algorithm="HS256",
        access_token_expire_minutes=30,
        max_failed_login_attempts=5,
        account_lockout_minutes=15,
        login_rate_limit_attempts=25,
        login_rate_limit_window_seconds=60,
    )


@pytest.fixture()
def auth_app(auth_settings: Settings):
    """Create a FastAPI app with test-only RBAC verification routes attached."""
    app = create_app(auth_settings)

    @app.get("/_test/donor-only")
    def donor_only_endpoint(user: User = Depends(require_donor)) -> dict[str, object]:
        return {"user_id": user.id, "role": user.role}

    @app.get("/_test/hospital-only")
    def hospital_only_endpoint(
        user: User = Depends(require_hospital),
    ) -> dict[str, object]:
        return {"user_id": user.id, "role": user.role}

    @app.get("/_test/admin-only")
    def admin_only_endpoint(user: User = Depends(require_admin)) -> dict[str, object]:
        return {"user_id": user.id, "role": user.role}

    @app.get("/_test/hospital-or-admin")
    def hospital_or_admin_endpoint(
        user: User = Depends(require_roles(UserRole.HOSPITAL, UserRole.ADMIN)),
    ) -> dict[str, object]:
        return {"user_id": user.id, "role": user.role}

    @app.get("/_test/users/{target_user_id}/private")
    def user_scoped_endpoint(
        target_user_id: int,
        user: User = Depends(require_roles(UserRole.DONOR, UserRole.HOSPITAL, UserRole.ADMIN)),
    ) -> dict[str, object]:
        ensure_same_user_or_admin(user, target_user_id)
        return {"owner_id": target_user_id, "viewer_id": user.id}

    return app


def _register_payload(
    *,
    name: str = "Aarav Sharma",
    email: str = "aarav@example.com",
    phone: str = "+917348261905",
    password: str = VALID_PASSWORD,
    confirm_password: str = VALID_PASSWORD,
    role: str = "donor",
) -> dict[str, str]:
    return {
        "name": name,
        "email": email,
        "phone": phone,
        "password": password,
        "confirm_password": confirm_password,
        "role": role,
    }


# ---------------------------------------------------------------------------
# 1. REGISTRATION TESTS
# ---------------------------------------------------------------------------


def test_successful_donor_registration_and_password_hashing(auth_app) -> None:
    with TestClient(auth_app) as client:
        res = client.post(
            "/auth/register",
            json=_register_payload(
                name="  Priya   Menon  ",
                email="  Priya.Menon@Example.COM ",
                phone="+91 73482-61905",
                role="donor",
            ),
        )
        assert res.status_code == 201
        body = res.json()
        assert body["name"] == "Priya Menon"
        assert body["email"] == "priya.menon@example.com"
        assert body["phone"] == "+917348261905"
        assert body["role"] == "donor"
        assert body["is_active"] is True
        assert "password" not in body
        assert "password_hash" not in body

        with auth_app.state.session_factory() as session:
            stored = session.get(User, body["id"])
            assert stored is not None
            assert stored.password_hash != VALID_PASSWORD
            assert stored.password_hash.startswith("$argon2id$")
            assert verify_password(VALID_PASSWORD, stored.password_hash) is True


def test_successful_hospital_registration(auth_app) -> None:
    with TestClient(auth_app) as client:
        res = client.post(
            "/auth/register",
            json=_register_payload(
                name="St. Martha Hospital",
                email="bloodbank@stmartha.org",
                phone="+918022223333",
                role="hospital",
            ),
        )
        assert res.status_code == 201
        body = res.json()
        assert body["role"] == "hospital"
        assert body["is_active"] is True
        assert "password_hash" not in body


def test_duplicate_email_and_duplicate_phone_rejected(auth_app) -> None:
    with TestClient(auth_app) as client:
        first = client.post(
            "/auth/register",
            json=_register_payload(
                email="dup@example.com",
                phone="+919811112222",
            ),
        )
        assert first.status_code == 201

        # Case-insensitive duplicate email
        dup_email = client.post(
            "/auth/register",
            json=_register_payload(
                email="DUP@EXAMPLE.COM",
                phone="+919899998888",
            ),
        )
        assert dup_email.status_code == 409

        # Formatted duplicate phone
        dup_phone = client.post(
            "/auth/register",
            json=_register_payload(
                email="unique@example.com",
                phone="+91 98111-12222",
            ),
        )
        assert dup_phone.status_code == 409


@pytest.mark.parametrize(
    "weak_password",
    [
        "Short1!a",  # < 10 chars
        "A" * 129 + "a1!",  # > 128 chars
        "alllowercase123!",  # no uppercase
        "ALLUPPERCASE123!",  # no lowercase
        "NoDigitsHere!Abc",  # no digit
        "NoSpecialChar123A",  # no special char
    ],
)
def test_weak_passwords_rejected_without_echoing_password(
    auth_app,
    weak_password: str,
) -> None:
    with TestClient(auth_app) as client:
        res = client.post(
            "/auth/register",
            json=_register_payload(
                password=weak_password,
                confirm_password=weak_password,
            ),
        )
        assert res.status_code == 422
        assert weak_password not in res.text


def test_password_confirmation_mismatch_rejected_without_echoing_secret(
    auth_app,
) -> None:
    with TestClient(auth_app) as client:
        res = client.post(
            "/auth/register",
            json=_register_payload(
                password=VALID_PASSWORD,
                confirm_password=OTHER_PASSWORD,
            ),
        )
        assert res.status_code == 422
        assert VALID_PASSWORD not in res.text
        assert OTHER_PASSWORD not in res.text


def test_public_admin_registration_rejected_and_malformed_json_handled(
    auth_app,
) -> None:
    with TestClient(auth_app) as client:
        res = client.post(
            "/auth/register",
            json=_register_payload(
                email="attacker@example.com",
                phone="+919700001111",
                role="admin",
            ),
        )
        assert res.status_code == 422
        assert "Administrator" in res.text

        bad_json = client.post(
            "/auth/register",
            content="{malformed-json",
            headers={"Content-Type": "application/json"},
        )
        assert bad_json.status_code == 422


# ---------------------------------------------------------------------------
# 2. LOGIN, LOCKOUT, RATE LIMITING, AND JWT VALIDATION TESTS
# ---------------------------------------------------------------------------


def test_successful_login_and_jwt_claims(auth_app, auth_settings: Settings) -> None:
    with TestClient(auth_app) as client:
        reg = client.post("/auth/register", json=_register_payload())
        assert reg.status_code == 201
        user_id = reg.json()["id"]

        login_res = client.post(
            "/auth/login",
            json={"email": "  AARAV@example.com ", "password": VALID_PASSWORD},
        )
        assert login_res.status_code == 200
        data = login_res.json()
        assert data["token_type"] == "bearer"
        assert data["expires_in"] == 1800
        assert data["user"] == {
            "id": user_id,
            "name": "Aarav Sharma",
            "email": "aarav@example.com",
            "role": "donor",
        }

        claims = jwt.decode(
            data["access_token"],
            auth_settings.secret_key,
            algorithms=["HS256"],
        )
        assert claims["sub"] == str(user_id)
        assert claims["type"] == "access"
        assert isinstance(claims["jti"], str) and len(claims["jti"]) == 32
        assert claims["exp"] - claims["iat"] == 1800


def test_incorrect_password_and_unknown_email_return_identical_generic_error(
    auth_app,
) -> None:
    with TestClient(auth_app) as client:
        client.post("/auth/register", json=_register_payload())

        wrong_pw = client.post(
            "/auth/login",
            json={"email": "aarav@example.com", "password": OTHER_PASSWORD},
        )
        unknown_email = client.post(
            "/auth/login",
            json={"email": "nobody@example.com", "password": OTHER_PASSWORD},
        )

        assert wrong_pw.status_code == 401
        assert unknown_email.status_code == 401
        assert wrong_pw.json() == unknown_email.json()
        assert wrong_pw.json()["detail"] == "Invalid email or password."
        assert OTHER_PASSWORD not in wrong_pw.text


def test_inactive_account_rejected_at_login_and_on_existing_token(auth_app) -> None:
    with TestClient(auth_app) as client:
        reg = client.post("/auth/register", json=_register_payload())
        user_id = reg.json()["id"]

        # Issue a valid token first while active
        first_login = client.post(
            "/auth/login",
            json={"email": "aarav@example.com", "password": VALID_PASSWORD},
        )
        token = first_login.json()["access_token"]

        # Deactivate account in SQLite
        with auth_app.state.session_factory() as session:
            user = session.get(User, user_id)
            assert user is not None
            user.is_active = False
            session.commit()

        # Existing token must now be rejected
        me_res = client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert me_res.status_code == 401

        # Fresh login attempt must also be rejected
        second_login = client.post(
            "/auth/login",
            json={"email": "aarav@example.com", "password": VALID_PASSWORD},
        )
        assert second_login.status_code == 403


def test_account_lockout_persisted_in_sqlite_and_recovers_after_expiry(
    auth_app,
) -> None:
    with TestClient(auth_app) as client:
        reg = client.post("/auth/register", json=_register_payload())
        user_id = reg.json()["id"]

        # 5 consecutive wrong password attempts trigger temporary SQLite lockout
        for _ in range(5):
            fail_res = client.post(
                "/auth/login",
                json={"email": "aarav@example.com", "password": OTHER_PASSWORD},
            )
            assert fail_res.status_code == 401

        with auth_app.state.session_factory() as session:
            user = session.get(User, user_id)
            assert user is not None
            assert user.failed_login_attempts == 5
            assert user.locked_until is not None

        # Even valid credentials are rejected while locked_until is in the future
        locked_res = client.post(
            "/auth/login",
            json={"email": "aarav@example.com", "password": VALID_PASSWORD},
        )
        assert locked_res.status_code == 403
        assert "locked" in locked_res.json()["detail"].lower()

        # Simulate lockout window expiring -> account unlocks automatically (not permanent)
        with auth_app.state.session_factory() as session:
            user = session.get(User, user_id)
            assert user is not None
            user.locked_until = datetime.now(timezone.utc) - timedelta(seconds=5)
            session.commit()

        recovered = client.post(
            "/auth/login",
            json={"email": "aarav@example.com", "password": VALID_PASSWORD},
        )
        assert recovered.status_code == 200

        with auth_app.state.session_factory() as session:
            user = session.get(User, user_id)
            assert user is not None
            assert user.failed_login_attempts == 0
            assert user.locked_until is None
            assert user.last_login_at is not None


def test_login_rate_limiting_enforced(temp_db_path: Path) -> None:
    strict_settings = Settings(
        app_env="testing",
        database_path=temp_db_path,
        secret_key="rate-limit-test-signing-secret-key-minimum-32-chars",
        login_rate_limit_attempts=3,
        login_rate_limit_window_seconds=60,
    )
    limited_app = create_app(strict_settings)
    with TestClient(limited_app) as client:
        for _ in range(3):
            res = client.post(
                "/auth/login",
                json={"email": "nobody@example.com", "password": OTHER_PASSWORD},
            )
            assert res.status_code == 401

        blocked = client.post(
            "/auth/login",
            json={"email": "nobody@example.com", "password": OTHER_PASSWORD},
        )
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers


def test_expired_malformed_and_tampered_tokens_rejected(
    auth_app,
    auth_settings: Settings,
) -> None:
    with TestClient(auth_app) as client:
        reg = client.post("/auth/register", json=_register_payload())
        user_id = reg.json()["id"]

        login_res = client.post(
            "/auth/login",
            json={"email": "aarav@example.com", "password": VALID_PASSWORD},
        )
        valid_token = login_res.json()["access_token"]

        # 1. Malformed tokens
        for bad_header in [
            "Bearer not-a-jwt",
            "Bearer a.b",
            "Basic dXNlcjpwYXNz",
            valid_token,  # missing Bearer scheme
        ]:
            res = client.get("/auth/me", headers={"Authorization": bad_header})
            assert res.status_code == 401

        # 2. Tampered payload (change sub to user 999 while keeping original signature)
        header_b64, _payload_b64, sig_b64 = valid_token.split(".")
        forged_payload = (
            base64.urlsafe_b64encode(
                json.dumps(
                    {
                        "sub": "999",
                        "exp": 9999999999,
                        "iat": 1700000000,
                        "jti": "tamperedjti",
                        "type": "access",
                    }
                ).encode()
            )
            .decode()
            .rstrip("=")
        )
        tampered_token = f"{header_b64}.{forged_payload}.{sig_b64}"
        assert (
            client.get(
                "/auth/me",
                headers={"Authorization": f"Bearer {tampered_token}"},
            ).status_code
            == 401
        )

        # 3. Signed with wrong secret
        wrong_secret_token = jwt.encode(
            {
                "sub": str(user_id),
                "exp": int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp()),
                "iat": int(datetime.now(timezone.utc).timestamp()),
                "jti": "forged_jti_value",
                "type": "access",
            },
            "completely-different-attacker-secret-key-123456",
            algorithm="HS256",
        )
        assert (
            client.get(
                "/auth/me",
                headers={"Authorization": f"Bearer {wrong_secret_token}"},
            ).status_code
            == 401
        )

        # 4. Expired JWT
        past = datetime.now(timezone.utc) - timedelta(hours=2)
        expired_token = jwt.encode(
            {
                "sub": str(user_id),
                "iat": int(past.timestamp()),
                "exp": int((past + timedelta(minutes=30)).timestamp()),
                "jti": "expired_jti_123",
                "type": "access",
            },
            auth_settings.secret_key,
            algorithm="HS256",
        )
        assert (
            client.get(
                "/auth/me",
                headers={"Authorization": f"Bearer {expired_token}"},
            ).status_code
            == 401
        )


# ---------------------------------------------------------------------------
# 3. SESSION MANAGEMENT & LOGOUT TESTS
# ---------------------------------------------------------------------------


def test_session_lifecycle_logout_revocation_and_multi_session_isolation(
    auth_app,
    auth_settings: Settings,
) -> None:
    with TestClient(auth_app) as client:
        reg = client.post("/auth/register", json=_register_payload())
        user_id = reg.json()["id"]

        # Create two distinct login sessions for the same user
        login_1 = client.post(
            "/auth/login",
            json={"email": "aarav@example.com", "password": VALID_PASSWORD},
        )
        login_2 = client.post(
            "/auth/login",
            json={"email": "aarav@example.com", "password": VALID_PASSWORD},
        )
        token_1 = login_1.json()["access_token"]
        token_2 = login_2.json()["access_token"]
        assert token_1 != token_2

        jti_1 = jwt.get_unverified_claims(token_1)["jti"]
        jti_2 = jwt.get_unverified_claims(token_2)["jti"]
        assert jti_1 != jti_2

        # Verify AuthSession stores JTI only (never the raw JWT string)
        with auth_app.state.session_factory() as session:
            sessions = session.scalars(
                select(AuthSession).where(AuthSession.user_id == user_id)
            ).all()
            assert len(sessions) == 2
            stored_jtis = {s.token_jti for s in sessions}
            assert stored_jtis == {jti_1, jti_2}
            for s in sessions:
                assert token_1 not in s.token_jti
                assert s.revoked_at is None

        # Valid session accepted on /auth/me without leaking secrets
        me_1 = client.get("/auth/me", headers={"Authorization": f"Bearer {token_1}"})
        assert me_1.status_code == 200
        me_payload = me_1.json()
        assert set(me_payload.keys()) == {
            "id",
            "name",
            "email",
            "phone",
            "role",
            "is_active",
            "created_at",
        }

        # Logout session 1 -> revokes session 1 only
        logout_res = client.post(
            "/auth/logout",
            headers={"Authorization": f"Bearer {token_1}"},
        )
        assert logout_res.status_code == 200

        # Revoked token_1 is rejected on both /auth/me and /auth/logout
        assert (
            client.get(
                "/auth/me",
                headers={"Authorization": f"Bearer {token_1}"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/auth/logout",
                headers={"Authorization": f"Bearer {token_1}"},
            ).status_code
            == 401
        )

        # Second active session (token_2) remains valid!
        me_2 = client.get("/auth/me", headers={"Authorization": f"Bearer {token_2}"})
        assert me_2.status_code == 200

        # Expire session 2 in SQLite while JWT itself is still unexpired -> must reject!
        with auth_app.state.session_factory() as session:
            s2 = session.scalar(
                select(AuthSession).where(AuthSession.token_jti == jti_2)
            )
            assert s2 is not None
            s2.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
            session.commit()

        assert (
            client.get(
                "/auth/me",
                headers={"Authorization": f"Bearer {token_2}"},
            ).status_code
            == 401
        )

        # User record is preserved intact after session revocations/expirations
        with auth_app.state.session_factory() as session:
            assert session.get(User, user_id) is not None


# ---------------------------------------------------------------------------
# 4. ROLE-BASED AUTHORIZATION & ANTI-SPOOFING TESTS
# ---------------------------------------------------------------------------


def test_rbac_roles_and_cross_role_access_restrictions(auth_app) -> None:
    with TestClient(auth_app) as client:
        # Unauthenticated requests receive 401 across all protected routes
        assert client.get("/auth/me").status_code == 401
        assert client.post("/auth/logout").status_code == 401
        assert client.get("/_test/donor-only").status_code == 401
        assert client.get("/_test/hospital-only").status_code == 401
        assert client.get("/_test/admin-only").status_code == 401

        # Register donor & hospital publicly, and create admin via internal service
        donor_reg = client.post(
            "/auth/register",
            json=_register_payload(
                name="Donor User",
                email="donor@example.com",
                phone="+919100000001",
                role="donor",
            ),
        )
        hospital_reg = client.post(
            "/auth/register",
            json=_register_payload(
                name="Hospital User",
                email="hospital@example.com",
                phone="+919100000002",
                role="hospital",
            ),
        )
        donor_id = donor_reg.json()["id"]
        hospital_id = hospital_reg.json()["id"]

        with auth_app.state.session_factory() as session:
            admin_user = create_admin_user(
                session,
                name="Platform Admin",
                email="admin@example.com",
                phone="+919100000003",
                password=VALID_PASSWORD,
                confirm_password=VALID_PASSWORD,
            )
            admin_id = admin_user.id

        donor_token = client.post(
            "/auth/login",
            json={"email": "donor@example.com", "password": VALID_PASSWORD},
        ).json()["access_token"]
        hospital_token = client.post(
            "/auth/login",
            json={"email": "hospital@example.com", "password": VALID_PASSWORD},
        ).json()["access_token"]
        admin_token = client.post(
            "/auth/login",
            json={"email": "admin@example.com", "password": VALID_PASSWORD},
        ).json()["access_token"]

        donor_hdr = {"Authorization": f"Bearer {donor_token}"}
        hospital_hdr = {"Authorization": f"Bearer {hospital_token}"}
        admin_hdr = {"Authorization": f"Bearer {admin_token}"}

        # Verify each role is accurately identified on /auth/me
        assert client.get("/auth/me", headers=donor_hdr).json()["role"] == "donor"
        assert client.get("/auth/me", headers=hospital_hdr).json()["role"] == "hospital"
        assert client.get("/auth/me", headers=admin_hdr).json()["role"] == "admin"

        # Donor access matrix
        assert client.get("/_test/donor-only", headers=donor_hdr).status_code == 200
        assert client.get("/_test/hospital-only", headers=donor_hdr).status_code == 403
        assert client.get("/_test/admin-only", headers=donor_hdr).status_code == 403

        # Hospital access matrix
        assert client.get("/_test/hospital-only", headers=hospital_hdr).status_code == 200
        assert (
            client.get("/_test/hospital-or-admin", headers=hospital_hdr).status_code
            == 200
        )
        assert client.get("/_test/donor-only", headers=hospital_hdr).status_code == 403
        assert client.get("/_test/admin-only", headers=hospital_hdr).status_code == 403

        # Admin access matrix
        assert client.get("/_test/admin-only", headers=admin_hdr).status_code == 200
        assert (
            client.get("/_test/hospital-or-admin", headers=admin_hdr).status_code == 200
        )
        assert client.get("/_test/donor-only", headers=admin_hdr).status_code == 403

        # Cross-user identity spoofing rejected (query param, headers, and resource IDs)
        assert (
            client.get(
                f"/auth/me?user_id={hospital_id}",
                headers=donor_hdr,
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/auth/me",
                headers={**donor_hdr, "X-User-Id": str(hospital_id)},
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/auth/me",
                headers={**donor_hdr, "X-Role": "admin"},
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/_test/users/{donor_id}/private",
                headers=donor_hdr,
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/_test/users/{hospital_id}/private",
                headers=donor_hdr,
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/_test/users/{donor_id}/private",
                headers=admin_hdr,
            ).status_code
            == 200
        )
        assert admin_id > 0


def test_users_cannot_modify_their_own_roles(auth_app) -> None:
    with TestClient(auth_app) as client:
        reg = client.post("/auth/register", json=_register_payload())
        user_id = reg.json()["id"]
        token = client.post(
            "/auth/login",
            json={"email": "aarav@example.com", "password": VALID_PASSWORD},
        ).json()["access_token"]
        hdr = {"Authorization": f"Bearer {token}"}

        # No self-service role mutation methods on /auth/me
        assert client.patch("/auth/me", json={"role": "admin"}, headers=hdr).status_code == 405
        assert client.put("/auth/me", json={"role": "admin"}, headers=hdr).status_code == 405

        # Database-level SQLite trigger strictly blocks role mutation even via ORM/SQL
        with auth_app.state.session_factory() as session:
            user = session.get(User, user_id)
            assert user is not None
            user.role = UserRole.ADMIN.value
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()


# ---------------------------------------------------------------------------
# 5. ADMIN CLI & LEGACY STEP 1 SCHEMA MIGRATION PRESERVATION TESTS
# ---------------------------------------------------------------------------


def test_admin_cli_creates_admin_in_isolated_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_db = tmp_path / "admin_cli" / "test_admin.db"
    monkeypatch.setenv("DATABASE_PATH", str(cli_db))
    monkeypatch.setenv("ADMIN_SETUP_PASSWORD", VALID_PASSWORD)

    from app.config import get_settings
    import app.database as db_module

    get_settings.cache_clear()
    custom_engine = build_sqlite_engine(cli_db)
    custom_factory = build_session_factory(custom_engine)
    monkeypatch.setattr(db_module, "engine", custom_engine)
    monkeypatch.setattr(db_module, "SessionLocal", custom_factory)
    monkeypatch.setattr("app.security.create_admin.engine", custom_engine)
    monkeypatch.setattr("app.security.create_admin.SessionLocal", custom_factory)

    exit_code = create_admin_cli_main(
        [
            "--name",
            "CLI Admin",
            "--email",
            "cli.admin@example.com",
            "--phone",
            "+919555554444",
            "--password-from-env",
        ]
    )
    assert exit_code == 0

    check_engine = build_sqlite_engine(cli_db)
    try:
        with build_session_factory(check_engine)() as session:
            admin = session.scalar(
                select(User).where(User.email == "cli.admin@example.com")
            )
            assert admin is not None
            assert admin.role == "admin"
            assert verify_password(VALID_PASSWORD, admin.password_hash) is True
    finally:
        check_engine.dispose()
        get_settings.cache_clear()


def test_non_destructive_migration_preserves_existing_step1_records(
    tmp_path: Path,
) -> None:
    legacy_db = tmp_path / "legacy_step1.db"
    with sqlite3.connect(legacy_db) as conn:
        conn.execute(
            """
            CREATE TABLE users (
                id INTEGER NOT NULL PRIMARY KEY,
                name VARCHAR(150) NOT NULL,
                email VARCHAR(255) NOT NULL UNIQUE,
                phone VARCHAR(30) NOT NULL UNIQUE,
                password_hash VARCHAR(255) NOT NULL,
                role VARCHAR(20) NOT NULL,
                is_active BOOLEAN DEFAULT 1 NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO users (id, name, email, phone, password_hash, role, is_active)
            VALUES (1, 'Legacy Step1 Donor', 'legacy@example.com', '+919444443333', 'legacy_hash', 'donor', 1)
            """
        )
        conn.commit()

    migrated_engine = build_sqlite_engine(legacy_db)
    try:
        actions = run_migrations(target_engine=migrated_engine, database_path=legacy_db)
        assert "Added column users.failed_login_attempts" in actions
        assert "Added column users.locked_until" in actions
        assert "Added column users.last_login_at" in actions
        assert "Created table auth_sessions" in actions

        # Running migrations a second time is completely idempotent
        assert run_migrations(target_engine=migrated_engine, database_path=legacy_db) == []

        with build_session_factory(migrated_engine)() as session:
            legacy_user = session.get(User, 1)
            assert legacy_user is not None
            assert legacy_user.name == "Legacy Step1 Donor"
            assert legacy_user.email == "legacy@example.com"
            assert legacy_user.failed_login_attempts == 0
            assert legacy_user.locked_until is None
    finally:
        migrated_engine.dispose()
