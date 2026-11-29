"""Database seed script stub for Blood Donor Match.

Step 1 establishes project structure and local SQLite schema initialization only.
Demo donor and hospital seeding will be implemented in a subsequent step.
"""

from app.database import engine, init_db


def main() -> None:
    """Ensure the local SQLite database exists without modifying existing records."""
    db_path = init_db()
    print(f"Database verified at: {db_path}")
    print("Demo data seeding is scheduled for a later development step.")
    engine.dispose()


if __name__ == "__main__":
    main()
