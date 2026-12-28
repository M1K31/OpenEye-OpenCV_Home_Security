# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
`scripts/sync-app.sh` updates an installed copy and must leave its data alone.

It deletes whatever the checkout does not have, so anything the app writes has
to be excluded by name. The backups folder was not: one sync removed every
saved backup from the install.
"""

import os
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "sync-app.sh"

LIVE_FILES = (
    ".env",
    "surveillance.db",
    "surveillance.db-wal",
    "runtime.json",
    "recordings/clip.mp4",
    "faces/person/1.jpg",
    "logs/app.log",
    "models/model.bin",
    "data/policy/state.json",
    "backups/openeye-backup-20260101-000000.tar.gz",
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not shutil.which("bash") or not shutil.which("rsync") or not SCRIPT.is_file(),
    reason="needs bash, rsync and the scripts folder",
)


def _write(root: pathlib.Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_sync_updates_code_and_keeps_live_data(tmp_path):
    checkout = tmp_path / "checkout"
    source = checkout / "opencv_surveillance"
    app = tmp_path / "data-root" / "app"
    _write(checkout, "scripts/sync-app.sh", SCRIPT.read_text(encoding="utf-8"))

    _write(source, "backend/main.py", "new")
    _write(app, "backend/main.py", "old version")
    _write(app, "backend/removed.py", "old")
    for name in LIVE_FILES:
        _write(app, name, "live")
    # A checkout that has been run has files of its own in the same places.
    _write(source, "runtime.json", "from the checkout")
    _write(source, "backups/from-checkout.tar.gz", "from the checkout")

    result = subprocess.run(
        ["bash", str(checkout / "scripts" / "sync-app.sh"), "--yes"],
        env={**os.environ, "OPENEYE_DATA_ROOT": str(app.parent)},
        capture_output=True, text=True, timeout=60,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (app / "backend/main.py").read_text() == "new"
    assert not (app / "backend/removed.py").exists()
    changed = [n for n in LIVE_FILES if not (app / n).is_file() or (app / n).read_text() != "live"]
    assert changed == []
    assert not (app / "backups/from-checkout.tar.gz").exists()
