# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""Settings must read back as saved, and only for people allowed to change them."""
import asyncio
from contextlib import contextmanager

import pytest

from backend.core.alert_manager import AlertManager
from backend.database import alert_models, crud

SWITCHES = ("hardware_video_encoding", "reduce_motion", "use_8pt_grid",
            "enhanced_touch_targets", "show_focus_indicators")


@pytest.mark.parametrize("value", [True, False])
def test_switches_read_back_as_saved(client, admin_auth_headers, value):
    body = dict.fromkeys(SWITCHES, value)
    assert client.patch("/api/settings", json=body, headers=admin_auth_headers).status_code == 200
    saved = client.get("/api/settings", headers=admin_auth_headers).json()
    assert {key: saved[key] for key in SWITCHES} == body


@pytest.mark.parametrize("stored,kind,expected", [
    ("False", "int", False),  # written by earlier versions
    ("True", "int", True),
    ("0", "int", 0),
    ("5", "int", 5),
    ("false", "boolean", False),
    ("1.5", "float", 1.5),
    ("nonsense", "int", "nonsense"),
    ("False", "string", "False"),
])
def test_stored_values_are_read_as_their_type(db_session, stored, kind, expected):
    row = crud.set_system_setting(db_session, "key", stored, kind)
    value = crud.parse_system_setting(row)
    assert value == expected and type(value) is type(expected)


def test_a_single_setting_can_be_read(client, admin_auth_headers):
    client.patch("/api/settings", json={"cycle_interval": 7}, headers=admin_auth_headers)
    response = client.get("/api/settings/cycle_interval", headers=admin_auth_headers)
    assert response.status_code == 200
    assert response.json()["setting_value"] == "7"


def test_defaults_can_be_initialized(client, admin_auth_headers):
    response = client.post("/api/settings/initialize", headers=admin_auth_headers)
    assert response.json()["status"] == "initialized"


def test_path_check_uses_the_data_root(client, admin_auth_headers):
    from backend.core.paths import resolve_under_data_root

    response = client.post("/api/settings/validate-path", json={"path": "some-folder"},
                           headers=admin_auth_headers)
    assert response.json()["absolute_path"] == str(resolve_under_data_root("some-folder"))


@pytest.mark.parametrize("method,path,body", [
    ("PATCH", "/api/settings", {"theme": "light"}),
    ("POST", "/api/settings/validate-path", {"path": "x", "create_if_missing": True}),
    ("DELETE", "/api/settings/theme", None),
    ("POST", "/api/ecosystem/secret/generate", None),
    ("PATCH", "/api/cameras/test_camera_1", {"motion_detection_enabled": False}),
    ("DELETE", "/api/cameras/test_camera_1", None),
    ("POST", "/api/metrics/performance/reset", None),
    ("DELETE", "/api/recordings/1", None),
])
def test_a_viewer_cannot_change_the_system(client, auth_headers, test_camera, method, path, body):
    response = client.request(method, path, json=body, headers=auth_headers)
    assert response.status_code == 403, response.text


def test_settings_writes_need_an_administrator_not_just_a_user(client, db_session, test_user, auth_headers):
    test_user.role = "user"
    db_session.commit()
    assert client.patch("/api/settings", json={"theme": "light"}, headers=auth_headers).status_code == 403
    assert client.patch("/api/cameras/none", json={}, headers=auth_headers).status_code == 404


def test_a_viewer_can_still_manage_their_own_account(client, test_user, auth_headers):
    assert client.get("/api/settings", headers=auth_headers).status_code == 200
    assert client.put(f"/api/users/{test_user.id}", json={"display_name": "Me"},
                      headers=auth_headers).status_code == 200


def test_object_alert_switches_are_saved(client, admin_auth_headers):
    off = {"object_detection_alerts_enabled": False, "vehicle_alerts_enabled": False,
           "animal_alerts_enabled": False, "package_alerts_enabled": False,
           "identified_object_alerts_enabled": False}
    assert client.post("/api/alerts/config", json=off, headers=admin_auth_headers).status_code == 201
    saved = client.get("/api/alerts/config", headers=admin_auth_headers).json()[0]
    assert {key: saved[key] for key in off} == off


def test_alert_settings_belong_to_their_owner(client, admin_auth_headers, auth_headers, admin_user):
    mine = client.post("/api/alerts/config", headers=admin_auth_headers, json={
        "user_id": 999, "email_address": "owner@example.com"}).json()
    assert mine["user_id"] == admin_user.id
    assert client.get("/api/alerts/config?user_id=" + str(admin_user.id), headers=auth_headers).json() == []
    path = f"/api/alerts/config/{mine['id']}"
    assert client.put(path, json={}, headers=auth_headers).status_code == 404
    assert client.delete(path, headers=auth_headers).status_code == 404
    assert client.post("/api/alerts/test", headers=auth_headers, json={
        "alert_config_id": mine["id"], "channel": "email"}).status_code == 404


def _add_provider(client, headers):
    return client.post("/api/notification-providers/", headers=headers, json={
        "provider_type": "discord", "provider_name": "Alerts",
        "config": {"webhook_url": "https://discord.com/api/webhooks/1/abc"}})


def test_provider_works_without_a_dedicated_key(client, admin_auth_headers, monkeypatch):
    monkeypatch.delenv("NOTIFICATION_ENCRYPTION_KEY", raising=False)
    assert _add_provider(client, admin_auth_headers).status_code == 201
    listed = client.get("/api/notification-providers/", headers=admin_auth_headers)
    assert listed.status_code == 200 and listed.json()["total"] == 1


def test_an_unreadable_provider_is_listed_with_the_reason(client, admin_auth_headers, monkeypatch):
    from cryptography.fernet import Fernet

    _add_provider(client, admin_auth_headers)
    monkeypatch.setenv("NOTIFICATION_ENCRYPTION_KEY", Fernet.generate_key().decode())
    listed = client.get("/api/notification-providers/", headers=admin_auth_headers)
    assert listed.status_code == 200
    assert "enter them again" in listed.json()["providers"][0]["test_error"]


OVERLAY = {
    "overlay_enabled": True,
    "overlay_timestamp_enabled": False,
    "overlay_custom_text": "Front door",
    "overlay_position": "bottom-right",
    "overlay_font_size": 2,
    "overlay_font_color": "yellow",
}


def test_overlay_settings_read_back_as_saved(client, user_auth_headers, db_session):
    crud.create_camera(db_session, {
        "camera_id": "overlay_cam", "camera_type": "mock", "source": "mock"})
    url = "/api/cameras/overlay_cam"
    assert client.patch(url, json=OVERLAY, headers=user_auth_headers).status_code == 200
    saved = client.get(url, headers=user_auth_headers).json()
    assert {key: saved[key] for key in OVERLAY} == OVERLAY


def test_saved_overlay_reaches_a_running_camera(monkeypatch):
    """A save reloads the camera, and a restart reads the same values."""
    from contextlib import nullcontext
    from unittest.mock import MagicMock

    from backend.core import camera_manager as module

    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = MagicMock(**OVERLAY)
    monkeypatch.setattr(module, "get_db_context", lambda: nullcontext(db))
    camera = MagicMock(camera_id="overlay_cam")
    module.Camera.reload_settings_from_db(camera)
    assert {key: getattr(camera, key) for key in OVERLAY} == OVERLAY


@pytest.mark.parametrize("trigger,arguments", [
    ("trigger_motion_alert", ("cam",)),
    ("trigger_motion_without_face_alert", ("cam",)),
    ("trigger_face_recognition_alert", ("cam", "Ann", 0.9, True)),
    ("trigger_recording_alert", ("cam", True)),
    ("trigger_object_detection_alert", ("cam", "vehicle", "car")),
])
def test_one_persons_alert_does_not_hold_back_anothers(
        db_session, monkeypatch, trigger, arguments):
    switches = {column.name: True for column in alert_models.AlertConfiguration.__table__.columns
                if column.name.endswith("alerts_enabled")}
    owners = [alert_models.AlertConfiguration(user_id=n, quiet_hours_enabled=False, **switches)
              for n in (1, 2)]
    db_session.add_all(owners)
    db_session.commit()
    ids = [owner.id for owner in owners]

    sent = []

    async def record(self, **kwargs):
        sent.append(kwargs["config"].id)

    @contextmanager
    def session():
        yield db_session

    monkeypatch.setattr("backend.core.alert_manager.get_db_context", session)
    monkeypatch.setattr(AlertManager, "_send_notifications", record)
    monkeypatch.setattr(AlertManager, "_get_ecosystem_client", lambda self: None)
    manager = AlertManager()
    asyncio.run(getattr(manager, trigger)(*arguments))
    assert sorted(sent) == ids
    asyncio.run(getattr(manager, trigger)(*arguments))  # a repeat is still held back
    assert sorted(sent) == ids
