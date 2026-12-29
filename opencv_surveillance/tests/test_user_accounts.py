# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""Account behaviour the user pages depend on."""


def test_new_account_keeps_role_name_and_face(client, admin_auth_headers):
    created = client.post("/api/users/", headers=admin_auth_headers, json={
        "username": "second", "password": "Second1!pass", "role": "admin",
        "display_name": "Second Person", "face_profile_name": "Second"})
    assert created.status_code == 200, created.text
    body = created.json()
    assert (body["role"], body["display_name"], body["face_profile_name"]) == (
        "admin", "Second Person", "Second")


def test_new_account_defaults_to_viewer(client, admin_auth_headers):
    created = client.post("/api/users/", headers=admin_auth_headers, json={
        "username": "third", "password": "Third1!pass"})
    assert created.json()["role"] == "viewer"


def test_both_sign_in_routes_record_last_login(client, db_session, test_user):
    assert test_user.last_login is None
    client.post("/api/token", data={"username": "testuser", "password": "Testpass123!"})
    db_session.refresh(test_user)
    first = test_user.last_login
    assert first is not None

    client.post("/api/auth/login-2fa",
                json={"username": "testuser", "password": "Testpass123!"})
    db_session.refresh(test_user)
    assert test_user.last_login > first


def test_reset_check_does_not_reveal_whether_an_account_exists(client, test_user):
    def ask(name):
        return client.post("/api/auth/check-2fa-status", json={"username": name}).json()

    real, missing = ask("testuser"), ask("nobody")
    assert real["message"] == missing["message"]
    assert real["two_factor_enabled"] == missing["two_factor_enabled"]


def test_wrong_current_password_is_not_reported_as_an_expired_session(client, test_user, auth_headers):
    response = client.post(f"/api/users/{test_user.id}/password", headers=auth_headers, json={
        "current_password": "wrong", "new_password": "Another1!pass"})
    assert response.status_code == 400
    assert client.get("/api/users/me", headers=auth_headers).status_code == 200


def test_failed_sign_in_is_audited(client, test_user):
    from backend.core.audit_logger import get_audit_logger

    client.post("/api/token", data={"username": "testuser", "password": "nope"})
    assert "login_failed" in get_audit_logger().audit_log_path.read_text()
