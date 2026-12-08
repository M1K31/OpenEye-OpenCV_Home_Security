# Copyright (c) 2025 Mikel Smart
# This file is part of OpenEye-OpenCV_Home_Security

"""
Smart Home Integrations API Routes
"""

import hmac
import ipaddress
import logging
import os
from urllib.parse import urlsplit

import cv2
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session
from typing import Optional

from backend.core.auth import get_current_active_user, require_admin
from backend.core.gods_eye_view import build_gods_eye_view_catalog, snapshot_signature
from backend.core.live_frame import get_live_frame
from backend.core.camera_manager import manager as camera_manager
from backend.database.session import get_db
from backend.database import crud

router = APIRouter()
logger = logging.getLogger(__name__)


# These endpoints are NOT implemented, and now say so.
#
# Every configure route below used to accept a payload, return
# {"success": true, "message": "... configured"}, and discard the payload
# entirely — no storage, no call into the integration modules, nothing. The
# status routes then reported enabled=false forever. Verified live on
# 2026-08-03: an anonymous POST of a Home Assistant token returned success, and
# the status endpoint immediately reported the integration disabled.
#
# The payloads are third-party account credentials: Home Assistant long-lived
# tokens, Nest client secrets and refresh tokens, MQTT passwords. Accepting a
# credential, claiming success, and dropping it is worse than refusing it — the
# user believes the secret is stored and working, and has no reason to look
# again. 501 with an honest message is the correct answer until there is
# somewhere to put them.
#
# What is still missing is a persistence model: nothing in backend/database
# describes an integration, which is very likely why these were left as stubs in
# the first place. Secrets also need encrypting at rest before any of this
# stores anything real. See docs/INTEGRATIONS_ZONES_THEMES_PLAN.md workstream A.
_NOT_IMPLEMENTED = (
    "Smart-home integrations are not implemented yet. This endpoint previously "
    "reported success while discarding the credentials it was given; it now "
    "refuses them instead. No configuration has been stored."
)


def _not_implemented(kind: str):
    logger.info("Rejected %s integration config: feature not implemented", kind)
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=_NOT_IMPLEMENTED,
    )


# Pydantic Models


class HomeAssistantConfig(BaseModel):
    ha_url: str
    ha_token: str
    mqtt_enabled: bool = False
    mqtt_broker: Optional[str] = None
    mqtt_port: int = 1883
    mqtt_username: Optional[str] = None
    mqtt_password: Optional[str] = None


class HomeKitConfig(BaseModel):
    bridge_name: str = "OpenEye Bridge"
    pin_code: str = "031-45-154"


class NestConfig(BaseModel):
    project_id: str
    client_id: str
    client_secret: str
    refresh_token: str


# NOTE: these do NOT call the modules under backend/integrations/.
#
# The previous comment here claimed "actual implementations use the existing
# integration files", and each endpoint repeated the claim. No such call exists
# anywhere: homeassistant_integration.py, homekit_integration.py and
# nest_integrations.py have zero importers in the entire codebase. A comment
# asserting a connection that was never made is worse than no comment, because
# it stops the next reader from checking.


@router.post("/integrations/homeassistant/configure")
async def configure_home_assistant(
        config: HomeAssistantConfig,
        current_user=Depends(require_admin)):
    """Configure Home Assistant integration"""
    _not_implemented("Home Assistant")


@router.get("/integrations/homeassistant/status")
def get_home_assistant_status(current_user=Depends(get_current_active_user)):
    """Get Home Assistant integration status"""
    return {
        "enabled": False,
        "note": "Not implemented — see docs/INTEGRATIONS_ZONES_THEMES_PLAN.md",
    }


@router.post("/integrations/homekit/configure")
def configure_homekit(
        config: HomeKitConfig,
        current_user=Depends(require_admin)):
    """Configure HomeKit integration"""
    _not_implemented("HomeKit")


@router.get("/integrations/homekit/status")
def get_homekit_status(current_user=Depends(get_current_active_user)):
    """Get HomeKit integration status"""
    return {
        "enabled": False,
        "note": "Not implemented — see docs/INTEGRATIONS_ZONES_THEMES_PLAN.md",
    }


@router.post("/integrations/nest/configure")
def configure_nest(
        config: NestConfig,
        current_user=Depends(require_admin)):
    """Configure Google Nest integration"""
    _not_implemented("Google Nest")


@router.get("/integrations/nest/status")
def get_nest_status(current_user=Depends(get_current_active_user)):
    """Get Nest integration status"""
    return {
        "enabled": False,
        "note": "Not implemented — see docs/INTEGRATIONS_ZONES_THEMES_PLAN.md",
    }


@router.get("/integrations/nest/devices")
async def list_nest_devices(current_user=Depends(get_current_active_user)):
    """List all Google Nest devices"""
    return {"devices": [], "note": "Not implemented — no Nest integration is wired up"}


# ============================================================================
# ECOSYSTEM INTEGRATION SYNC (v3.11.0)
# ============================================================================


from backend.api.schemas import ecosystem as eco_schema


@router.get("/integrations/", response_model=eco_schema.IntegrationsResponse)
async def get_all_integrations(current_user=Depends(get_current_active_user)):
    """
    Get all configured integrations for ecosystem sync.
    
    Used by MagicMirror ecosystem module to sync integrations.
    """
    # TODO: Load actual configuration from database/files
    return eco_schema.IntegrationsResponse(
        homeassistant=eco_schema.IntegrationConfig(configured=False),
        homekit=eco_schema.IntegrationConfig(configured=False),
        googlenest=eco_schema.IntegrationConfig(configured=False)
    )


@router.post("/integrations/sync", response_model=eco_schema.IntegrationSyncResponse)
async def sync_integrations(
        request: eco_schema.IntegrationSyncRequest,
        current_user=Depends(require_admin)):
    """
    Sync integrations from a companion app.
    
    Merges integration configurations from MagicMirror or other ecosystem apps.
    """
    # Report these as SKIPPED, not synced.
    #
    # This used to append each supplied integration to `synced` and return
    # success=True, next to a "TODO: Save ..." comment — nothing was ever
    # written. A companion app calling this was told its configuration had been
    # accepted and would have had no reason to retry or warn anyone. Reporting
    # them as skipped keeps the response shape the ecosystem expects while
    # telling the truth about what happened.
    synced = []
    skipped = []
    conflicts = []

    for name, supplied in (
        ("homeassistant", request.homeassistant),
        ("homekit", request.homekit),
        ("googlenest", request.googlenest),
    ):
        if supplied:
            skipped.append(name)

    if skipped:
        logger.info(
            "Integration sync requested for %s but storage is not implemented; "
            "reported as skipped", ", ".join(skipped))

    return eco_schema.IntegrationSyncResponse(
        success=False if skipped else True,
        synced=synced,
        skipped=skipped,
        conflicts=conflicts
    )


# ============================================================================
# GOD'S EYE VIEW BRIDGE (v3.12.0)
# ============================================================================
#
# Export located cameras as a God's Eye View (https://github.com/bilawalsidhu/
# gods-eye-view, MIT) CCTV catalog so a user can see their own cameras on that
# 3D globe. God's Eye View itself is not modified: its CCTV_SOURCES_FILE is a
# path to a local JSON file (read with fs.readFileSync, not fetched), so the
# user saves this catalog to that file — the endpoint below is a convenience to
# generate it. God's Eye View's CCTV layer then fetches each camera's
# snapshotUrl directly. See backend/core/gods_eye_view.py.
#
# The whole surface is inert unless OPENEYE_GODS_EYE_VIEW_ENABLED is set. When
# it is, every request must carry a shared-secret credential, and two network
# checks apply on top as defense in depth.
#
#   1. Shared-secret credential — OPENEYE_GODS_EYE_VIEW_TOKEN must be set, and
#      every request must authenticate. If the integration is enabled but no
#      token is configured the endpoints fail closed (503) rather than fall back
#      to network-location trust.
#
#      catalog.json requires the token itself, sent as a header only
#      (Authorization: Bearer or X-OpenEye-GEV-Token), compared with
#      hmac.compare_digest. It is NOT accepted as a query parameter: the master
#      token authorizes every published camera, so it must not ride in a URL
#      that access logs would retain. This is the admin-facing endpoint the user
#      curls once to the catalog file.
#
#      The snapshot endpoint instead accepts a per-camera HMAC signature — the
#      ?sig= that the catalog embeds — recomputed from the path's camera id and
#      compared in constant time (the token is still accepted too, for direct
#      admin access). The signature, not the secret, is what rides in the
#      snapshot URL, so the master secret never reaches the catalog file, a
#      browser, or the access logs that record query strings. God's Eye View
#      fetches that URL SERVER-SIDE (its Node frame proxy) and has no per-source
#      header field, so the URL is the only channel for the snapshot fetch; a
#      signature leaked there exposes only that one camera's snapshot. The token
#      must be at least GODS_EYE_VIEW_MIN_TOKEN_LEN characters (fail closed
#      otherwise), since the network checks are the only brake on guessing.
#      Rotate by changing the env var and regenerating the catalog, which
#      invalidates every previously issued signature.
#
#   2. Peer address — the immediate TCP peer (request.client.host) must be
#      loopback or a private/link-local address. Forwarded headers
#      (X-Forwarded-For) are deliberately NOT trusted. The bridge should not run
#      behind a public-facing reverse proxy — the proxy would be the peer and
#      every internet client would look local. Set
#      OPENEYE_GODS_EYE_VIEW_ALLOWED_CIDRS to replace the broad private-range
#      test with a strict allowlist of networks (e.g. a single host or subnet),
#      for installs reachable on a wide private range such as a Docker bridge.
#
#   3. Host header — must match an allowlist derived from the configured public
#      base URL (plus loopback names), which defeats DNS rebinding.
#
# For same-host-only access, bind the OpenEye listener itself to loopback (e.g.
# uvicorn --host 127.0.0.1): OPENEYE_GODS_EYE_VIEW_PUBLIC_BASE_URL is not an
# access control — a LAN client can reach OpenEye's LAN address while sending
# "Host: localhost", which passes both network checks (the token still stops it).

GODS_EYE_VIEW_ENABLED_ENV = "OPENEYE_GODS_EYE_VIEW_ENABLED"
GODS_EYE_VIEW_BASE_URL_ENV = "OPENEYE_GODS_EYE_VIEW_PUBLIC_BASE_URL"
GODS_EYE_VIEW_ALLOWED_HOSTS_ENV = "OPENEYE_GODS_EYE_VIEW_ALLOWED_HOSTS"
GODS_EYE_VIEW_ALLOWED_CIDRS_ENV = "OPENEYE_GODS_EYE_VIEW_ALLOWED_CIDRS"
GODS_EYE_VIEW_TOKEN_ENV = "OPENEYE_GODS_EYE_VIEW_TOKEN"
GODS_EYE_VIEW_TOKEN_HEADER = "x-openeye-gev-token"
# A shared secret shorter than this is refused (fail closed). The token gates
# every published camera, the snapshot signatures are derived from it, and the
# only brake on online guessing is the network checks — so a weak, user-chosen
# secret is the realistic risk. 32 chars ≈ 128+ bits for a random token.
GODS_EYE_VIEW_MIN_TOKEN_LEN = 32
_DEFAULT_PUBLIC_BASE_URL = "http://localhost:8000"
# Loopback names always accepted — same-host is the baseline supported setup.
_ALWAYS_ALLOWED_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _gods_eye_view_enabled() -> bool:
    return os.getenv(GODS_EYE_VIEW_ENABLED_ENV, "false").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _gods_eye_view_base_url() -> str:
    return os.getenv(GODS_EYE_VIEW_BASE_URL_ENV, _DEFAULT_PUBLIC_BASE_URL)


def _gods_eye_view_token() -> str:
    return os.getenv(GODS_EYE_VIEW_TOKEN_ENV, "").strip()


def _provided_tokens(request: Request) -> list:
    """Every token the caller presented: the Authorization bearer value and the
    dedicated X-OpenEye-GEV-Token header. Both are returned (not first-wins) so a
    proxy that injects its own Authorization header cannot mask a correct
    dedicated-header token.

    Deliberately NOT read from the query string. The master token authorizes
    catalog.json and every published camera, so it must never ride in a URL
    where access logs would retain a reusable credential. Per-camera snapshot
    access uses the scoped ?sig= signature instead (_snapshot_signature_matches).
    """
    tokens = []
    auth = request.headers.get("authorization", "")
    if auth[:7].lower() == "bearer ":
        tokens.append(auth[7:].strip())
    header_token = request.headers.get(GODS_EYE_VIEW_TOKEN_HEADER)
    if header_token:
        tokens.append(header_token.strip())
    return tokens


def _token_matches(request: Request) -> bool:
    """True when any presented token equals the configured one.

    Each candidate is compared in constant time, and both sides as bytes:
    hmac.compare_digest raises TypeError on a non-ASCII str, which would surface
    as a 500 instead of a clean rejection.
    """
    configured = _gods_eye_view_token()
    if not configured:
        return False
    configured_bytes = configured.encode("utf-8")
    return any(
        hmac.compare_digest(configured_bytes, presented.encode("utf-8"))
        for presented in _provided_tokens(request)
    )


def _snapshot_signature_matches(request: Request, camera_id: str) -> bool:
    """Constant-time check of the request's ?sig= against HMAC(secret, camera_id).

    This is the credential the catalog embeds for the snapshot fetch, so the
    master secret never rides in a snapshot URL. False when no secret is
    configured (the guard handles the fail-closed 503 before this is reached).
    """
    secret = _gods_eye_view_token()
    if not secret:
        return False
    presented = request.query_params.get("sig") or ""
    expected = snapshot_signature(camera_id, secret)
    # Compare as bytes: a non-ASCII ?sig= would make compare_digest raise
    # TypeError (a 500) instead of returning a clean rejection.
    return hmac.compare_digest(
        expected.encode("utf-8"), presented.encode("utf-8")
    )


def _allowed_hosts() -> set:
    """Hostnames a request's Host header may carry: loopback, the configured
    public base URL's host, and any extra hosts the operator allowlists."""
    hosts = set(_ALWAYS_ALLOWED_HOSTS)
    base_host = urlsplit(_gods_eye_view_base_url()).hostname
    if base_host:
        hosts.add(base_host.lower())
    for extra in os.getenv(GODS_EYE_VIEW_ALLOWED_HOSTS_ENV, "").split(","):
        extra = extra.strip().lower()
        if extra:
            hosts.add(extra)
    return hosts


def _request_host(request: Request):
    """Hostname from the request's Host header, port and IPv6 brackets stripped."""
    host_header = request.headers.get("host", "").strip()
    if not host_header:
        return None
    # Parsing with a leading "//" makes urlsplit treat the value as authority,
    # so "[::1]:8000" and "host:8000" both yield just the hostname.
    return urlsplit("//" + host_header).hostname


def _peer_ip(request: Request):
    """The immediate TCP peer's IP address, or None when it cannot be parsed.

    IPv4-mapped IPv6 (e.g. ::ffff:192.168.1.5) is unwrapped so the checks see the
    real address rather than treating the mapped form as global.
    """
    client = request.client
    if client is None or not client.host:
        return None
    try:
        ip = ipaddress.ip_address(client.host)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip


def _allowed_cidrs() -> list:
    """Networks the peer may fall inside, parsed from the allowlist env var.

    Empty when the var is unset or blank. Unparseable entries are logged and
    skipped rather than failing the whole check (a typo in one range should not
    silently widen access to every private address).
    """
    nets = []
    for part in os.getenv(GODS_EYE_VIEW_ALLOWED_CIDRS_ENV, "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            logger.warning(
                "Ignoring invalid CIDR in %s: %r",
                GODS_EYE_VIEW_ALLOWED_CIDRS_ENV, part)
    return nets


def _client_is_local(request: Request) -> bool:
    """True when the request's peer is allowed by the network check.

    By default this means a loopback, private, or link-local address — the
    bridge is meant for same-host or same-LAN use. When
    OPENEYE_GODS_EYE_VIEW_ALLOWED_CIDRS is set it REPLACES that broad test with a
    strict allowlist: only peers inside one of the configured networks pass. That
    lets an operator whose OpenEye is reachable on a wide private range (a Docker
    bridge network, a flat office LAN) narrow the trusted set to, say, a single
    host or subnet.
    """
    ip = _peer_ip(request)
    if ip is None:
        return False
    cidrs = _allowed_cidrs()
    if cidrs:
        # Compare within the same address family only; `ip in net` across
        # families is meaningless (and an explicit guard is clearer than relying
        # on ipaddress returning False for a version mismatch).
        return any(ip.version == net.version and ip in net for net in cidrs)
    return ip.is_loopback or ip.is_private or ip.is_link_local


def _host_is_allowed(request: Request) -> bool:
    """True when the Host header matches the allowlist (anti-DNS-rebinding)."""
    host = _request_host(request)
    return host is not None and host.lower() in _allowed_hosts()


def _camera_is_published(camera_row) -> bool:
    """True when a camera row is exposed to God's Eye View.

    A camera is published only once the user has given it a location — exactly
    the cameras build_gods_eye_view_catalog emits. The snapshot endpoint must
    apply the same test so it cannot be used to read frames from a camera the
    user never placed on the globe (an unlocated camera is not part of the
    integration and must stay unreachable through it).
    """
    return (
        camera_row is not None
        and bool(camera_row.is_active)
        and camera_row.latitude is not None
        and camera_row.longitude is not None
    )


def _guard_gods_eye_view(request: Request, camera_id: Optional[str] = None) -> None:
    """Enforce, in order: the opt-in flag, the local/LAN peer and Host allowlist,
    a configured shared-secret token, then a valid credential on the request.

    The cheap network checks run BEFORE the token-configuration and credential
    checks on purpose. That way an off-LAN or wrong-Host caller is rejected
    without learning whether the bridge is enabled-but-misconfigured and without
    getting to probe the token or a signature — only a trusted-network caller
    ever reaches those. The credential is the master token for every endpoint;
    when ``camera_id`` is given (the snapshot endpoint) a valid per-camera
    ``?sig=`` signature is also accepted, so the catalog can authenticate the
    fetch without carrying the secret in the URL.
    """
    if not _gods_eye_view_enabled():
        # 404, not 403: when the integration is off the endpoint should look
        # like it does not exist rather than advertise a disabled feature.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    if not _client_is_local(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "The God's Eye View bridge serves only local or LAN clients. "
                "Run God's Eye View on the same host or network as OpenEye."
            ),
        )
    if not _host_is_allowed(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Unrecognized Host header. The God's Eye View bridge only "
                "answers requests addressed to its configured host "
                f"({GODS_EYE_VIEW_BASE_URL_ENV}); add others via "
                f"{GODS_EYE_VIEW_ALLOWED_HOSTS_ENV}."
            ),
        )
    token = _gods_eye_view_token()
    if not token:
        # Enabled but no secret configured: fail closed rather than fall back to
        # network-location trust as the only gate. Only a trusted-network caller
        # reaches this, so the detail does not leak to arbitrary clients.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "The God's Eye View bridge is enabled but "
                f"{GODS_EYE_VIEW_TOKEN_ENV} is not set. Set a shared secret to "
                "use it."
            ),
        )
    if len(token) < GODS_EYE_VIEW_MIN_TOKEN_LEN:
        # Also fail closed on a too-short secret: a weak token is guessable and
        # would undermine both the token check and the derived signatures.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"{GODS_EYE_VIEW_TOKEN_ENV} is too short; use at least "
                f"{GODS_EYE_VIEW_MIN_TOKEN_LEN} characters."
            ),
        )
    authorized = _token_matches(request)
    if not authorized and camera_id is not None:
        authorized = _snapshot_signature_matches(request, camera_id)
    if not authorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or invalid God's Eye View credential.",
        )


@router.get("/integrations/gods-eye-view/catalog.json")
def gods_eye_view_catalog(request: Request, db: Session = Depends(get_db)):
    """
    God's Eye View CCTV catalog of OpenEye cameras that have a location.

    Requires the shared-secret token, sent as a header only (Authorization:
    Bearer or X-OpenEye-GEV-Token) — never as a query parameter, so the reusable
    master token stays out of access logs. God's Eye View's CCTV_SOURCES_FILE is
    a path to a local JSON file, not a URL, so save this response to that file
    (for example, curl it there with the token header) rather than pointing the
    variable at this endpoint. Each entry's snapshot URL embeds a per-camera HMAC
    signature (?sig=), not the token itself — but those signatures are live
    credentials for each camera's frames, so the saved file should be chmod 600
    and kept out of version control. Cameras without a latitude/longitude are
    omitted.
    """
    _guard_gods_eye_view(request)
    cameras = crud.get_active_cameras(db)
    catalog = build_gods_eye_view_catalog(
        cameras, _gods_eye_view_base_url(), _gods_eye_view_token()
    )
    return JSONResponse(content=catalog)


@router.get("/integrations/gods-eye-view/cameras/{camera_id:path}/snapshot.jpg")
def gods_eye_view_snapshot(
    camera_id: str, request: Request, db: Session = Depends(get_db)
):
    """
    Current JPEG frame for one camera, for God's Eye View's CCTV layer.

    Requires the per-camera ?sig= signature the catalog embeds (or the master
    token directly; see the section comment), with the local/LAN peer and Host
    checks on top. Serves only cameras that are published to the catalog —
    active and located — so it exposes exactly the cameras the user put on the
    globe and no others. Never reads the capture device directly: get_live_frame
    returns an already-published frame, or 503 when none is fresh.
    """
    _guard_gods_eye_view(request, camera_id=camera_id)
    camera_row = crud.get_camera_by_id(db, camera_id)
    if not _camera_is_published(camera_row):
        # 404 whether the camera is unknown or simply not published, so the
        # endpoint never reveals which cameras exist but are unlocated.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Camera '{camera_id}' is not published to God's Eye View.",
        )
    camera = camera_manager.get_camera(camera_id)
    if camera is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Camera '{camera_id}' is not registered or not running.",
        )
    frame = get_live_frame(camera, camera_id)
    ok, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to encode a frame for camera '{camera_id}'.",
        )
    # A live camera frame is sensitive and must not linger in a shared cache: a
    # reverse proxy or browser could otherwise serve one client's snapshot to the
    # next request for the same signed URL. no-store keeps every frame fresh.
    return Response(
        content=buffer.tobytes(),
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )
