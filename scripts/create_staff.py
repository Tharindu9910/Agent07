"""Create a staff account, or reset its password and role.

Runs on your machine with application-default credentials
(`gcloud auth application-default login`). It is never deployed.

    python scripts/create_staff.py admin@example.com --role admin
"""
import argparse
import getpass
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "libs"))

from argon2 import PasswordHasher  # noqa: E402

from common import db  # noqa: E402
from common.auth import ROLES  # noqa: E402

MIN_PASSWORD_LENGTH = 12


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("email")
    parser.add_argument("--role", choices=ROLES, required=True)
    args = parser.parse_args()

    password = getpass.getpass("Password: ")
    if len(password) < MIN_PASSWORD_LENGTH:
        sys.exit(f"Use at least {MIN_PASSWORD_LENGTH} characters.")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match.")

    email = args.email.strip().lower()
    db.client().collection("staff").document(email).set({
        "email": email,
        "role": args.role,
        "password_hash": PasswordHasher().hash(password),
        "disabled": False,
        "failed_attempts": 0,
        "locked_until": 0,
        "updated_at": time.time(),
    })
    print(f"Saved {email} as {args.role}.")


if __name__ == "__main__":
    main()
