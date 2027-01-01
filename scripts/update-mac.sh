#!/usr/bin/env bash
# OpenEye: update this Mac to the latest version.
#
# Pulls main and builds the web interface. With --install it also updates the
# copy of OpenEye that runs in the background (the com.smartindustries.openeye
# service installed by opencv_surveillance/scripts/install-local.sh).
#
#   ./scripts/update-mac.sh             pull and build; the running copy is not touched
#   ./scripts/update-mac.sh --install   then back up, stop, update, start and check it
#
# Options:
#   --yes       do not ask before updating the running copy
#   --no-pull   use the checkout as it is, whatever branch it is on
#
# --install stops OpenEye for a short time, so nothing is recorded meanwhile.
# The application and its database are backed up first. If the new version does
# not start, answer, or finish its database migration, both are put back.
# Recordings, faces and settings are never touched.
#
# Env: OPENEYE_DATA_ROOT      default ~/.local/share/openeye
#      OPENEYE_BACKUP_DIR     default <data root>-backups
#      OPENEYE_START_TIMEOUT  seconds to wait for the new version (default 120)
#
# The separate, self-contained OpenEye.app is built by rebuild.sh in
# openeye-packaging. It does not update the service.
set -euo pipefail

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; BLUE='\033[0;34m'; NC='\033[0m'

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$REPO_ROOT/opencv_surveillance"
DATA_ROOT="${OPENEYE_DATA_ROOT:-$HOME/.local/share/openeye}"
APP_DIR="$DATA_ROOT/app"
VENV_PY="$DATA_ROOT/venv/bin/python3"
BACKUP_ROOT="${OPENEYE_BACKUP_DIR:-$DATA_ROOT-backups}"
START_TIMEOUT="${OPENEYE_START_TIMEOUT:-120}"
LABEL="com.smartindustries.openeye"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
GUI="gui/$(id -u)"

INSTALL=0
ASSUME_YES=0
PULL=1
BACKUP=""
LOCK="$BACKUP_ROOT/.update-in-progress"
DATABASE=""
PORT=""
CHANGED_REQUIREMENTS=""
# What an interrupted or failed run has to undo: none, restart or restore.
UNDO=none

step() { echo -e "${BLUE}$1${NC}"; }
fail() { echo -e "${RED}$1${NC}" >&2; exit 1; }

# An APFS clone is instant and takes no space until one side changes.
copy_tree() {
    cp -cRp "$1" "$2" 2>/dev/null || { rm -rf "$2"; cp -Rp "$1" "$2"; }
}

pull_main() {
    step "Getting the latest main"
    [ "$(git -C "$REPO_ROOT" branch --show-current)" = "main" ] \
        || fail "The checkout is not on main. Switch to main, or use --no-pull to build what is checked out."
    [ -z "$(git -C "$REPO_ROOT" status --porcelain --untracked-files=no)" ] \
        || fail "The checkout has uncommitted changes. Commit or stash them first."
    local before after
    before="$(git -C "$REPO_ROOT" rev-parse HEAD)"
    git -C "$REPO_ROOT" fetch --quiet origin main
    git -C "$REPO_ROOT" merge --quiet --ff-only origin/main \
        || fail "main has local commits that are not on GitHub. Nothing was changed."
    after="$(git -C "$REPO_ROOT" rev-parse HEAD)"
    if [ "$before" != "$after" ]; then
        # This script may be one of the files that just changed.
        exec "$REPO_ROOT/scripts/update-mac.sh" --no-pull "$@"
    fi
}

build_frontend() {
    step "Building the web interface"
    (cd "$SRC/frontend" && npm ci --silent && npm run build --silent)
    [ -f "$SRC/frontend/dist/index.html" ] || fail "The build produced no web interface."
}

service_loaded() { launchctl print "$GUI/$LABEL" >/dev/null 2>&1; }

stop_service() {
    local pid
    pid="$(launchctl print "$GUI/$LABEL" 2>/dev/null | awk '$1 == "pid" {print $3; exit}' || true)"
    launchctl bootout "$GUI/$LABEL" 2>/dev/null || true
    for _ in $(seq 1 60); do
        if ! service_loaded && { [ -z "$pid" ] || ! kill -0 "$pid" 2>/dev/null; }; then
            return 0
        fi
        sleep 1
    done
    return 1
}

start_service() {
    # launchd can refuse for a moment after the same service was stopped.
    for _ in 1 2 3 4 5; do
        launchctl bootstrap "$GUI" "$PLIST" 2>/dev/null && return 0
        service_loaded && return 0
        sleep 2
    done
    return 1
}

healthy() { curl -fsS -m 10 -o /dev/null "http://127.0.0.1:$PORT/api/health" 2>/dev/null; }

wait_until_healthy() {
    local deadline=$((SECONDS + START_TIMEOUT))
    while [ "$SECONDS" -lt "$deadline" ]; do
        if healthy; then
            # A server that crashes just after starting can answer once.
            sleep "${OPENEYE_SETTLE_SECONDS:-10}"
            healthy && return 0
        fi
        sleep 1
    done
    return 1
}

# The server keeps running after a failed migration, so its health says nothing
# about it.
migrated() {
    (cd "$APP_DIR" && "$VENV_PY" - "$DATABASE") <<'PY'
import sqlite3
import sys

from alembic.config import Config
from alembic.script import ScriptDirectory

heads = set(ScriptDirectory.from_config(Config("alembic.ini")).get_heads())
with sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True) as db:
    current = {row[0] for row in db.execute("SELECT version_num FROM alembic_version")}
if current != heads:
    sys.exit(f"Database is at {sorted(current)}, this version needs {sorted(heads)}.")
PY
}

restore_files() {
    mv "$APP_DIR" "$BACKUP/app-that-failed" \
        && copy_tree "$BACKUP/app" "$APP_DIR" \
        && { [ ! -d "$BACKUP/venv" ] \
             || { rm -rf "$DATA_ROOT/venv" && copy_tree "$BACKUP/venv" "$DATA_ROOT/venv"; }; } \
        && rm -f "$DATABASE-wal" "$DATABASE-shm" \
        && cp -p "$BACKUP/$(basename "$DATABASE")" "$DATABASE"
}

restore() {
    echo -e "${YELLOW}Putting the previous version back${NC}"
    stop_service || { echo -e "${RED}The new version does not stop. The backup is in $BACKUP${NC}" >&2; return 1; }
    # Never start a half-restored copy: it would run old code on a database the
    # failed version changed, and look fine.
    if ! restore_files; then
        echo -e "${RED}Putting the previous version back failed part way. OpenEye is left stopped.${NC}" >&2
        return 1
    fi
    start_service && wait_until_healthy
}

finish() {
    local status=$?
    trap - EXIT INT TERM
    set +e
    case "$UNDO" in
        restart) start_service && wait_until_healthy ;;
        restore) restore ;;
        *) rmdir "$LOCK"; exit "$status" ;;
    esac
    local undone=$?
    rmdir "$LOCK"
    if [ "$undone" -eq 0 ]; then
        echo -e "${YELLOW}The update did not work. The previous version is running again.${NC}" >&2
    else
        echo -e "${RED}The update did not work, and OpenEye is NOT running.${NC}" >&2
        echo "  Backup: ${BACKUP:-none made}" >&2
        echo "  Logs:   $HOME/Library/Logs/OpenEye/stderr.log" >&2
    fi
    [ "$status" -ne 0 ] || status=1
    exit "$status"
}

has_module() {
    "$VENV_PY" -c 'import importlib.util, sys
sys.exit(importlib.util.find_spec(sys.argv[1]) is None)' "$1"
}

find_changed_requirements() {
    cmp -s "$SRC/$1" "$APP_DIR/$1" || CHANGED_REQUIREMENTS="$CHANGED_REQUIREMENTS $1"
}

check_install() {
    [ "$(uname -s)" = "Darwin" ] || fail "--install is for the macOS service."
    { [ -f "$PLIST" ] && [ -d "$APP_DIR" ] && [ -x "$VENV_PY" ]; } \
        || fail "OpenEye is not installed as a service here. Run opencv_surveillance/scripts/install-local.sh first."

    PORT="$("$VENV_PY" -c 'import plistlib, sys
args = plistlib.load(open(sys.argv[1], "rb"))["ProgramArguments"]
print(args[args.index("--port") + 1] if "--port" in args else 8200)' "$PLIST")"

    # Ask the installed application, so this is the file the server really uses.
    DATABASE="$(cd "$APP_DIR" && "$VENV_PY" -c '
from backend.core.config_loader import load_configuration
load_configuration()
from sqlalchemy.engine import make_url
from backend.database.session import SQLALCHEMY_DATABASE_URL
url = make_url(SQLALCHEMY_DATABASE_URL)
print(url.database if url.drivername.startswith("sqlite") else "")' | tail -1)"
    [ -n "$DATABASE" ] && [ -f "$DATABASE" ] \
        || fail "Cannot find OpenEye's SQLite database, so it cannot be backed up. Nothing was changed."

    find_changed_requirements requirements.txt
    # Left out on purpose by some installs (OPENEYE_STANDALONE=1, or no compiler
    # for dlib). An update must not add what the owner chose not to have.
    ! has_module face_recognition || find_changed_requirements requirements-face-recognition.txt
    ! has_module ecosystem_client || find_changed_requirements requirements-ecosystem.txt
}

install_update() {
    check_install
    echo "  Installed copy:  $APP_DIR"
    echo "  Database:        $DATABASE"
    echo "  Python packages: ${CHANGED_REQUIREMENTS:-no changes}"
    if [ "$ASSUME_YES" -eq 0 ]; then
        local reply
        read -r -p "Stop OpenEye, back it up and update it now? [y/N] " reply
        case "$reply" in
            [yY]|[yY][eE][sS]) ;;
            *) echo "Nothing was installed."; return 0 ;;
        esac
    fi

    (umask 077; mkdir -p "$BACKUP_ROOT")
    mkdir "$LOCK" 2>/dev/null \
        || fail "Another update is running. If not, remove $LOCK and try again."
    trap finish EXIT
    trap 'exit 130' INT TERM

    BACKUP="$BACKUP_ROOT/$(date +%Y-%m-%d-%H%M%S)"
    (umask 077; mkdir "$BACKUP")
    cp -p "$PLIST" "$BACKUP/"
    [ -z "$CHANGED_REQUIREMENTS" ] || copy_tree "$DATA_ROOT/venv" "$BACKUP/venv"

    step "Stopping OpenEye"
    UNDO=restart
    stop_service || fail "OpenEye did not stop. Nothing was changed."

    step "Backing up to $BACKUP"
    copy_tree "$APP_DIR" "$BACKUP/app"
    "$VENV_PY" - "$DATABASE" "$BACKUP/$(basename "$DATABASE")" <<'PY'
import sqlite3
import sys

source, target = (sqlite3.connect(path) for path in sys.argv[1:])
source.backup(target)
result = target.execute("PRAGMA quick_check").fetchone()[0]
if result != "ok":
    sys.exit(f"The database backup is damaged: {result}")
PY

    step "Updating"
    UNDO=restore
    local file
    for file in $CHANGED_REQUIREMENTS; do
        "$VENV_PY" -m pip install --quiet -r "$SRC/$file"
    done
    OPENEYE_DATA_ROOT="$DATA_ROOT" "$REPO_ROOT/scripts/sync-app.sh" --yes >"$BACKUP/sync.log"

    step "Starting OpenEye"
    start_service || fail "launchd did not start OpenEye."
    wait_until_healthy || fail "OpenEye did not answer within $START_TIMEOUT seconds."
    migrated || fail "The database was not migrated."

    UNDO=none
    echo -e "${GREEN}OpenEye is updated and running: http://localhost:$PORT${NC}"
    echo "  Backup of the previous version: $BACKUP"
    echo "  Delete it when you are happy with the update."
}

main() {
    local arg
    for arg in "$@"; do
        case "$arg" in
            --install) INSTALL=1 ;;
            --yes|-y)  ASSUME_YES=1 ;;
            --no-pull) PULL=0 ;;
            --help|-h) sed -n '2,/^set -/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
            *) fail "Unknown option: $arg" ;;
        esac
    done

    [ "$PULL" -eq 0 ] || pull_main "$@"
    echo "  Version: $(git -C "$REPO_ROOT" log -1 --format='%h %s')"
    build_frontend
    if [ "$INSTALL" -eq 1 ]; then
        install_update
    else
        echo -e "${GREEN}Built.${NC} The running copy was not changed. To update it:"
        echo "  ./scripts/update-mac.sh --install"
    fi
}

# Read completely before anything runs: a pull can replace this file.
main "$@"; exit
