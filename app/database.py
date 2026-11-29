"""Local SQLite engine, foreign-key enforcement, session management, and initialization."""

from collections.abc import Generator
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, URL, create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

logger = logging.getLogger(__name__)


class DatabaseInitializationError(RuntimeError):
    """Raised when local SQLite directory or schema initialization fails."""


class Base(DeclarativeBase):
    """Declarative base class for all SQLAlchemy 2.x models."""


def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
    """Enforce SQLite foreign-key constraints on every opened DBAPI connection."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def build_sqlite_engine(database_path: Path, *, echo: bool = False) -> Engine:
    """Create a SQLAlchemy Engine bound to an absolute local SQLite file path."""
    resolved_path = database_path.resolve()
    sqlite_url = URL.create("sqlite", database=str(resolved_path))
    sqlite_engine = create_engine(
        sqlite_url,
        echo=echo,
        connect_args={"check_same_thread": False},
    )
    event.listen(sqlite_engine, "connect", _enable_sqlite_foreign_keys)
    return sqlite_engine


def build_session_factory(target_engine: Engine) -> sessionmaker[Session]:
    """Create a configured SQLAlchemy Session factory."""
    return sessionmaker(
        bind=target_engine,
        class_=Session,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


_default_settings = get_settings()
engine: Engine = build_sqlite_engine(
    _default_settings.database_path,
    echo=_default_settings.debug,
)
SessionLocal: sessionmaker[Session] = build_session_factory(engine)


def ensure_database_directory(database_path: Path) -> Path:
    """Ensure the parent directory (`data/`) exists and target path is valid."""
    resolved_path = database_path.resolve()
    if resolved_path.exists() and resolved_path.is_dir():
        raise DatabaseInitializationError(
            f"Database path '{resolved_path}' points to a directory instead of a SQLite file."
        )
    try:
        resolved_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DatabaseInitializationError(
            f"Failed to create local database directory '{resolved_path.parent}': {exc}"
        ) from exc
    return resolved_path


def init_db(
    target_engine: Engine | None = None,
    database_path: Path | None = None,
) -> Path:
    """Safely initialize the local SQLite database and create missing tables.

    Existing databases and records are strictly preserved across restarts.
    """
    # Ensure all ORM models and DDL constraints/triggers are registered on Base.metadata
    import app.models  # noqa: F401

    active_engine = target_engine or engine
    if database_path is not None:
        resolved_path = database_path.resolve()
    elif active_engine.url.database:
        resolved_path = Path(active_engine.url.database).resolve()
    else:
        resolved_path = get_settings().database_path

    ensure_database_directory(resolved_path)

    try:
        from app.migrate import run_migrations

        run_migrations(target_engine=active_engine, database_path=resolved_path)
        with active_engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            fk_enabled = connection.execute(text("PRAGMA foreign_keys")).scalar()
            if fk_enabled != 1:
                raise DatabaseInitializationError(
                    f"SQLite foreign-key enforcement could not be enabled for '{resolved_path}'."
                )
    except DatabaseInitializationError:
        raise
    except (SQLAlchemyError, OSError) as exc:
        raise DatabaseInitializationError(
            f"Failed to initialize SQLite database at '{resolved_path}': {exc}"
        ) from exc

    logger.info("Local SQLite database ready at %s", resolved_path)
    return resolved_path


def get_db() -> Generator[Session, None, None]:
    """Yield a managed SQLAlchemy session and guarantee connection cleanup."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


if __name__ == "__main__":
    # Import via `app.database` so `Base` matches the canonical module used by `app.models`
    from app.database import engine as app_engine, init_db as app_init_db

    db_file = app_init_db()
    print(f"Database initialized successfully at: {db_file}")
    app_engine.dispose()

