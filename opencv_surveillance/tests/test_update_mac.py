# Copyright (c) 2026-2027 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
`scripts/update-mac.sh` updates the OpenEye that is guarding a home, so a bad
version must never be left running, and must never cost any data.

launchctl, npm, curl and uname are replaced by small stand-ins; everything else
is real.
"""

import os
import pathlib
import plistlib
import shutil
import sqlite3
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not (SCRIPTS / "update-mac.sh").is_file()
    or not all(shutil.which(tool) for tool in ("bash", "rsync", "git")),
    reason="needs bash, rsync, git and the scripts folder",
)

MIGRATION = "revision = '{rev}'\ndown_revision = {down!r}\n"


def _write(path: pathlib.Path, text: str, executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if executable:
        path.chmod(0o755)


def _application(root: pathlib.Path, version: str, database: pathlib.Path) -> None:
    _write(root / "backend/version.txt", version)
    _write(root / "backend/core/config_loader.py", "def load_configuration(): pass\n")
    _write(root / "backend/database/session.py",
           f"SQLALCHEMY_DATABASE_URL = 'sqlite:///{database}'\n")
    _write(root / "alembic.ini", "[alembic]\nscript_location = alembic\n")
    _write(root / "alembic/versions/a1.py", MIGRATION.format(rev="a1", down=None))
    for name in ("requirements.txt", "requirements-face-recognition.txt", "requirements-ecosystem.txt"):
        _write(root / name, "")


class Mac:
    def __init__(self, tmp_path: pathlib.Path):
        self.home = tmp_path / "home"
        self.data = self.home / ".local/share/openeye"
        self.app = self.data / "app"
        self.database = self.data / "surveillance.db"
        self.checkout = tmp_path / "checkout"
        self.source = self.checkout / "opencv_surveillance"
        self.bin = tmp_path / "bin"
        self.loaded = tmp_path / "service-is-loaded"
        self.calls = tmp_path / "launchctl-calls"

        # rsync takes files of the same size and time as equal, so the lengths differ.
        _application(self.app, "previous", self.database)
        _application(self.source, "new", self.database)
        _write(self.app / ".env", "live")
        _write(self.data / "recordings/clip.mp4", "live")
        _write(self.data / "venv/bin/python3", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', True)
        with sqlite3.connect(self.database) as db:
            db.execute("CREATE TABLE alembic_version (version_num TEXT)")
            db.execute("INSERT INTO alembic_version VALUES ('a1')")
            db.execute("CREATE TABLE people (name TEXT)")
            db.execute("INSERT INTO people VALUES ('Sam')")
        db.close()

        for name in ("update-mac.sh", "sync-app.sh"):
            _write(self.checkout / "scripts" / name, (SCRIPTS / name).read_text(encoding="utf-8"), True)
        _write(self.source / "frontend/package.json", "{}")
        plist = self.home / "Library/LaunchAgents/com.smartindustries.openeye.plist"
        plist.parent.mkdir(parents=True)
        plist.write_bytes(plistlib.dumps({"ProgramArguments": ["OpenEye", "--port", "8299"]}))

        self.loaded.touch()
        _write(self.bin / "uname", "#!/bin/sh\necho Darwin\n", True)
        _write(self.bin / "npm", "#!/bin/sh\nmkdir -p dist && echo new > dist/index.html\n", True)
        _write(self.bin / "launchctl", f"""#!/bin/sh
case "$1" in
  print) [ -e "{self.loaded}" ] ;;
  bootout) echo stop >> "{self.calls}"; rm -f "{self.loaded}" ;;
  bootstrap) echo "start $(cat "{self.app}/backend/version.txt")" >> "{self.calls}"
             sh "{self.bin}/on-start"; touch "{self.loaded}" ;;
esac
""", True)
        _write(self.bin / "on-start", "")
        self.answers_when("true")
        self._git("init", "-q", "-b", "main")
        self._git("add", "-A")
        self._git("commit", "-qm", "test")

    def answers_when(self, condition: str) -> None:
        _write(self.bin / "curl", f"""#!/bin/sh
case "$*" in *:8299/api/health*) ;; *) exit 9 ;; esac
[ -e "{self.loaded}" ] && {condition}
""", True)

    def _git(self, *args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
             "-c", "commit.gpgsign=false", *args],
            cwd=self.checkout, check=True, capture_output=True)

    def update(self, *args: str) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if not k.startswith("OPENEYE_")}
        env.update(HOME=str(self.home), PATH=f"{self.bin}{os.pathsep}{env['PATH']}",
                   OPENEYE_START_TIMEOUT="3", OPENEYE_SETTLE_SECONDS="0")
        return subprocess.run(
            ["bash", str(self.checkout / "scripts/update-mac.sh"), *args],
            env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)

    @property
    def version(self) -> str:
        return (self.app / "backend/version.txt").read_text()

    @property
    def launchctl_calls(self) -> list:
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def people(self) -> list:
        db = sqlite3.connect(self.database)
        try:
            return [row[0] for row in db.execute("SELECT name FROM people")]
        finally:
            db.close()

    def assert_data_is_kept(self) -> None:
        assert self.people() == ["Sam"]
        assert (self.app / ".env").read_text() == "live"
        assert (self.data / "recordings/clip.mp4").read_text() == "live"


@pytest.fixture
def mac(tmp_path):
    return Mac(tmp_path)


def test_building_leaves_the_running_copy_alone(mac):
    result = mac.update("--no-pull")

    assert result.returncode == 0, result.stdout + result.stderr
    assert (mac.source / "frontend/dist/index.html").is_file()
    assert mac.version == "previous"
    assert mac.launchctl_calls == []


def test_install_updates_the_running_copy_and_keeps_a_backup(mac):
    result = mac.update("--no-pull", "--install", "--yes")

    assert result.returncode == 0, result.stdout + result.stderr
    assert mac.version == "new"
    assert (mac.app / "frontend/dist/index.html").is_file()
    assert mac.launchctl_calls == ["stop", "start new"]
    mac.assert_data_is_kept()
    backup, = (mac.home / ".local/share/openeye-backups").iterdir()
    assert (backup / "app/backend/version.txt").read_text() == "previous"
    assert (backup / "surveillance.db").is_file()
    assert backup.stat().st_mode & 0o077 == 0


def test_a_version_that_does_not_answer_is_undone(mac):
    _write(mac.bin / "on-start", f"""
grep -q new "{mac.app}/backend/version.txt" && "{sys.executable}" -c '
import sqlite3
db = sqlite3.connect("{mac.database}"); db.execute("DELETE FROM people"); db.commit()'
true
""")
    mac.answers_when(f'grep -q previous "{mac.app}/backend/version.txt"')

    result = mac.update("--no-pull", "--install", "--yes")

    assert result.returncode != 0
    assert "previous version is running again" in result.stderr
    assert mac.version == "previous"
    assert mac.launchctl_calls == ["stop", "start new", "stop", "start previous"]
    mac.assert_data_is_kept()


def test_a_failed_migration_is_undone_although_the_server_answers(mac):
    _write(mac.source / "alembic/versions/b2.py", MIGRATION.format(rev="b2", down="a1"))

    result = mac.update("--no-pull", "--install", "--yes")

    assert result.returncode != 0
    assert "was not migrated" in result.stderr
    assert mac.version == "previous"
    assert mac.loaded.exists()
    mac.assert_data_is_kept()


def test_a_half_restored_copy_is_not_started(mac):
    mac.answers_when("false")
    real_cp = shutil.which("cp")
    _write(mac.bin / "cp", f"""#!/bin/sh
case "$*" in *"{mac.database}") exit 1 ;; esac
exec {real_cp} "$@"
""", True)

    result = mac.update("--no-pull", "--install", "--yes")

    assert result.returncode != 0
    assert "NOT running" in result.stderr
    assert mac.launchctl_calls == ["stop", "start new", "stop"]
    backup, = (mac.home / ".local/share/openeye-backups").iterdir()
    assert (backup / "surveillance.db").is_file()


def test_a_second_update_does_not_start_while_one_is_running(mac):
    (mac.home / ".local/share/openeye-backups/.update-in-progress").mkdir(parents=True)

    result = mac.update("--no-pull", "--install", "--yes")

    assert result.returncode != 0
    assert "Another update is running" in result.stderr
    assert mac.launchctl_calls == []


def test_optional_packages_that_are_not_installed_are_not_added(mac):
    for name in ("requirements-face-recognition.txt", "requirements-ecosystem.txt"):
        _write(mac.source / name, "changed")
    python = mac.data / "venv/bin/python3"
    _write(python, f"""#!/bin/sh
case "$*" in
  *find_spec*) exit 1 ;;
  *"-m pip"*) echo "$*" >> "{mac.calls}"; exit 1 ;;
esac
exec "{sys.executable}" "$@"
""", True)

    result = mac.update("--no-pull", "--install", "--yes")

    assert result.returncode == 0, result.stdout + result.stderr
    assert mac.launchctl_calls == ["stop", "start new"]


def test_without_an_answer_nothing_is_installed(mac):
    mac.update("--no-pull", "--install")

    assert mac.version == "previous"
    assert mac.launchctl_calls == []


def test_uncommitted_work_stops_the_pull(mac):
    _write(mac.source / "backend/version.txt", "unfinished work")

    result = mac.update()

    assert result.returncode != 0
    assert "uncommitted changes" in result.stderr
    assert (mac.source / "backend/version.txt").read_text() == "unfinished work"


def test_a_pull_continues_with_the_version_it_fetched(mac, tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(mac.checkout), str(origin)], check=True)
    mac._git("remote", "add", "origin", str(origin))
    _write(mac.source / "backend/version.txt", "newest")
    mac._git("commit", "-qam", "newest")
    mac._git("push", "-q", "origin", "main")
    mac._git("reset", "-q", "--hard", "HEAD~1")

    result = mac.update("--install", "--yes")

    assert result.returncode == 0, result.stdout + result.stderr
    assert mac.version == "newest"
