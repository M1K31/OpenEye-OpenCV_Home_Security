# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""An automation rule's Alert action reaches the people who set up alerts."""
import asyncio
import json
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.core import automation_engine, notification_dispatch
from backend.core.alert_manager import AlertManager
from backend.database import alert_models, models


@pytest.fixture
def sent(monkeypatch, db_session):
    """Every email the alert system tries to send. Rows go to the test database."""
    emails = []

    async def send_email(to_address, subject, body, **_):
        emails.append(SimpleNamespace(to=to_address, subject=subject, body=body))
        return True, None

    @contextmanager
    def session():
        yield db_session

    manager = AlertManager()
    manager.notification_service = SimpleNamespace(send_email=send_email)
    monkeypatch.setattr("backend.core.alert_manager.get_db_context", session)
    monkeypatch.setattr("backend.database.utils.get_db_context", session)
    monkeypatch.setattr("backend.core.alert_manager._alert_manager", manager)
    return emails


def _settings(db, user_id, **changes):
    values = dict(user_id=user_id, email_enabled=True, email_address=f"user{user_id}@example.com",
                  quiet_hours_enabled=False)
    db.add(alert_models.AlertConfiguration(**{**values, **changes}))
    db.commit()


def _rule(db, **config):
    rule = models.AutomationRule(name="Door", person_name="Bob", enabled=True, cooldown_seconds=300,
                                 actions=json.dumps([{"type": "alert", "config": config}]))
    db.add(rule)
    db.commit()
    return rule


def _detect_from_a_camera_thread():
    """Rules run on a camera's thread, while alerts are sent on the app's loop."""
    async def app():
        before = asyncio.all_tasks()
        notification_dispatch.set_app_loop(asyncio.get_running_loop())
        camera = threading.Thread(
            target=automation_engine.process_face_detection, args=("Bob", "front", 0.9))
        camera.start()
        # The test session is shared, so the loop stays still while the camera uses it.
        camera.join()
        await asyncio.sleep(0)
        await asyncio.gather(*(asyncio.all_tasks() - before))

    try:
        asyncio.run(app())
    finally:
        notification_dispatch.set_app_loop(None)


def test_an_alert_rule_reaches_everyone_and_is_logged(db_session, sent):
    _settings(db_session, 1)
    _settings(db_session, 2)
    rule = _rule(db_session, message="Bob is at the door", alert_type="security")

    _detect_from_a_camera_thread()

    assert {email.to for email in sent} == {"user1@example.com", "user2@example.com"}
    assert "Security Alert" in sent[0].subject and "Bob is at the door" in sent[0].body
    logs = db_session.query(alert_models.NotificationLog).all()
    assert [(log.event_type, log.camera_id, log.sent_successfully) for log in logs] == [
        ("automation", "front", True)] * 2
    assert logs[0].event_data == {
        "person_name": "Bob", "alert_type": "security", "rule_id": rule.id}


def test_an_empty_message_names_the_person_and_camera(db_session, sent):
    _settings(db_session, 1)
    _rule(db_session, message="")
    _detect_from_a_camera_thread()
    assert "Bob detected at front" in sent[0].body


def test_quiet_hours_are_kept(db_session, sent, monkeypatch):
    class ElevenAtNight(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 29, 23, 0, tzinfo=tz)

    monkeypatch.setattr("backend.core.alert_manager.datetime", ElevenAtNight)
    _settings(db_session, 1, quiet_hours_enabled=True,
              quiet_hours_start="22:00", quiet_hours_end="07:00")
    _settings(db_session, 2)
    _rule(db_session)
    _detect_from_a_camera_thread()
    assert [email.to for email in sent] == ["user2@example.com"]


def test_the_rules_own_cooldown_sets_the_pace(db_session, sent):
    """A second limit of the same length would drop every other alert."""
    _settings(db_session, 1, min_seconds_between_alerts=300)
    rule = _rule(db_session)
    _detect_from_a_camera_thread()
    _detect_from_a_camera_thread()
    assert len(sent) == 1
    rule.last_triggered_at = datetime.utcnow() - timedelta(seconds=rule.cooldown_seconds)
    db_session.commit()
    _detect_from_a_camera_thread()
    assert len(sent) == 2


@pytest.mark.parametrize("settings", [None, {"email_address": None}, {"email_enabled": False}])
def test_no_way_to_send_is_reported(db_session, sent, settings):
    if settings is not None:
        _settings(db_session, 1, **settings)
    result = automation_engine.execute_alert_action({}, "Bob", "front", db_session)
    assert result["success"] is False
    assert "Alert Settings" in result["error"]


def test_an_alert_that_cannot_be_queued_is_not_a_success(db_session, sent):
    _settings(db_session, 1)
    result = automation_engine.execute_alert_action({}, "Bob", "front", db_session)
    assert result["success"] is False


def test_a_failure_on_the_app_loop_is_logged(caplog):
    async def fail():
        raise ValueError("mail server is down")

    async def app():
        before = asyncio.all_tasks()
        notification_dispatch.set_app_loop(asyncio.get_running_loop())
        assert notification_dispatch.run_from_thread(fail()) is True
        await asyncio.sleep(0)
        await asyncio.gather(*(asyncio.all_tasks() - before))

    try:
        asyncio.run(app())
    finally:
        notification_dispatch.set_app_loop(None)
    assert "mail server is down" in caplog.text
