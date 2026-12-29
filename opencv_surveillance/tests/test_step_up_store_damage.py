"""A damaged second-factor file is refused with a clear message, never read as empty."""
import pytest

pytest.importorskip("ecosystem_policy", reason="appecosystem-policy not installed")

from backend.core.ecosystem_hub_bridge import reset_policy_singletons


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "step_up.json"
    path.write_text("{damaged")
    monkeypatch.setenv("OPENEYE_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENEYE_STEP_UP_PATH", str(path))
    reset_policy_singletons()
    yield path
    reset_policy_singletons()


@pytest.mark.parametrize("path", [
    "/api/ecosystem/auth/step-up/totp/enroll",
    "/api/ecosystem/auth/step-up/totp/verify",
    "/api/ecosystem/policy/resume",
])
def test_a_damaged_store_is_refused_with_the_way_out(client, admin_auth_headers, store, path):
    answer = client.post(path, json={"totp_code": "123456"}, headers=admin_auth_headers)

    assert answer.status_code == 503, answer.text
    assert "damaged" in answer.json()["detail"]
    assert "backup" in answer.json()["detail"]
    assert str(store) not in answer.text
    assert store.read_text() == "{damaged"


def test_freeze_still_works_with_a_damaged_store(client, admin_auth_headers, store):
    assert client.post("/api/ecosystem/policy/freeze", json={}, headers=admin_auth_headers).status_code == 200
    state = client.get("/api/ecosystem/policy/state", headers=admin_auth_headers)
    assert state.json()["frozen"] is True


def test_an_unreadable_store_is_not_called_damaged(client, admin_auth_headers, store):
    """Moving the file away would throw good credentials away."""
    store.unlink()
    store.mkdir()
    answer = client.post("/api/ecosystem/auth/step-up/totp/enroll", json={}, headers=admin_auth_headers)

    assert answer.status_code == 503, answer.text
    assert "Try again" in answer.json()["detail"]
    assert "move it away" not in answer.json()["detail"]
