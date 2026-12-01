"""Regression coverage for production access and read-only suggestions."""

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import Settings
from app.main import create_app
from app.models import Hospital


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="production",
        enable_demo_data=False,
        database_path=tmp_path / "production-security.db",
        secret_key="test-only-production-secret-key-with-at-least-32-bytes",
    )


def test_production_disables_demo_seeding_and_legacy_writes(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path))) as client:
        assert client.post("/demo/seed").status_code == 404
        assert client.post("/api/hub/generate-demo", json={}).status_code == 404
        response = client.post(
            "/api/hub/ask-blood",
            json={
                "requester_name": "Test Hospital",
                "contact_phone": "+919876543210",
                "blood_group": "A+",
                "units_needed": 1,
                "urgency": "critical",
                "radius_km": 5,
                "latitude": 12.9716,
                "longitude": 77.5946,
            },
        )
        assert response.status_code == 404


def test_production_legacy_directories_require_authentication(tmp_path: Path) -> None:
    with TestClient(create_app(_settings(tmp_path))) as client:
        for path in (
            "/api/hub/overview",
            "/api/hub/search-donors?blood_group=O%2B&latitude=12.9716&longitude=77.5946",
            "/api/hub/donors-within-5km?blood_group=O%2B&latitude=12.9716&longitude=77.5946",
            "/api/hub/issues",
        ):
            assert client.get(path).status_code == 401


def test_hospital_suggestion_get_is_read_only(tmp_path: Path) -> None:
    settings = Settings(
        app_env="testing",
        database_path=tmp_path / "hospital-suggestion.db",
        secret_key="test-only-hospital-suggestion-secret-key-32-bytes",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        with app.state.session_factory() as db:
            before = int(db.scalar(select(func.count()).select_from(Hospital)) or 0)
        response = client.get(
            "/api/platform/suggest-hospital?latitude=12.9716&longitude=77.5946"
        )
        assert response.status_code == 200
        with app.state.session_factory() as db:
            after = int(db.scalar(select(func.count()).select_from(Hospital)) or 0)
        assert after == before
