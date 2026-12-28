#!/usr/bin/env python3
# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
Set a new password for an OpenEye account, on the machine OpenEye runs on.

    python reset_admin_password.py                  # the only administrator
    python reset_admin_password.py --username mikel # a named account
    python reset_admin_password.py --list           # show the accounts

Changes the same database the server uses, wherever it is run from. Every
session the account has open is ended.
"""
import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend.core import account_recovery as recovery  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Reset an OpenEye password.")
    parser.add_argument("--username", help="account to change (default: the only administrator)")
    parser.add_argument("--list", action="store_true", help="show the accounts and exit")
    args = parser.parse_args(argv)

    db = None
    try:
        db, database = recovery.open_recovery_session()
        print(f"Database: {database}")
        users = recovery.list_users(db)

        if args.list:
            for user in users:
                state = "" if user.is_active else ", inactive"
                print(f"  {user.username} ({user.role}{state})")
            return 0

        user = recovery.choose_account(users, args.username)
        print(f"Account:  {user.username} ({user.role})")
        if not user.is_active:
            print("It is switched off. A new password also switches it on.")
        password = getpass.getpass("New password: ")
        if password != getpass.getpass("Confirm password: "):
            raise recovery.RecoveryError("The passwords do not match.")

        recovery.reset_password(db, user, password)
        print(f"Password changed for {user.username}. Sign in with it now.")
        return 0
    except recovery.RecoveryError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        if db is not None:
            db.close()


if __name__ == "__main__":
    sys.exit(main())
