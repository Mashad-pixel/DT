"""Application configuration loaded from local environment variables with safe defaults."""

from functools import lru_cache
from pathlib import Path
import secrets
from typing import Literal, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Project root derived strictly from this module's file location (`blood-donor-match/`),
# never from the terminal's current working directory.
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
DEFAULT_DB_RELATIVE_PATH: Path = Path("data") / "blood_donor_match.db"

_FORBIDDEN_SECRET_PLACEHOLDERS: frozenset[str] = frozenset(
    {
        "replace-with-local-random-secret-key",
        "dev-local-placeholder-not-for-production",
        "changeme",
        "secret",
        "password",
    }
)


def _load_or_create_local_secret_key() -> str:
    """Persist a local cryptographic JWT secret in data/.jwt_secret so 24h+ sessions survive restarts."""
    secret_file = PROJECT_ROOT / "data" / ".jwt_secret"
    try:
        if secret_file.is_file():
            existing = secret_file.read_text(encoding="utf-8").strip()
            if len(existing) >= 32 and existing.lower() not in _FORBIDDEN_SECRET_PLACEHOLDERS:
                return existing
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_urlsafe(48)
        secret_file.write_text(generated, encoding="utf-8")
        return generated
    except OSError:
        return secrets.token_urlsafe(48)


class Settings(BaseSettings):
    """Local application and security settings for Blood Donor Match."""

    app_name: str = "Blood Donor Match"
    app_version: str = "0.2.0"
    app_env: Literal["development", "testing", "production"] = "development"
    debug: bool = False
    # Optional Indian mobile for WhatsApp testing. It is assigned to the demo donor only and is
    # never written into the source code. Keep it in your local .env, which git ignores.
    demo_test_phone: str = ""

    # Demo accounts and sample records. Left unset, demo data is on everywhere except production.
    # Set ENABLE_DEMO_DATA=true to turn it on in production, or false to turn it off everywhere.
    enable_demo_data: Optional[bool] = None

    host: str = "127.0.0.1"
    port: int = 8000

    database_path: Path = PROJECT_ROOT / DEFAULT_DB_RELATIVE_PATH

    # Hospital proof-of-need uploads (prescriptions, referral letters, bills). Stored privately,
    # never served from the public website. Tests point this at a temporary folder.
    proof_storage_dir: Path = PROJECT_ROOT / "data" / "proofs"
    proof_max_bytes: int = Field(default=5 * 1024 * 1024, ge=64 * 1024, le=20 * 1024 * 1024)

    # JWT & authentication configuration (persisted locally in data/.jwt_secret when unset in .env
    # so 24h+ browser sessions stay valid across laptop/server restarts).
    secret_key: str = Field(default_factory=_load_or_create_local_secret_key)
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_expire_minutes: int = Field(default=2880, ge=1, le=10080)

    # Account lockout & login rate-limiting configuration
    max_failed_login_attempts: int = Field(default=5, ge=2, le=20)
    account_lockout_minutes: int = Field(default=15, ge=1, le=1440)
    login_rate_limit_attempts: int = Field(default=10, ge=1, le=1000)
    login_rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)

    # Public base URL of this deployment (for example https://your-app.onrender.com).
    # Used only when the server must build an absolute link. Leave empty for local use.
    public_base_url: str = ""

    # WhatsApp Business Cloud API (Meta). Optional. When the access token and phone number ID are
    # empty the app stays fully local and emergency messages are sent as manual click-to-chat links.
    # Interactive Accept / Reject buttons exist only through this API, so they need these values.
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_api_version: str = "v21.0"
    whatsapp_emergency_template: str = "blood_need_accept_reject"
    whatsapp_template_language: str = "en"

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator("database_path", mode="before")
    @classmethod
    def resolve_database_path(cls, value: str | Path) -> Path:
        """Ensure database_path is always an absolute path anchored to PROJECT_ROOT."""
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = PROJECT_ROOT / candidate
        return candidate.resolve()

    @field_validator("demo_test_phone")
    @classmethod
    def validate_demo_test_phone(cls, value: str) -> str:
        """Accept an Indian mobile in any common form and store it as +91XXXXXXXXXX (or empty)."""
        if not value or not value.strip():
            return ""
        digits = "".join(ch for ch in value if ch.isdigit())
        if len(digits) == 12 and digits.startswith("91"):
            digits = digits[2:]
        elif len(digits) == 11 and digits.startswith("0"):
            digits = digits[1:]
        if len(digits) != 10 or digits[0] not in "6789":
            raise ValueError(
                "DEMO_TEST_PHONE must be a 10-digit Indian mobile number, for example 9000000001."
            )
        return f"+91{digits}"

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key(cls, value: str) -> str:
        """Reject empty, short, or placeholder JWT signing secrets."""
        cleaned = value.strip()
        if cleaned.lower() in _FORBIDDEN_SECRET_PLACEHOLDERS:
            raise ValueError(
                "SECRET_KEY uses an insecure placeholder. Generate a strong secret in .env."
            )
        if len(cleaned) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters long.")
        return cleaned

    @property
    def demo_data_enabled(self) -> bool:
        """Return True when the demo dataset and demo-only endpoints should be available."""
        if self.enable_demo_data is not None:
            return bool(self.enable_demo_data)
        return self.app_env != "production"

    @property
    def database_url(self) -> str:
        """Return the SQLAlchemy SQLite connection URL for the resolved local file."""
        return f"sqlite:///{self.database_path.as_posix()}"


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
