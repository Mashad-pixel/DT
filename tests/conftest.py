"""Shared pytest fixtures using isolated temporary SQLite databases."""

from collections.abc import Generator
from pathlib import Path
import sys

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

# Ensure `app` package resolves cleanly regardless of how pytest is invoked
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import Settings  # noqa: E402
from app.database import (  # noqa: E402
    build_session_factory,
    build_sqlite_engine,
    init_db,
)


@pytest.fixture()
def temp_db_path(tmp_path: Path) -> Path:
    """Return an isolated temporary SQLite file path inside a nested `data/` directory."""
    return tmp_path / "data" / "test_blood_donor_match.db"


@pytest.fixture()
def test_settings(temp_db_path: Path) -> Settings:
    """Return application Settings bound strictly to the temporary test SQLite database."""
    return Settings(
        app_env="testing",
        database_path=temp_db_path,
    )


@pytest.fixture()
def db_engine(temp_db_path: Path) -> Generator[Engine, None, None]:
    """Create, initialize, and cleanly dispose a temporary SQLite engine."""
    engine = build_sqlite_engine(temp_db_path)
    init_db(target_engine=engine, database_path=temp_db_path)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    """Yield an isolated SQLAlchemy session for database model tests."""
    session_factory: sessionmaker[Session] = build_session_factory(db_engine)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
