# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""A viewer may look, and manage their own account. Nothing else."""
import re
from contextlib import nullcontext

import pytest
from fastapi.routing import APIRoute
from starlette.websockets import WebSocketDisconnect

from backend.core import auth
from backend.main import app
from tests.test_route_authorization import _walk_routes

NEW_PASSWORD = "Another1!pw"


def _calls(dependant):
    for dependency in dependant.dependencies:
        yield dependency.call
        yield from _calls(dependency)


def _write_routes():
    """Every route that changes something and signs people in with an account."""
    for route, path, inherited in _walk_routes(app.routes):
        if not isinstance(route, APIRoute):
            continue
        calls = set(_calls(route.dependant)) | {
            getattr(item, "dependency", None) for item in inherited}
        if not calls & {auth.get_current_user, auth.get_current_active_user}:
            continue
        for method in sorted(route.methods - {"GET", "HEAD", "OPTIONS"}):
            yield method, re.sub(r"{[^}]*}", "1", path)


def test_every_other_write_is_refused(client, auth_headers):
    routes = [(m, p) for m, p in _write_routes() if not auth._viewer_may_write(p)]
    assert len(routes) > 80  # the walk really found the application
    answers = {(m, p): client.request(m, p, headers=auth_headers) for m, p in routes}
    assert [key for key, r in answers.items()
            if r.status_code != 403 or "view-only" not in r.text] == []


@pytest.mark.parametrize("path,allowed", [
    ("/api/recordings/export", True),
    ("/api/recordings/exportable", False),
    ("/api/token/revoke-everything", False),
    ("/api/users/1", True),
    ("/api/users-import", False),
])
def test_allowed_paths_match_exactly(path, allowed):
    assert auth._viewer_may_write(path) is allowed


@pytest.mark.parametrize("method,path,body", [
    ("POST", "", {"username": "extra", "password": NEW_PASSWORD, "role": "admin"}),
    ("PUT", "{other}", {"display_name": "x"}),
    ("DELETE", "{other}", None),
    ("PATCH", "{other}/role", {"role": "viewer"}),
    ("PATCH", "{me}/role", {"role": "admin"}),
    ("POST", "{other}/password", {"current_password": "x", "new_password": NEW_PASSWORD}),
    ("PUT", "{other}/preferences", {}),
    ("POST", "{other}/link-face", {"face_profile_name": "x"}),
    ("DELETE", "{other}/link-face", None),
    ("PUT", "{me}/camera-permissions", {"camera_ids": []}),
    ("POST", "{other}/push-token?token=x&platform=ios", None),
])
def test_account_routes_protect_other_accounts(
        client, auth_headers, admin_user, test_user, method, path, body):
    url = "/api/users/" + path.format(other=admin_user.id, me=test_user.id)
    response = client.request(method, url, json=body, headers=auth_headers)
    assert response.status_code == 403, response.text


def test_a_viewer_cannot_promote_themselves_in_their_profile(
        client, db_session, auth_headers, test_user):
    client.put(f"/api/users/{test_user.id}", json={"role": "admin"}, headers=auth_headers)
    db_session.refresh(test_user)
    assert test_user.role == "viewer"


def test_notification_providers_belong_to_their_owner(client, auth_headers, admin_auth_headers):
    created = client.post("/api/notification-providers/", headers=admin_auth_headers, json={
        "provider_type": "discord", "provider_name": "Mine",
        "config": {"webhook_url": "https://discord.com/api/webhooks/1/abc"}})
    url = f"/api/notification-providers/{created.json()['id']}"
    assert client.put(url, json={"enabled": False}, headers=auth_headers).status_code == 404
    assert client.delete(url, headers=auth_headers).status_code == 404
    assert client.post(f"{url}/test", json={"recipient": "x"}, headers=auth_headers).status_code == 404


@pytest.mark.parametrize("role,code", [("viewer", 1008), ("user", 1011)])
def test_two_way_audio_needs_more_than_a_viewer(
        client, db_session, auth_headers, test_user, monkeypatch, role, code):
    """It plays sound through the camera. A user gets as far as the missing audio packages."""
    monkeypatch.setattr("backend.database.utils.get_db_context", lambda: nullcontext(db_session))
    monkeypatch.setattr("backend.api.routes.two_way_audio.AUDIO_AVAILABLE", False)
    test_user.role = role
    db_session.commit()
    token = auth_headers["Authorization"].split()[1]
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(f"/api/audio/ws/1?token={token}") as socket:
            socket.receive_json()
            socket.receive_json()
    assert closed.value.code == code
