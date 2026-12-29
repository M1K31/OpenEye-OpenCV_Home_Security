# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""Deactivating an account ends its access, including a session already open."""
import re

import pytest
from fastapi.routing import APIRoute
from starlette.websockets import WebSocketDisconnect

from backend.core import auth
from backend.main import app
from tests.test_route_authorization import _walk_routes
from tests.test_viewer_is_read_only import _calls


def _signed_in_routes():
    """Every route that signs people in with an account's bearer token."""
    for route, path, inherited in _walk_routes(app.routes):
        if not isinstance(route, APIRoute):
            continue
        calls = set(_calls(route.dependant)) | {
            getattr(item, "dependency", None) for item in inherited}
        if auth.get_current_user in calls or auth.get_current_active_user in calls:
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                yield method, re.sub(r"{[^}]*}", "1", path)


@pytest.fixture
def disabled_headers(client, admin_auth_headers, user_auth_headers, test_user):
    """A session opened before an administrator deactivated the account."""
    response = client.put(f"/api/users/{test_user.id}", json={"is_active": False},
                          headers=admin_auth_headers)
    assert response.json()["is_active"] is False
    return user_auth_headers


def test_every_route_refuses_a_disabled_account(client, disabled_headers):
    routes = list(_signed_in_routes())
    assert len(routes) > 150  # the walk really found the application
    answers = {(m, p): client.request(m, p, headers=disabled_headers) for m, p in routes}
    assert [key for key, r in answers.items()
            if r.status_code != 400 or "Inactive user" not in r.text] == []


@pytest.mark.parametrize("path", ["/api/ws/statistics", "/api/audio/ws/1"])
def test_live_connections_refuse_a_disabled_account(client, db_session, disabled_headers, path, monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr("backend.database.utils.get_db_context", lambda: nullcontext(db_session))
    token = disabled_headers["Authorization"].split()[1]
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect(f"{path}?token={token}") as socket:
            socket.receive_json()
    assert refused.value.code == 1008
