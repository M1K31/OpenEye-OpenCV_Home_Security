# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""The recovery scripts must change the account the login page checks."""
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from backend.core import account_recovery as recovery
from backend.core.auth import verify_password

APP = Path(__file__).resolve().parent.parent
NEW = "Recovered1!pw"


def _account(username, role="admin"):
    from types import SimpleNamespace
    return SimpleNamespace(username=username, role=role)


def test_the_only_administrator_is_chosen_whatever_its_name():
    owner = _account("mikel")
    assert recovery.choose_account([_account("admin", "viewer"), owner]) is owner


def test_several_administrators_need_a_name():
    with pytest.raises(recovery.RecoveryError, match="more than one"):
        recovery.choose_account([_account("a"), _account("b")])


def test_an_unknown_name_is_refused_rather_than_created():
    with pytest.raises(recovery.RecoveryError, match="No account named"):
        recovery.choose_account([_account("a")], "zed")


def test_reset_changes_password_unlocks_and_ends_sessions(client, db_session, admin_user, admin_auth_headers):
    admin_user.failed_2fa_attempts = 5
    db_session.commit()

    recovery.reset_password(db_session, admin_user, NEW)

    assert verify_password(NEW, admin_user.hashed_password)
    assert admin_user.failed_2fa_attempts == 0
    assert client.get("/api/users/me", headers=admin_auth_headers).status_code == 401


def test_reset_applies_the_password_policy(db_session, admin_user):
    before = admin_user.hashed_password
    with pytest.raises(recovery.RecoveryError, match="at least"):
        recovery.reset_password(db_session, admin_user, "abcd")
    assert admin_user.hashed_password == before


def test_created_administrator_is_an_administrator(db_session):
    assert recovery.create_admin(db_session, "owner", NEW).role == "admin"


@pytest.mark.parametrize("role,active,code", [
    ("viewer", True, 1), ("admin", True, 0), ("admin", False, 0)])
def test_create_script_only_recovers_administrators(monkeypatch, capsys, role, active, code):
    import create_admin_user as script

    account = _account("admin", role)
    account.is_active = active
    changed = []
    monkeypatch.setattr(recovery, "open_recovery_session", lambda: (None, "test.db"))
    monkeypatch.setattr(recovery, "list_users", lambda db: [account])
    monkeypatch.setattr(recovery, "reset_password", lambda db, user, pw: changed.append(user))
    monkeypatch.setattr("builtins.input", lambda prompt: "admin" if "Username" in prompt else "y")
    monkeypatch.setattr(script.getpass, "getpass", lambda prompt: NEW)

    assert script.create_admin() == code
    assert changed == ([account] if role == "admin" else [])
    assert ("switched off" in capsys.readouterr().out) is not active


def _run_list(app, home, cwd):
    env = {k: v for k, v in os.environ.items()
           if k not in ("DATABASE_URL", "OPENEYE_DATA_ROOT")}
    env.update(HOME=str(home), USERPROFILE=str(home), LOCALAPPDATA=str(home / "local"),
               XDG_DATA_HOME=str(home / "xdg"))
    return subprocess.run(
        [sys.executable, str(app / "reset_admin_password.py"), "--list"],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=120)


@pytest.fixture
def installed_app(tmp_path):
    """A copy laid out as the installer leaves it: no .git, database named in .env."""
    app = tmp_path / "app"
    app.mkdir()
    shutil.copytree(APP / "backend", app / "backend",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(APP / "reset_admin_password.py", app)
    database = tmp_path / "install" / "surveillance.db"
    database.parent.mkdir()
    (app / ".env").write_text(f"DATABASE_URL=sqlite:///{database}\n")
    return app, database


def test_script_opens_the_configured_database_from_any_folder(installed_app, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from backend.database.models import User
    from backend.database.session import Base

    app, database = installed_app
    engine = create_engine(f"sqlite:///{database}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(User(username="the-real-owner", role="admin", is_active=True))
        db.commit()

    # A decoy in the working directory, which the old script would have changed.
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    sqlite3.connect(elsewhere / "surveillance.db").close()

    result = _run_list(app, tmp_path / "home", elsewhere)

    assert result.returncode == 0, result.stderr
    assert str(database) in result.stdout
    assert "the-real-owner (admin)" in result.stdout


def test_script_does_not_create_a_missing_database(installed_app, tmp_path):
    app, database = installed_app
    result = _run_list(app, tmp_path / "home", tmp_path)
    assert result.returncode == 1
    assert "No OpenEye database" in result.stderr
    assert not database.exists()
