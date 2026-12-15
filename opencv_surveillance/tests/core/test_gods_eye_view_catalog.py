# Copyright (c) 2025 Mikel Smart
# This file is part of OpenEye-OpenCV_Home_Security
"""
Tests for the God's Eye View catalog export (backend/core/gods_eye_view.py) and
the opt-in / local-only guard helpers on the integration routes.

The catalog is what a user saves to the local file God's Eye View's
CCTV_SOURCES_FILE points at, so the entry schema and the omit-when-unlocated
rule are the contract these tests pin.
"""
from types import SimpleNamespace

import pytest

from backend.core.gods_eye_view import (
    DEFAULT_FOV_DEG,
    build_gods_eye_view_catalog,
    camera_to_catalog_entry,
    snapshot_signature,
    snapshot_url_for,
)

BASE_URL = "http://openeye.local:8000"


def _camera(camera_id="front_door", latitude=40.0, longitude=-73.0,
            heading_deg=90.0, fov_deg=60.0):
    return SimpleNamespace(
        camera_id=camera_id,
        latitude=latitude,
        longitude=longitude,
        heading_deg=heading_deg,
        fov_deg=fov_deg,
    )


def test_located_camera_produces_full_entry():
    entry = camera_to_catalog_entry(_camera(), BASE_URL)
    assert entry is not None
    assert entry["id"] == "openeye-front_door"
    assert entry["name"] == "front_door"
    assert entry["feedType"] == "image"
    assert entry["provider"] == "OpenEye"
    assert entry["sourceKind"] == "openeye"
    assert entry["lat"] == 40.0
    assert entry["lon"] == -73.0
    assert entry["fovDeg"] == 60.0
    assert entry["headingDeg"] == 90.0
    assert entry["headingConfidence"] == "high"
    # url and snapshotUrl both point at this camera's snapshot endpoint.
    expected = (
        "http://openeye.local:8000"
        "/api/integrations/gods-eye-view/cameras/front_door/snapshot.jpg"
    )
    assert entry["snapshotUrl"] == expected
    assert entry["url"] == expected


def test_camera_without_coordinates_is_omitted():
    assert camera_to_catalog_entry(_camera(latitude=None), BASE_URL) is None
    assert camera_to_catalog_entry(_camera(longitude=None), BASE_URL) is None


def test_nan_coordinate_is_omitted():
    assert camera_to_catalog_entry(_camera(latitude=float("nan")), BASE_URL) is None


def test_missing_heading_leaves_heading_keys_out():
    entry = camera_to_catalog_entry(_camera(heading_deg=None), BASE_URL)
    assert entry is not None
    assert "headingDeg" not in entry
    assert "headingConfidence" not in entry


def test_heading_is_normalized_into_0_360():
    # An out-of-range bearing must be wrapped, not passed through — God's Eye
    # View draws the viewshed cone straight from headingDeg.
    assert camera_to_catalog_entry(_camera(heading_deg=450.0), BASE_URL)["headingDeg"] == 90.0
    assert camera_to_catalog_entry(_camera(heading_deg=-90.0), BASE_URL)["headingDeg"] == 270.0


def test_missing_fov_falls_back_to_default():
    entry = camera_to_catalog_entry(_camera(fov_deg=None), BASE_URL)
    assert entry is not None
    assert entry["fovDeg"] == DEFAULT_FOV_DEG


def test_bool_is_not_treated_as_a_coordinate():
    # A stray True must not be read as the number 1.0 and placed on the globe.
    assert camera_to_catalog_entry(_camera(latitude=True), BASE_URL) is None


def test_snapshot_url_strips_trailing_slash_and_encodes_id():
    url = snapshot_url_for("cam/with space", "http://host:8000/")
    assert url == (
        "http://host:8000"
        "/api/integrations/gods-eye-view/cameras/cam%2Fwith%20space/snapshot.jpg"
    )


def test_snapshot_signature_is_hmac_of_camera_id():
    # Deterministic, hex-encoded, bound to both the id and the secret, and
    # domain-separated with a fixed label: a leaked signature authorizes only
    # this one camera and cannot collide with a bare-value HMAC elsewhere.
    import hashlib
    import hmac as _hmac

    expected = _hmac.new(
        b"s3cret", b"gev-snapshot:front_door", hashlib.sha256).hexdigest()
    assert snapshot_signature("front_door", "s3cret") == expected
    assert snapshot_signature("front_door", "s3cret") != snapshot_signature(
        "back_door", "s3cret")
    assert snapshot_signature("front_door", "s3cret") != snapshot_signature(
        "front_door", "other")


def test_snapshot_url_embeds_signature_not_secret_when_given():
    secret = "s3cret/+token"
    url = snapshot_url_for("front_door", BASE_URL, secret=secret)
    sig = snapshot_signature("front_door", secret)
    assert url == (
        "http://openeye.local:8000"
        "/api/integrations/gods-eye-view/cameras/front_door/snapshot.jpg"
        f"?sig={sig}"
    )
    # The raw secret never appears in the URL.
    assert "s3cret" not in url
    assert "token=" not in url


def test_catalog_entry_embeds_signature_in_snapshot_url():
    entry = camera_to_catalog_entry(_camera(), BASE_URL, secret="abc123")
    sig = snapshot_signature("front_door", "abc123")
    assert entry["snapshotUrl"].endswith(f"/snapshot.jpg?sig={sig}")
    assert "abc123" not in entry["snapshotUrl"]
    assert entry["url"] == entry["snapshotUrl"]


def test_build_catalog_threads_secret_through_as_signature():
    catalog = build_gods_eye_view_catalog(
        [_camera(camera_id="a")], BASE_URL, secret="tok")
    sig = snapshot_signature("a", "tok")
    assert catalog[0]["snapshotUrl"].endswith(f"?sig={sig}")
    assert "tok" not in catalog[0]["snapshotUrl"].rsplit("sig=", 1)[0]


def test_build_catalog_filters_and_preserves_order():
    cameras = [
        _camera(camera_id="a"),
        _camera(camera_id="b", latitude=None),   # omitted
        _camera(camera_id="c"),
    ]
    catalog = build_gods_eye_view_catalog(cameras, BASE_URL)
    assert [e["id"] for e in catalog] == ["openeye-a", "openeye-c"]


def test_build_catalog_empty_when_nothing_located():
    cameras = [_camera(camera_id="a", latitude=None, longitude=None)]
    assert build_gods_eye_view_catalog(cameras, BASE_URL) == []


# --- Integration-route guard helpers ---------------------------------------

from backend.api.routes import integrations as integ


_LONG_TOKEN = "x" * integ.GODS_EYE_VIEW_MIN_TOKEN_LEN


@pytest.mark.parametrize("value,expected", [
    ("true", True), ("1", True), ("yes", True), ("on", True), ("TRUE", True),
    ("false", False), ("0", False), ("", False), ("nope", False),
])
def test_enabled_flag_reads_env(monkeypatch, value, expected):
    monkeypatch.setenv(integ.GODS_EYE_VIEW_ENABLED_ENV, value)
    assert integ._gods_eye_view_enabled() is expected


def test_enabled_flag_defaults_off(monkeypatch):
    monkeypatch.delenv(integ.GODS_EYE_VIEW_ENABLED_ENV, raising=False)
    assert integ._gods_eye_view_enabled() is False


def _request_from(peer_host=None, host_header=None, headers=None, query=None):
    client = None if peer_host is None else SimpleNamespace(host=peer_host)
    hdrs = {}
    if host_header is not None:
        hdrs["host"] = host_header
    if headers:
        hdrs.update(headers)  # keys must be lowercase (route reads lowercase)
    return SimpleNamespace(client=client, headers=hdrs, query_params=(query or {}))


@pytest.mark.parametrize("host,expected", [
    ("127.0.0.1", True),
    ("::1", True),
    ("192.168.1.50", True),
    ("10.0.0.4", True),
    ("169.254.1.1", True),          # link-local
    ("::ffff:192.168.1.5", True),   # IPv4-mapped private
    ("8.8.8.8", False),             # public
    ("::ffff:8.8.8.8", False),      # IPv4-mapped public
    ("not-an-ip", False),
    (None, False),
])
def test_client_is_local(host, expected):
    assert integ._client_is_local(_request_from(host)) is expected


def test_cidr_allowlist_replaces_broad_private_check(monkeypatch):
    # With an allowlist set, a private peer OUTSIDE the ranges is rejected even
    # though the default check would have accepted it.
    monkeypatch.setenv(integ.GODS_EYE_VIEW_ALLOWED_CIDRS_ENV, "192.168.1.0/24")
    assert integ._client_is_local(_request_from("192.168.1.50")) is True
    assert integ._client_is_local(_request_from("192.168.2.50")) is False
    assert integ._client_is_local(_request_from("127.0.0.1")) is False
    assert integ._client_is_local(_request_from("8.8.8.8")) is False


def test_cidr_allowlist_matches_ipv4_mapped_peer(monkeypatch):
    # An IPv4-mapped IPv6 peer is unwrapped before the CIDR test.
    monkeypatch.setenv(integ.GODS_EYE_VIEW_ALLOWED_CIDRS_ENV, "192.168.1.0/24")
    assert integ._client_is_local(_request_from("::ffff:192.168.1.5")) is True


def test_cidr_allowlist_single_host_and_multiple_ranges(monkeypatch):
    monkeypatch.setenv(integ.GODS_EYE_VIEW_ALLOWED_CIDRS_ENV, "127.0.0.1/32, 10.0.0.0/8")
    assert integ._client_is_local(_request_from("127.0.0.1")) is True
    assert integ._client_is_local(_request_from("10.9.9.9")) is True
    assert integ._client_is_local(_request_from("127.0.0.2")) is False


def test_cidr_allowlist_ignores_invalid_entries(monkeypatch):
    # A typo'd range is skipped (not treated as "allow all"); the valid one still
    # applies.
    monkeypatch.setenv(integ.GODS_EYE_VIEW_ALLOWED_CIDRS_ENV, "not-a-cidr, 192.168.1.0/24")
    assert integ._client_is_local(_request_from("192.168.1.5")) is True
    assert integ._client_is_local(_request_from("10.0.0.1")) is False


def test_blank_cidr_env_keeps_default_private_check(monkeypatch):
    monkeypatch.setenv(integ.GODS_EYE_VIEW_ALLOWED_CIDRS_ENV, "   ,  ")
    assert integ._client_is_local(_request_from("192.168.1.50")) is True
    assert integ._client_is_local(_request_from("8.8.8.8")) is False


def test_request_host_strips_port_and_brackets():
    assert integ._request_host(_request_from("127.0.0.1", "openeye.local:8000")) == "openeye.local"
    assert integ._request_host(_request_from("127.0.0.1", "[::1]:8000")) == "::1"
    assert integ._request_host(_request_from("127.0.0.1", "")) is None


def test_host_allowlist_accepts_loopback_and_configured_base(monkeypatch):
    monkeypatch.setenv(integ.GODS_EYE_VIEW_BASE_URL_ENV, "http://openeye.local:8000")
    monkeypatch.delenv(integ.GODS_EYE_VIEW_ALLOWED_HOSTS_ENV, raising=False)
    assert integ._host_is_allowed(_request_from("192.168.1.9", "openeye.local:8000")) is True
    assert integ._host_is_allowed(_request_from("127.0.0.1", "localhost:8000")) is True


def test_host_allowlist_rejects_dns_rebinding_host(monkeypatch):
    # The DNS-rebinding case: peer IP is local, but the Host is the attacker's.
    monkeypatch.setenv(integ.GODS_EYE_VIEW_BASE_URL_ENV, "http://openeye.local:8000")
    monkeypatch.delenv(integ.GODS_EYE_VIEW_ALLOWED_HOSTS_ENV, raising=False)
    assert integ._host_is_allowed(_request_from("127.0.0.1", "evil.example.com")) is False
    assert integ._host_is_allowed(_request_from("127.0.0.1", None)) is False


def test_host_allowlist_honors_extra_env(monkeypatch):
    monkeypatch.setenv(integ.GODS_EYE_VIEW_BASE_URL_ENV, "http://openeye.local:8000")
    monkeypatch.setenv(integ.GODS_EYE_VIEW_ALLOWED_HOSTS_ENV, "nas.home, globe.home")
    assert integ._host_is_allowed(_request_from("10.0.0.5", "globe.home:8000")) is True


def _camera_row(is_active=True, latitude=40.0, longitude=-73.0):
    return SimpleNamespace(is_active=is_active, latitude=latitude, longitude=longitude)


def test_only_located_active_cameras_are_published():
    # Matches the cameras the catalog builder emits, so the snapshot endpoint
    # cannot be used to read frames from a camera the user never placed.
    assert integ._camera_is_published(_camera_row()) is True
    assert integ._camera_is_published(_camera_row(latitude=None)) is False
    assert integ._camera_is_published(_camera_row(longitude=None)) is False
    assert integ._camera_is_published(_camera_row(is_active=False)) is False
    assert integ._camera_is_published(None) is False


# --- Shared-secret token authentication ------------------------------------

def test_provided_tokens_collects_both_headers():
    assert integ._provided_tokens(
        _request_from(headers={"authorization": "Bearer abc"})) == ["abc"]
    assert integ._provided_tokens(
        _request_from(headers={integ.GODS_EYE_VIEW_TOKEN_HEADER: "def"})) == ["def"]
    # Both headers are returned (not first-wins), so a proxy-injected
    # Authorization header can't mask a correct dedicated-header token.
    assert integ._provided_tokens(
        _request_from(headers={"authorization": "Bearer hdr",
                               integ.GODS_EYE_VIEW_TOKEN_HEADER: "other"})) == [
        "hdr", "other"]
    assert integ._provided_tokens(_request_from()) == []


def test_provided_tokens_ignores_query_string():
    # The reusable master token must never be read from the URL — a query token
    # would end up in access logs. Only headers are honored.
    assert integ._provided_tokens(_request_from(query={"token": "ghi"})) == []


def test_token_matches_requires_configured_secret(monkeypatch):
    monkeypatch.delenv(integ.GODS_EYE_VIEW_TOKEN_ENV, raising=False)
    # No secret configured: nothing matches, even an empty presented token.
    assert integ._token_matches(
        _request_from(headers={"authorization": "Bearer "})) is False
    assert integ._token_matches(
        _request_from(headers={"authorization": "Bearer anything"})) is False


def test_token_matches_compares_configured_to_presented(monkeypatch):
    monkeypatch.setenv(integ.GODS_EYE_VIEW_TOKEN_ENV, "correct-horse")
    assert integ._token_matches(
        _request_from(headers={integ.GODS_EYE_VIEW_TOKEN_HEADER: "correct-horse"})) is True
    assert integ._token_matches(
        _request_from(headers={"authorization": "Bearer correct-horse"})) is True
    assert integ._token_matches(
        _request_from(headers={"authorization": "Bearer wrong"})) is False
    # A correct token in the query string must NOT authenticate.
    assert integ._token_matches(_request_from(query={"token": "correct-horse"})) is False
    assert integ._token_matches(_request_from()) is False


def test_token_matches_tries_both_headers(monkeypatch):
    # A wrong Authorization bearer must not mask a correct dedicated header.
    monkeypatch.setenv(integ.GODS_EYE_VIEW_TOKEN_ENV, "correct-horse")
    assert integ._token_matches(
        _request_from(headers={"authorization": "Bearer wrong",
                               integ.GODS_EYE_VIEW_TOKEN_HEADER: "correct-horse"})) is True


def test_token_matches_rejects_non_ascii_without_raising(monkeypatch):
    # hmac.compare_digest raises TypeError on a non-ASCII str; comparing bytes
    # must yield a clean False (a 403), never an uncaught 500.
    monkeypatch.setenv(integ.GODS_EYE_VIEW_TOKEN_ENV, "correct-horse")
    assert integ._token_matches(
        _request_from(headers={"authorization": "Bearer é-not-ascii"})) is False
    # A non-ASCII configured secret must also compare without raising.
    monkeypatch.setenv(integ.GODS_EYE_VIEW_TOKEN_ENV, "sécret")
    assert integ._token_matches(
        _request_from(headers={integ.GODS_EYE_VIEW_TOKEN_HEADER: "sécret"})) is True
    assert integ._token_matches(
        _request_from(headers={integ.GODS_EYE_VIEW_TOKEN_HEADER: "wrong"})) is False


# --- Per-camera snapshot signature -----------------------------------------

def test_snapshot_signature_matches_valid_sig_for_that_camera(monkeypatch):
    monkeypatch.setenv(integ.GODS_EYE_VIEW_TOKEN_ENV, "secret")
    good = snapshot_signature("front_door", "secret")
    assert integ._snapshot_signature_matches(
        _request_from(query={"sig": good}), "front_door") is True


def test_snapshot_signature_rejects_sig_for_a_different_camera(monkeypatch):
    # A signature minted for one camera must not authorize another — otherwise a
    # single leaked URL would unlock every camera's snapshot.
    monkeypatch.setenv(integ.GODS_EYE_VIEW_TOKEN_ENV, "secret")
    other = snapshot_signature("back_door", "secret")
    assert integ._snapshot_signature_matches(
        _request_from(query={"sig": other}), "front_door") is False


def test_snapshot_signature_rejects_missing_or_wrong_sig(monkeypatch):
    monkeypatch.setenv(integ.GODS_EYE_VIEW_TOKEN_ENV, "secret")
    assert integ._snapshot_signature_matches(_request_from(), "front_door") is False
    assert integ._snapshot_signature_matches(
        _request_from(query={"sig": "deadbeef"}), "front_door") is False


def test_snapshot_signature_false_without_configured_secret(monkeypatch):
    monkeypatch.delenv(integ.GODS_EYE_VIEW_TOKEN_ENV, raising=False)
    # Even a sig computed from an empty secret must not pass when unconfigured.
    assert integ._snapshot_signature_matches(
        _request_from(query={"sig": snapshot_signature("front_door", "")}),
        "front_door") is False


def test_snapshot_signature_rejects_non_ascii_without_raising(monkeypatch):
    # A non-ASCII ?sig= must compare to a clean False, not raise a 500.
    monkeypatch.setenv(integ.GODS_EYE_VIEW_TOKEN_ENV, "secret")
    assert integ._snapshot_signature_matches(
        _request_from(query={"sig": "é-not-ascii"}), "front_door") is False


# --- Guard: minimum token length (fail closed) -----------------------------

def _enable(monkeypatch, token):
    monkeypatch.setenv(integ.GODS_EYE_VIEW_ENABLED_ENV, "true")
    monkeypatch.setenv(integ.GODS_EYE_VIEW_TOKEN_ENV, token)
    monkeypatch.setenv(integ.GODS_EYE_VIEW_BASE_URL_ENV, "http://localhost:8000")
    monkeypatch.delenv(integ.GODS_EYE_VIEW_ALLOWED_HOSTS_ENV, raising=False)


def test_guard_rejects_short_token_with_503(monkeypatch):
    _enable(monkeypatch, "too-short")
    with pytest.raises(integ.HTTPException) as ei:
        integ._guard_gods_eye_view(_request_from("127.0.0.1", "localhost:8000"))
    assert ei.value.status_code == 503


def test_guard_passes_with_long_token_and_valid_credential(monkeypatch):
    # A long enough token, presented in a header from a local peer with an
    # allowed Host, clears every gate (no exception raised).
    _enable(monkeypatch, _LONG_TOKEN)
    integ._guard_gods_eye_view(
        _request_from("127.0.0.1", "localhost:8000",
                      headers={"authorization": f"Bearer {_LONG_TOKEN}"}))


def test_guard_404_when_disabled(monkeypatch):
    monkeypatch.setenv(integ.GODS_EYE_VIEW_ENABLED_ENV, "false")
    monkeypatch.setenv(integ.GODS_EYE_VIEW_TOKEN_ENV, _LONG_TOKEN)
    with pytest.raises(integ.HTTPException) as ei:
        integ._guard_gods_eye_view(_request_from("127.0.0.1", "localhost:8000"))
    assert ei.value.status_code == 404
