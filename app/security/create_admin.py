r"""Protected local CLI utility for creating Blood Donor Match administrator accounts.

Usage (Windows PowerShell from `blood-donor-match/`):
    .\.venv\Scripts\python.exe -m app.security.create_admin --name "System Admin" --email "admin@example.com" --phone "+91XXXXXXXXXX"
"""

import argparse
import getpass
import os
import sys

from app.database import SessionLocal, engine, init_db
from app.services.auth_service import AuthServiceError, create_admin_user


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create a local administrator account (never exposed publicly)."
    )
    parser.add_argument("--name", required=True, help="Administrator full name")
    parser.add_argument("--email", required=True, help="Administrator email address")
    parser.add_argument("--phone", required=True, help="Administrator phone number")
    parser.add_argument(
        "--password-from-env",
        action="store_true",
        help="Read password from ADMIN_SETUP_PASSWORD environment variable instead of interactive prompt.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.password_from_env:
        password = os.environ.get("ADMIN_SETUP_PASSWORD", "")
        confirm_password = password
        if not password:
            print(
                "Error: ADMIN_SETUP_PASSWORD environment variable is not set.",
                file=sys.stderr,
            )
            return 1
    else:
        password = getpass.getpass("Enter administrator password: ")
        confirm_password = getpass.getpass("Confirm administrator password: ")

    init_db()
    try:
        with SessionLocal() as db:
            admin = create_admin_user(
                db,
                name=args.name,
                email=args.email,
                phone=args.phone,
                password=password,
                confirm_password=confirm_password,
            )
            print(
                f"Administrator created successfully: id={admin.id}, email={admin.email}, role={admin.role}"
            )
            return 0
    except (AuthServiceError, ValueError) as exc:
        print(f"Error creating administrator: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
