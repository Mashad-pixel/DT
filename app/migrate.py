"""Non-destructive SQLite schema migration utility for Blood Donor Match."""

import logging
from pathlib import Path

from sqlalchemy import Engine, inspect, text

from app.config import get_settings
from app.database import Base, ensure_database_directory

logger = logging.getLogger(__name__)

# Additive column migrations for upgrading an existing Step 1 `users` table in-place
_USER_ADDITIVE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("failed_login_attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("locked_until", "DATETIME"),
    ("last_login_at", "DATETIME"),
)

_BLOOD_REQUEST_ADDITIVE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("patient_age", "INTEGER"),
    ("patient_sex", "VARCHAR(10)"),
    ("message_text", "VARCHAR(500)"),
    ("location_sharing_active", "BOOLEAN NOT NULL DEFAULT 0"),
)


def run_migrations(
    target_engine: Engine | None = None,
    database_path: Path | None = None,
) -> list[str]:
    """Apply non-destructive schema updates while preserving all existing SQLite rows.

    Returns a list of human-readable migration actions applied during this run.
    """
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

        if "users" in existing_tables:
            existing_user_cols = {col["name"] for col in inspector.get_columns("users")}
            for col_name, col_ddl in _USER_ADDITIVE_COLUMNS:
                if col_name not in existing_user_cols:
                    connection.execute(
                        text(f"ALTER TABLE users ADD COLUMN {col_name} {col_ddl}")
                    )
                    action = f"Added column users.{col_name}"
                    applied_actions.append(action)
                    logger.info(action)

        if "blood_requests" in existing_tables:
            existing_req_cols = {
                col["name"] for col in inspector.get_columns("blood_requests")
            }
            for col_name, col_ddl in _BLOOD_REQUEST_ADDITIVE_COLUMNS:
                if col_name not in existing_req_cols:
                    connection.execute(
                        text(
                            f"ALTER TABLE blood_requests ADD COLUMN {col_name} {col_ddl}"
                        )
                    )
                    action = f"Added column blood_requests.{col_name}"
                    applied_actions.append(action)
                    logger.info(action)

        # Create any new tables/indexes (e.g., `auth_sessions`) without dropping existing tables
        before_tables = existing_tables
        Base.metadata.create_all(bind=connection)

        after_tables = set(inspect(connection).get_table_names())
        for created_table in sorted(after_tables - before_tables):
            action = f"Created table {created_table}"
            applied_actions.append(action)
            logger.info(action)

        # Ensure all SQLite triggers exist even when tables pre-existed from Step 1
        if active_engine.dialect.name == "sqlite":
            for trigger_sql in SQLITE_INTEGRITY_TRIGGERS:
                connection.execute(text(trigger_sql))

    return applied_actions


if __name__ == "__main__":
    from app.database import engine as app_engine
    from app.migrate import run_migrations as execute_migrations

    target_file = Path(app_engine.url.database).resolve() if app_engine.url.database else get_settings().database_path
    actions = execute_migrations(target_engine=app_engine, database_path=target_file)
    if actions:
        print(f"Applied {len(actions)} migration(s) to {target_file}:")
        for item in actions:
            print(f"  - {item}")
    else:
        print(f"Schema at {target_file} is already up to date (0 changes needed).")
    app_engine.dispose()
