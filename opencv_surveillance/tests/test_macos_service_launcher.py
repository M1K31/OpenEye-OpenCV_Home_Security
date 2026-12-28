# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
The macOS service has to keep its permission to reach network cameras.

macOS ties that permission to the UUID inside the program file. A service that
started Homebrew's Python lost it with every Python update, and each camera then
failed with "No route to host" although it was online.
"""

import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
import sysconfig

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"
INSTALLER = SCRIPTS / "install-local.sh"
BUILDER = SCRIPTS / "macos" / "build-service-launcher.sh"

needs_macos_build = pytest.mark.skipif(
    sys.platform != "darwin"
    or not sysconfig.get_config_var("PYTHONFRAMEWORK")
    or subprocess.run(["xcode-select", "-p"], capture_output=True).returncode != 0,
    reason="needs macOS, a framework Python and the command line tools",
)
needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or not shutil.which("bash"), reason="needs bash"
)


@pytest.fixture(scope="module")
def venv(tmp_path_factory):
    path = tmp_path_factory.mktemp("with space") / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(path)], check=True)
    return path


def _build(venv, app):
    return subprocess.run([str(BUILDER), str(venv), str(app)], capture_output=True, text=True, timeout=60)


def _run(venv, app, code):
    return subprocess.run(
        [str(app / "Contents/MacOS/OpenEye"), "-c", code],
        env={**os.environ, "__PYVENV_LAUNCHER__": str(venv / "bin/python3")},
        capture_output=True, text=True, timeout=60,
    )


def _uuid(program):
    out = subprocess.run(["otool", "-l", str(program)], capture_output=True, text=True, check=True).stdout
    return next(line.split()[1].lower() for line in out.splitlines() if line.split()[:1] == ["uuid"])


@needs_macos_build
def test_launcher_runs_the_venv_under_its_own_identity(venv, tmp_path):
    app = tmp_path / "OpenEye.app"

    result = _build(venv, app)

    assert result.returncode == 0, result.stderr
    ran = _run(venv, app, "import sys; print(sys.prefix); print(sys.executable)")
    prefix, executable = ran.stdout.splitlines()
    assert os.path.samefile(prefix, venv)
    # Helper processes are started with sys.executable.
    assert os.path.samefile(executable, venv / "bin/python3")

    program = app / "Contents/MacOS/OpenEye"
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert info["CFBundleName"] == "OpenEye"
    assert info["CFBundleIdentifier"].endswith(_uuid(program))
    assert _uuid(program) != _uuid(pathlib.Path(sys.base_prefix) / "Resources/Python.app/Contents/MacOS/Python")
    assert subprocess.run(["codesign", "--verify", str(app)]).returncode == 0


@needs_macos_build
def test_working_launcher_is_kept_and_a_broken_one_replaced(venv, tmp_path):
    app = tmp_path / "OpenEye.app"
    program = app / "Contents/MacOS/OpenEye"
    assert _build(venv, app).returncode == 0
    first = program.stat()

    assert _build(venv, app).returncode == 0
    assert (program.stat().st_ino, program.stat().st_mtime_ns) == (first.st_ino, first.st_mtime_ns)

    program.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    assert _build(venv, app).returncode == 0
    assert _run(venv, app, "print('ok')").stdout == "ok\n"


def _service_file(tmp_path, builder):
    """Run only the installer's service step, as if on a Mac, in a temporary home."""
    scripts = tmp_path / "project" / "scripts"
    (scripts / "macos").mkdir(parents=True)
    lines = INSTALLER.read_text(encoding="utf-8").splitlines(keepends=True)
    assert lines[-1].strip() == 'main "$@"'
    (scripts / "install-local.sh").write_text(
        "".join(lines[:-1]) + "create_systemd_service\n", encoding="utf-8"
    )
    fake = scripts / "macos" / "build-service-launcher.sh"
    fake.write_text(f"#!/bin/bash\n{builder}\n", encoding="utf-8")
    fake.chmod(0o755)

    commands = tmp_path / "commands"
    commands.mkdir()
    for name, body in {"launchctl": "exit 0", "uname": "echo Darwin"}.items():
        (commands / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (commands / name).chmod(0o755)

    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENEYE_", "ECOSYSTEM_"))}
    result = subprocess.run(
        ["bash", str(scripts / "install-local.sh")],
        env={**env, "HOME": str(home), "PATH": f"{commands}:{env['PATH']}", "OPENEYE_NONINTERACTIVE": "1"},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    service = home / "Library/LaunchAgents/com.smartindustries.openeye.plist"
    return home / ".local/share/openeye", plistlib.loads(service.read_bytes()), result.stdout


@needs_bash
def test_service_starts_through_the_launcher(tmp_path):
    root, service, _ = _service_file(tmp_path, "exit 0")

    assert service["ProgramArguments"][:4] == [
        f"{root}/runtime/OpenEye.app/Contents/MacOS/OpenEye", "-m", "uvicorn", "backend.main:app",
    ]
    assert service["EnvironmentVariables"]["__PYVENV_LAUNCHER__"] == f"{root}/venv/bin/python3"


@needs_bash
def test_service_starts_python_when_no_launcher_can_be_built(tmp_path):
    root, service, output = _service_file(tmp_path, "echo 'no compiler here' >&2; exit 1")

    assert service["ProgramArguments"][0] == f"{root}/venv/bin/python3"
    assert "no compiler here" in output
