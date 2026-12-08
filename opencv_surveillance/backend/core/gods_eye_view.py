# Copyright (c) 2025 Mikel Smart
# This file is part of OpenEye-OpenCV_Home_Security
"""
Export OpenEye cameras as a God's Eye View CCTV catalog.

God's Eye View (https://github.com/bilawalsidhu/gods-eye-view, MIT) is a 3D
globe that renders public cameras. Its CCTV layer reads a JSON catalog from the
local file at ``CCTV_SOURCES_FILE`` (a filesystem path, read with readFileSync
— not an HTTP URL), and a camera whose ``feedType`` is ``image`` is shown by
fetching its ``snapshotUrl`` directly — no code in God's Eye View has to change.
This module turns the OpenEye cameras that have been given a location into
exactly that catalog; the user saves it to the file God's Eye View reads and
sees their own cameras on the globe. Each snapshot URL carries a per-camera
HMAC signature (see backend/api/routes/integrations.py), not the shared secret
itself, so the secret never appears in a snapshot URL or the server access logs
that record query strings. A leaked signature authorizes only that one camera's
snapshot; it cannot be used to forge another camera's URL or to reach the
catalog endpoint.

The schema of each entry matches God's Eye View's own source files (see
``config/cctv_sources.*.json`` there). Only ``id``, ``lat`` and ``lon`` are
required for a camera to render; ``headingDeg`` and ``fovDeg`` draw its viewshed
cone. A camera without a finite latitude/longitude is left out of the catalog
entirely rather than placed at (0, 0).

This produces data only. Whether it is ever served, and to whom, is decided by
the opt-in, LAN-restricted endpoints in backend/api/routes/integrations.py.
"""
from __future__ import annotations

import hashlib
import hmac
import math
from typing import Any, Iterable, Optional
from urllib.parse import quote

# God's Eye View clamps a datasheet FOV to 20..125 but takes a source's own
# fovDeg as given. 70° is a plausible default for a fixed home camera when the
# user has not measured it — wide enough to be useful, not so wide it implies
# coverage the camera does not have.
DEFAULT_FOV_DEG = 70.0

# Path of the per-camera snapshot endpoint, relative to the public base URL.
# Kept in one place because the catalog writes it and the route serves it, and
# the two must agree.
SNAPSHOT_PATH_TEMPLATE = "/api/integrations/gods-eye-view/cameras/{camera_id}/snapshot.jpg"

# Domain-separation label mixed into the snapshot-signature HMAC message so the
# shared secret is safe to reuse for other HMAC purposes later: a signature
# minted here can never collide with one computed over a bare value elsewhere.
_SNAPSHOT_SIG_LABEL = b"gev-snapshot:"


def _finite_number(value: Any) -> bool:
    """True only for a real, finite number — not a bool, None, or NaN/inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


def snapshot_signature(camera_id: Any, secret: str) -> str:
    """HMAC-SHA256 of the camera id under the shared secret, hex-encoded.

    This signature — not the secret itself — is what a snapshot URL carries, so
    the master token never appears in a URL or in the access logs that record
    query strings. The snapshot endpoint recomputes it from the path's camera id
    and compares in constant time. A leaked signature authorizes only this one
    camera's snapshot and cannot be used to forge another camera's URL.

    The HMAC message is domain-separated with a fixed label so the secret can be
    reused for other HMAC purposes without a cross-protocol collision. Rotate by
    changing the secret (OPENEYE_GODS_EYE_VIEW_TOKEN) and regenerating the
    catalog — this invalidates every previously issued signature.
    """
    return hmac.new(
        secret.encode("utf-8"),
        _SNAPSHOT_SIG_LABEL + str(camera_id).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def snapshot_url_for(
    camera_id: str, public_base_url: str, secret: Optional[str] = None
) -> str:
    """Build the God's Eye View snapshot URL for one camera id.

    When ``secret`` is given, a per-camera HMAC signature (not the secret) is
    embedded as a ``sig`` query parameter so the snapshot endpoint can
    authenticate the request. The secret stays out of the URL, so it never
    reaches the catalog file, a browser, or the server's access logs.
    """
    base = public_base_url.rstrip("/")
    path = SNAPSHOT_PATH_TEMPLATE.format(camera_id=quote(str(camera_id), safe=""))
    url = f"{base}{path}"
    if secret:
        url += "?sig=" + snapshot_signature(camera_id, secret)
    return url


def camera_to_catalog_entry(
    camera: Any, public_base_url: str, secret: Optional[str] = None
) -> Optional[dict]:
    """
    Convert one camera to a God's Eye View catalog entry, or None.

    Returns None when the camera has no finite latitude/longitude — such a
    camera cannot be placed on the globe and is omitted rather than guessed.

    ``camera`` is duck-typed: any object exposing ``camera_id``, ``latitude``,
    ``longitude`` and optionally ``heading_deg`` / ``fov_deg`` works, so this is
    testable without the ORM. ``secret`` signs the snapshot URL (per-camera
    HMAC); it is never embedded verbatim.
    """
    lat = getattr(camera, "latitude", None)
    lon = getattr(camera, "longitude", None)
    if not _finite_number(lat) or not _finite_number(lon):
        return None

    camera_id = camera.camera_id
    snapshot_url = snapshot_url_for(camera_id, public_base_url, secret)

    fov = getattr(camera, "fov_deg", None)
    entry: dict = {
        "id": f"openeye-{camera_id}",
        "name": str(camera_id),
        "provider": "OpenEye",
        "sourceKind": "openeye",
        "feedType": "image",
        "url": snapshot_url,
        "snapshotUrl": snapshot_url,
        "lat": float(lat),
        "lon": float(lon),
        "fovDeg": float(fov) if _finite_number(fov) else DEFAULT_FOV_DEG,
        "poseSource": "curated",
        "license": "Private OpenEye camera — not for redistribution.",
    }

    heading = getattr(camera, "heading_deg", None)
    if _finite_number(heading):
        # Normalize to [0, 360). God's Eye View draws the viewshed cone straight
        # from this bearing, so a value like 450 or -90 would point the cone the
        # wrong way rather than being wrapped. Modulo handles negatives in Python
        # (-90 % 360 == 270).
        entry["headingDeg"] = float(heading) % 360.0
        entry["headingConfidence"] = "high"

    return entry


def build_gods_eye_view_catalog(
    cameras: Iterable[Any], public_base_url: str, secret: Optional[str] = None
) -> list[dict]:
    """
    Build the God's Eye View catalog (a list of entries) from cameras.

    Cameras without a finite location are skipped. Order is preserved.
    ``secret`` signs each entry's snapshot URL with a per-camera HMAC so the
    endpoint can authenticate the fetch without the secret appearing in the URL.
    """
    catalog: list[dict] = []
    for camera in cameras:
        entry = camera_to_catalog_entry(camera, public_base_url, secret)
        if entry is not None:
            catalog.append(entry)
    return catalog
