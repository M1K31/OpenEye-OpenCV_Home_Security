# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""The photo limits survive a restart, follow a rename, and can be changed."""

import contextlib
import ctypes
import time
from datetime import datetime, timedelta

import pytest

from backend.core import camera_manager, capture_policy
from backend.core.capture_policy import CapturePolicy, CaptureSettings
from backend.core.timeutil import utcnow
from backend.database import crud, models


class StillCamera(camera_manager.Camera):
    get_frame = start = stop = lambda self: None


@pytest.fixture
def camera(db_session, monkeypatch):
    monkeypatch.setattr(camera_manager, "get_db_context",
                        lambda: contextlib.nullcontext(db_session))
    cam = object.__new__(StillCamera)
    cam.camera_id = "porch"
    cam._capture_policy = CapturePolicy(CaptureSettings(unknown_photos_per_day=5))
    cam._seeded_capture_history = set()
    cam._person_confirmed = {}
    return cam


def photographed(db, minutes_ago, name="unknown1"):
    for minutes in minutes_ago:
        db.add(models.FaceDetectionEvent(
            person_name=name, camera_id="porch", snapshot_path="/data/snapshots/x.jpg",
            detected_at=utcnow() - timedelta(minutes=minutes)))
    db.commit()


def next_photo(cam, name="unknown1", at=None):
    cam._seed_capture_history(name)
    now = time.time() if at is None else at
    for t in range(3):
        decision = cam._capture_policy.evaluate(
            {"name": name, "location": {}}, "porch", now=now + t)
    return decision.capture


def test_a_restart_remembers_the_photos_already_taken_today(camera, db_session):
    photographed(db_session, [10, 20, 30, 40, 50])
    assert next_photo(camera) is False


def test_yesterdays_photos_do_not_count(camera, db_session):
    photographed(db_session, [10, 20, 30, 40, 25 * 60])
    assert next_photo(camera) is True


def apply_time_zone():
    """Make this process take up a changed TZ. Python has no tzset on Windows."""
    if hasattr(time, "tzset"):
        time.tzset()
    else:
        ctypes.CDLL("ucrtbase")._tzset()


# Spelled this way because Windows does not know names like Asia/Tokyo.
@pytest.mark.parametrize("zone,hours", [("EST5", -5), ("JST-9", 9)])
def test_a_known_persons_day_is_right_in_any_time_zone(camera, db_session, monkeypatch, zone, hours):
    monkeypatch.setenv("TZ", zone)
    apply_time_zone()
    try:
        assert datetime.now().astimezone().utcoffset() == timedelta(hours=hours)
        photographed(db_session, [20 * 60], name="Ana")
        assert next_photo(camera, "Ana") is False
        assert next_photo(camera, "Ana", at=time.time() + 5 * 3600) is True
    finally:
        monkeypatch.undo()
        apply_time_zone()


def test_naming_somebody_takes_effect_without_a_restart(camera, db_session, monkeypatch):
    db_session.add(models.Person(name="Ana", origin="cluster"))
    db_session.commit()
    assert camera._is_person_confirmed("Ana") is False

    db_session.query(models.Person).one().confirmed_at = utcnow()
    db_session.commit()
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 61)
    assert camera._is_person_confirmed("Ana") is True


def test_the_limits_can_be_changed_and_reach_running_cameras(
        client, admin_auth_headers, camera, db_session, monkeypatch):
    monkeypatch.setitem(camera_manager.manager.cameras, "porch", camera)
    settings = client.get("/api/faces/settings", headers=admin_auth_headers).json()
    assert (settings["unknown_photo_interval_seconds"], settings["unknown_photos_per_day"]) == (60, 200)

    def save(**changes):
        return client.put("/api/faces/settings", headers=admin_auth_headers,
                          json={**settings, **changes})

    saved = save(unknown_photo_interval_seconds=120, unknown_photos_per_day=50)
    assert saved.status_code == 200, saved.text
    assert saved.json()["unknown_photos_per_day"] == 50
    assert camera._capture_policy.settings.unknown_photo_interval_seconds == 120
    assert crud.get_typed_system_settings(db_session)["unknown_photos_per_day"] == 50

    # An older client that does not send them leaves them alone.
    assert client.put("/api/faces/settings", headers=admin_auth_headers,
                      json={"detection_method": "hog"}).json()["unknown_photos_per_day"] == 50
    assert save(unknown_photos_per_day=0).status_code == 422
    assert save(unknown_photos_per_day=None).status_code == 422


@pytest.mark.parametrize("name,photos", [("unknown1", 1), ("Unknown", 2)])
def test_photos_that_could_not_be_saved_do_not_use_up_the_day(
        camera, monkeypatch, name, photos):
    clock, attempts = [0.0], []
    saved_as = [None]
    monkeypatch.setattr(capture_policy.time, "time", lambda: clock[0])
    camera.face_capture_mode = "system_default"
    camera._act_on_face = camera._create_face_detection_event = lambda *a, **k: None
    camera._cluster_state_for = lambda face: (None, None)
    camera._save_face_snapshot = lambda *a: attempts.append(clock[0]) or saved_as[0]

    def seen(*tops):
        camera._handle_detected_faces(None, [{"name": name, "location": {
            "top": top, "left": 0, "bottom": top + 80, "right": 80}} for top in tops])
        clock[0] += 2

    for _ in range(300):
        seen(0)
    assert len(attempts) == 10  # a full disk is not tried again on every pass

    attempts.clear()
    saved_as[0] = "/data/snapshots/x.jpg"
    clock[0] += 60
    for _ in range(5):
        seen(0, 400)
    # Two faces with no name are two people. Two called unknown1 are one.
    assert len(attempts) == photos


@pytest.mark.parametrize("newcomer_first", [False, True])
def test_somebody_who_joins_a_stranger_is_photographed_too(
        camera, monkeypatch, newcomer_first):
    """Their faces overlap, and one was photographed a moment ago."""
    clock, saved = [0.0], []
    monkeypatch.setattr(capture_policy.time, "time", lambda: clock[0])
    camera.face_capture_mode = "system_default"
    camera._act_on_face = camera._create_face_detection_event = lambda *a, **k: None
    camera._cluster_state_for = lambda face: (None, None)
    camera._save_face_snapshot = lambda frame, box: saved.append(box["left"]) or "/x.jpg"

    def seen(*lefts):
        camera._handle_detected_faces(None, [{"name": "Unknown", "location": {
            "top": 0, "left": left, "bottom": 80, "right": left + 80}} for left in lefts])
        clock[0] += 2

    seen(0)
    for _ in range(5):
        seen(*([60, 2] if newcomer_first else [2, 60]))
    assert saved == [0, 60]


def test_raising_the_limit_counts_every_photo_already_taken_today(camera, db_session):
    photographed(db_session, range(10, 90, 10))
    camera._seed_capture_history("unknown1")
    camera._capture_policy.settings.unknown_photos_per_day = 8
    assert next_photo(camera) is False
