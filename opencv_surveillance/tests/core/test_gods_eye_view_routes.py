# Copyright (c) 2025 Mikel Smart
# This file is part of OpenEye-OpenCV_Home_Security
"""
Route-level tests for the God's Eye View bridge endpoints, driven through a
FastAPI TestClient.

The security guarantees live in the request guard and the two handlers in
backend/api/routes/integrations.py, so these exercise them end to end: the guard
order (disabled → no/short token → bad credential → non-local peer → bad Host),
the query-token rejection, the per-camera signature scoping, the published-only
rule, and the snapshot encode/stale paths.

What is faked, and why:
  * the DB session (dependency override) — these tests assert routing/auth, not
    ORM behaviour, so a hand-built session returns the camera rows the test wants;
  * _client_is_local — the TCP peer address cannot be set portably through the
    test transport, so the guard's use of the peer check is driven directly
    (the IP-classification logic itself is unit-tested in
    test_gods_eye_view_catalog.py);
  * camera_manager.get_camera / get_live_frame / cv2.imencode — so the snapshot
    path does not need a real running camera or image buffer.
The Host header is real: the TestClient base_url sets it.
"""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException, status
from fastapi.testclient import TestClient

from backend.api.routes import integrations as integ
from backend.core import gods_eye_view as gev

GOOD_TOKEN = "t" * 40  # comfortably over GODS_EYE_VIEW_MIN_TOKEN_LEN
CATALOG = "/api/integrations/gods-eye-view/catalog.json"
SNAP = "/api/integrations/gods-eye-view/cameras/front_door/snapshot.jpg"


def _row(camera_id="front_door", is_active=True, latitude=40.0, longitude=-73.0,
         heading_deg=90.0, fov_deg=60.0):
    return SimpleNamespace(
        camera_id=camera_id, is_active=is_active, latitude=latitude,
        longitude=longitude, heading_deg=heading_deg, fov_deg=fov_deg)


class _FakeQuery:
    def __init__(self, all_=None, first_=None):
        self._all = all_ if all_ is not None else []
        self._first = first_

    def filter(self, *a, **k):
        return self

    def all(self):
        return list(self._all)

    def first(self):
        return self._first


class _FakeSession:
    def __init__(self, all_=None, first_=None):
        self._q = _FakeQuery(all_, first_)

    def query(self, *a, **k):
        return self._q


def _client(monkeypatch, *, enabled=True, token=GOOD_TOKEN,
            base_url="http://localhost:8000", allowed_hosts=None,
            local_peer=True, rows_all=None, row_first=None):
    """Build an isolated app + TestClient with the bridge configured as given."""
    monkeypatch.setenv(integ.GODS_EYE_VIEW_ENABLED_ENV, "true" if enabled else "false")
    if token is None:
        monkeypatch.delenv(integ.GODS_EYE_VIEW_TOKEN_ENV, raising=False)
    else:
        monkeypatch.setenv(integ.GODS_EYE_VIEW_TOKEN_ENV, token)
    # The allowlist is derived from the base URL's host; the TestClient's
    # base_url sets the Host header, so they agree unless a test diverges them.
    monkeypatch.setenv(integ.GODS_EYE_VIEW_BASE_URL_ENV, "http://localhost:8000")
    if allowed_hosts is None:
        monkeypatch.delenv(integ.GODS_EYE_VIEW_ALLOWED_HOSTS_ENV, raising=False)
    else:
        monkeypatch.setenv(integ.GODS_EYE_VIEW_ALLOWED_HOSTS_ENV, allowed_hosts)
    monkeypatch.setattr(integ, "_client_is_local", lambda request: local_peer)

    app = FastAPI()
    app.include_router(integ.router, prefix="/api")
    app.dependency_overrides[integ.get_db] = lambda: _FakeSession(rows_all, row_first)
    return TestClient(app, base_url=base_url)


def _bearer(token=GOOD_TOKEN):
    return {"Authorization": f"Bearer {token}"}


# --- Guard order -----------------------------------------------------------

def test_disabled_returns_404_for_both_endpoints(monkeypatch):
    c = _client(monkeypatch, enabled=False)
    assert c.get(CATALOG, headers=_bearer()).status_code == 404
    assert c.get(SNAP, headers=_bearer()).status_code == 404


def test_enabled_without_token_returns_503(monkeypatch):
    c = _client(monkeypatch, token=None)
    assert c.get(CATALOG, headers=_bearer()).status_code == 503


def test_short_token_returns_503(monkeypatch):
    c = _client(monkeypatch, token="too-short")
    assert c.get(CATALOG, headers=_bearer("too-short")).status_code == 503


def test_missing_credential_returns_403(monkeypatch):
    c = _client(monkeypatch)
    assert c.get(CATALOG).status_code == 403


def test_wrong_credential_returns_403(monkeypatch):
    c = _client(monkeypatch)
    assert c.get(CATALOG, headers=_bearer("x" * 40)).status_code == 403


def test_token_in_query_string_is_rejected(monkeypatch):
    # The master token must authenticate only via a header, never the URL.
    c = _client(monkeypatch)
    assert c.get(CATALOG, params={"token": GOOD_TOKEN}).status_code == 403


def test_non_local_peer_returns_403(monkeypatch):
    c = _client(monkeypatch, local_peer=False)
    assert c.get(CATALOG, headers=_bearer()).status_code == 403


def test_bad_host_returns_403(monkeypatch):
    # Valid credential + local peer, but the Host header is not on the allowlist.
    c = _client(monkeypatch, base_url="http://evil.example.com")
    assert c.get(CATALOG, headers=_bearer()).status_code == 403


def test_network_check_precedes_config_disclosure(monkeypatch):
    # A non-local caller hitting an enabled-but-unconfigured bridge must get the
    # peer 403, NOT the 503 that would reveal the bridge is enabled and
    # misconfigured. (Network checks run before the token-config check.)
    c = _client(monkeypatch, token=None, local_peer=False)
    assert c.get(CATALOG, headers=_bearer()).status_code == 403


def test_dedicated_header_authenticates_despite_wrong_bearer(monkeypatch):
    # A proxy-injected (wrong) Authorization header must not mask a correct
    # X-OpenEye-GEV-Token header.
    c = _client(monkeypatch, rows_all=[_row()])
    resp = c.get(CATALOG, headers={
        "Authorization": "Bearer wrong-token",
        integ.GODS_EYE_VIEW_TOKEN_HEADER: GOOD_TOKEN,
    })
    assert resp.status_code == 200


# --- catalog.json ----------------------------------------------------------

def test_catalog_happy_path_returns_located_cameras_with_signed_urls(monkeypatch):
    c = _client(monkeypatch, rows_all=[_row()])
    resp = c.get(CATALOG, headers=_bearer())
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    entry = body[0]
    assert entry["id"] == "openeye-front_door"
    sig = gev.snapshot_signature("front_door", GOOD_TOKEN)
    assert entry["snapshotUrl"].endswith(f"?sig={sig}")
    assert GOOD_TOKEN not in entry["snapshotUrl"]


# --- snapshot.jpg ----------------------------------------------------------

def _wire_snapshot(monkeypatch, *, frame=None, encode_ok=True):
    frame = frame if frame is not None else SimpleNamespace()
    monkeypatch.setattr(integ.camera_manager, "get_camera", lambda cid: object())
    monkeypatch.setattr(integ, "get_live_frame", lambda camera, cid: frame)
    monkeypatch.setattr(
        integ.cv2, "imencode",
        lambda ext, f, params: (encode_ok,
                                SimpleNamespace(tobytes=lambda: b"jpegbytes")))


def test_snapshot_valid_signature_returns_jpeg(monkeypatch):
    c = _client(monkeypatch, row_first=_row())
    _wire_snapshot(monkeypatch)
    sig = gev.snapshot_signature("front_door", GOOD_TOKEN)
    resp = c.get(SNAP, params={"sig": sig})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/jpeg"
    assert resp.content == b"jpegbytes"
    # A live frame must not be cached by an intermediary or browser.
    assert resp.headers.get("cache-control") == "no-store"


def test_snapshot_signature_for_other_camera_is_rejected(monkeypatch):
    # A signature minted for a different camera must not unlock this one.
    c = _client(monkeypatch, row_first=_row())
    _wire_snapshot(monkeypatch)
    wrong = gev.snapshot_signature("other_camera", GOOD_TOKEN)
    assert c.get(SNAP, params={"sig": wrong}).status_code == 403


def test_snapshot_token_header_also_authenticates(monkeypatch):
    c = _client(monkeypatch, row_first=_row())
    _wire_snapshot(monkeypatch)
    assert c.get(SNAP, headers=_bearer()).status_code == 200


def test_snapshot_signature_round_trips_for_camera_id_with_slash(monkeypatch):
    # The route captures camera_id with {camera_id:path}, so a slash in the id
    # survives routing. The signature is computed over the decoded id on both
    # sides (catalog builder and guard), so a signed URL for "garage/side" must
    # authenticate against the same path — verifying the two agree on the id.
    cam = "garage/side"
    c = _client(monkeypatch, row_first=_row(camera_id=cam))
    _wire_snapshot(monkeypatch)
    sig = gev.snapshot_signature(cam, GOOD_TOKEN)
    url = f"/api/integrations/gods-eye-view/cameras/{cam}/snapshot.jpg"
    assert c.get(url, params={"sig": sig}).status_code == 200
    # A signature for the id without the slash must not unlock the slashed id.
    wrong = gev.snapshot_signature("garage", GOOD_TOKEN)
    assert c.get(url, params={"sig": wrong}).status_code == 403


@pytest.mark.parametrize("row", [
    _row(is_active=False),           # inactive
    _row(latitude=None),             # unlocated
    None,                            # unknown camera
])
def test_snapshot_unpublished_camera_returns_404(monkeypatch, row):
    c = _client(monkeypatch, row_first=row)
    _wire_snapshot(monkeypatch)
    assert c.get(SNAP, headers=_bearer()).status_code == 404


def test_snapshot_camera_not_running_returns_404(monkeypatch):
    c = _client(monkeypatch, row_first=_row())
    _wire_snapshot(monkeypatch)
    monkeypatch.setattr(integ.camera_manager, "get_camera", lambda cid: None)
    assert c.get(SNAP, headers=_bearer()).status_code == 404


def test_snapshot_stale_frame_returns_503(monkeypatch):
    c = _client(monkeypatch, row_first=_row())
    _wire_snapshot(monkeypatch)

    def _stale(camera, cid):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="no fresh frame")

    monkeypatch.setattr(integ, "get_live_frame", _stale)
    assert c.get(SNAP, headers=_bearer()).status_code == 503


def test_snapshot_encode_failure_returns_503(monkeypatch):
    c = _client(monkeypatch, row_first=_row())
    _wire_snapshot(monkeypatch, encode_ok=False)
    assert c.get(SNAP, headers=_bearer()).status_code == 503
