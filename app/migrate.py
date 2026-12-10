"""Non-destructive SQLite schema migration utility for Blood Donor Match."""

import logging
from pathlib import Path

from sqlalchemy import Engine, inspect, text

from app.config import get_settings
from app.database import Base, ensure_database_directory

logger = logging.getLogger(__name__)

_TABLE_ADDITIVE_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    "users": (
        ("failed_login_attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("locked_until", "DATETIME"),
        ("last_login_at", "DATETIME"),
        ("age", "INTEGER"),
        ("gender", "VARCHAR(20)"),
        ("blood_group", "VARCHAR(5)"),
        ("city", "VARCHAR(100)"),
        ("location_consent", "BOOLEAN NOT NULL DEFAULT 0"),
        ("latitude", "FLOAT"),
        ("longitude", "FLOAT"),
    ),
    "donor_profiles": (
        ("city", "VARCHAR(100)"),
        ("contact_consent", "BOOLEAN NOT NULL DEFAULT 1"),
        ("verified_donor", "BOOLEAN NOT NULL DEFAULT 0"),
        ("verified_donations_count", "INTEGER NOT NULL DEFAULT 0"),
        ("times_contacted", "INTEGER NOT NULL DEFAULT 0"),
        ("bio", "VARCHAR(400)"),
        ("packs_donated", "INTEGER NOT NULL DEFAULT 0"),
        ("availability_rating", "FLOAT NOT NULL DEFAULT 4.7"),
        ("donor_nature", "VARCHAR(80)"),
        ("donor_review", "VARCHAR(400)"),
    ),
    "hospitals": (
        ("address", "VARCHAR(300)"),
        ("city", "VARCHAR(100)"),
        ("contact_phone", "VARCHAR(30)"),
    ),
    "blood_requests": (
        ("patient_age", "INTEGER"),
        ("patient_sex", "VARCHAR(10)"),
        ("message_text", "VARCHAR(500)"),
        ("location_sharing_active", "BOOLEAN NOT NULL DEFAULT 0"),
        ("requester_user_id", "INTEGER"),
        ("request_code", "VARCHAR(32)"),
        ("patient_name", "VARCHAR(150)"),
        ("hospital_name_manual", "VARCHAR(200)"),
        ("hospital_address", "VARCHAR(300)"),
        ("contact_phone", "VARCHAR(30)"),
        ("emergency_description", "VARCHAR(1000)"),
        ("required_at", "DATETIME"),
        ("tracking_stage", "VARCHAR(40) NOT NULL DEFAULT 'Request Submitted'"),
        ("source_preference", "VARCHAR(10) NOT NULL DEFAULT 'either'"),
        ("proof_status", "VARCHAR(20) NOT NULL DEFAULT 'none'"),
        ("proof_file_name", "VARCHAR(255)"),
        ("proof_stored_name", "VARCHAR(120)"),
        ("proof_content_type", "VARCHAR(100)"),
        ("proof_uploaded_at", "DATETIME"),
        ("proof_reviewed_at", "DATETIME"),
        ("proof_review_note", "VARCHAR(300)"),
        ("plan_id", "INTEGER"),
        ("plan_session_number", "INTEGER"),
    ),
}


def run_migrations(
    target_engine: Engine | None = None,
    database_path: Path | None = None,
) -> list[str]:
    """Apply non-destructive schema updates while preserving all existing SQLite rows."""
    from app.database import engine as default_engine
    from app.models import SQLITE_INTEGRITY_TRIGGERS

    active_engine = target_engine or default_engine
    if database_path is not None:
        resolved_path = database_path.resolve()
    elif active_engine.url.database:
        resolved_path = Path(active_engine.url.database).resolve()
    else:
        resolved_path = get_settings().database_path

    ensure_database_directory(resolved_path)
    applied_actions: list[str] = []

    with active_engine.begin() as connection:
        inspector = inspect(connection)
        existing_tables = set(inspector.get_table_names())

        for table_name, columns_spec in _TABLE_ADDITIVE_COLUMNS.items():
            if table_name in existing_tables:
                existing_cols = {
                    col["name"] for col in inspector.get_columns(table_name)
                }
                for col_name, col_ddl in columns_spec:
                    if col_name not in existing_cols:
                        connection.execute(
                            text(
                                f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"
                            )
                        )
                        action = f"Added column {table_name}.{col_name}"
                        applied_actions.append(action)
                        logger.info(action)

        before_tables = existing_tables
        Base.metadata.create_all(bind=connection)

        after_tables = set(inspect(connection).get_table_names())
        for created_table in sorted(after_tables - before_tables):
            action = f"Created table {created_table}"
            applied_actions.append(action)
            logger.info(action)

        if active_engine.dialect.name == "sqlite":
            for trigger_sql in SQLITE_INTEGRITY_TRIGGERS:
                connection.execute(text(trigger_sql))

    return applied_actions


if __name__ == "__main__":
    from app.database import engine as app_engine
    from app.migrate import run_migrations as execute_migrations

    target_file = (
        Path(app_engine.url.database).resolve()
        if app_engine.url.database
        else get_settings().database_path
    )
    actions = execute_migrations(target_engine=app_engine, database_path=target_file)
    if actions:
        print(f"Applied {len(actions)} migration(s) to {target_file}:")
        for item in actions:
            print(f"  - {item}")
    else:
        print(f"Schema at {target_file} is already up to date (0 changes needed).")
    app_engine.dispose()
