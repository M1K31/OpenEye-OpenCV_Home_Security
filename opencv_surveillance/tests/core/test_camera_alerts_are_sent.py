# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""Motion and face alerts raised on a camera's thread reach the alert system."""
import asyncio
import json
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from backend.core import alert_manager, camera_manager, face_detection, notification_dispatch
from backend.database import alert_models

FRAME = np.zeros((40, 40, 3), np.uint8)
FACE = {"name": "Bob", "confidence": 0.9, "timestamp": "2026-12-29T09:00:00",
        "location": {"top": 1, "right": 2, "bottom": 3, "left": 0}, "encoding": "[0.1, 0.2]"}


def _run_on_a_camera_thread(work):
    async def app():
        before = asyncio.all_tasks()
        notification_dispatch.set_app_loop(asyncio.get_running_loop())
        camera = threading.Thread(target=work)
        camera.start()
        camera.join()
        await asyncio.sleep(0)
        await asyncio.gather(*(asyncio.all_tasks() - before))

    try:
        asyncio.run(app())
    finally:
        notification_dispatch.set_app_loop(None)


@pytest.fixture
def sent(monkeypatch, db_session):
    """What the webhook channel receives, with rows going to the test database."""
    payloads = []

    async def send_webhook(webhook_url, payload):
        payloads.append(payload)
        await asyncio.sleep(0)  # the network, during which other alerts run
        return True, None

    @contextmanager
    def session():
        yield db_session

    db_session.add(alert_models.AlertConfiguration(
        user_id=1, email_enabled=False, webhook_enabled=True, webhook_url="https://example.com",
        quiet_hours_enabled=False))
    db_session.commit()
    manager = alert_manager.AlertManager()
    manager.notification_service = SimpleNamespace(send_webhook=send_webhook)
    monkeypatch.setattr(alert_manager, "get_db_context", session)
    monkeypatch.setattr(alert_manager, "_alert_manager", manager)
    monkeypatch.setattr(alert_manager.AlertManager, "_get_ecosystem_client", lambda self: None)
    monkeypatch.setattr(alert_manager, "_last_handed_over", {})
    return payloads


@pytest.fixture
def detector(monkeypatch):
    found = face_detection.FaceDetector.__new__(face_detection.FaceDetector)
    found.__dict__.update(
        scale_mode="balanced", upsample_times=1, min_face_size=20, detections_buffer=[],
        max_buffer_size=100, last_detection_time=None, camera_id="front", face_manager=MagicMock())
    monkeypatch.setattr(found, "note_motion", lambda moved: None)
    monkeypatch.setattr(found, "should_process_frame", lambda: True)

    def see(*faces):
        found.face_manager.recognize_faces_in_frame.return_value = (FRAME, [dict(f) for f in faces])
        found.process_frame(FRAME, motion_detected=True)
    return see


@pytest.mark.parametrize("name,event", [("Bob", "face_known"), ("Unknown", "face_unknown")])
def test_a_face_alert_is_sent(sent, detector, name, event):
    _run_on_a_camera_thread(lambda: detector({**FACE, "name": name}))
    assert [(p["event_type"], p["camera_id"]) for p in sent] == [(event, "front")]


def test_face_data_stays_out_of_alerts(sent, detector, db_session):
    _run_on_a_camera_thread(lambda: detector({**FACE, "landmarks": [1, 2]}))
    log = db_session.query(alert_models.NotificationLog).one()
    shared = json.dumps(sent) + json.dumps(log.event_data)
    assert "encoding" not in shared and "landmarks" not in shared
    assert log.event_data["location"] == FACE["location"]


def test_only_the_hub_hears_that_motion_had_no_face(sent, detector, monkeypatch):
    """People get the camera's own motion alert, which has the zones and the picture."""
    hub = []

    async def publish(client, event_type, data):
        hub.append((event_type, data["camera_id"], data["faces_detected"]))

    monkeypatch.setattr(alert_manager.AlertManager, "_get_ecosystem_client", lambda self: object())
    monkeypatch.setattr(alert_manager, "publish_ecosystem_event", publish)
    _run_on_a_camera_thread(lambda: detector())
    assert sent == []
    assert hub == [("motion.no_face", "front", 0)]


@pytest.mark.parametrize("camera_class", [camera_manager.MockCamera, camera_manager.RTSPCamera])
def test_each_person_gets_the_motion_once_with_its_zones(sent, detector, db_session, camera_class):
    """The face detector reports the same motion while the first message is on its way."""
    db_session.add(alert_models.AlertConfiguration(
        user_id=2, email_enabled=False, webhook_enabled=True, webhook_url="https://example.com",
        quiet_hours_enabled=False))
    db_session.commit()
    camera = camera_class.__new__(camera_class)
    camera.camera_id = "front"

    def motion():
        camera._send_motion_alert([{"x": 1, "y": 1, "w": 5, "h": 5, "area": 25}], "snap.jpg", [7])
        detector()

    _run_on_a_camera_thread(motion)
    assert [(p["event_type"], p["data"]["triggered_zone_ids"], p["data"]["snapshot_path"])
            for p in sent] == [("motion", [7], "snap.jpg")] * 2


def test_face_alerts_name_the_camera_that_saw_the_face():
    camera = camera_manager.MockCamera("0", camera_id="garage")
    assert camera.face_detector.camera_id == "garage"


def test_an_alert_the_app_could_not_take_is_tried_again(sent, detector):
    detector(FACE)  # the app is not running yet
    _run_on_a_camera_thread(lambda: detector(FACE))
    assert [p["event_type"] for p in sent] == ["face_known"]


def test_every_frame_does_not_reach_the_app_loop(sent, detector, monkeypatch):
    handed_over = MagicMock(side_effect=lambda coro: coro.close() or True)
    monkeypatch.setattr(alert_manager, "run_from_thread", handed_over)
    for _ in range(50):
        detector(FACE)
    assert handed_over.call_count == 1
    detector({**FACE, "name": "Ann"})
    assert handed_over.call_count == 2
