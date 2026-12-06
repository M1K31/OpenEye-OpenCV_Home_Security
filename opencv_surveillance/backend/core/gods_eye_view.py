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
sees their own cameras on the globe. Each snapshot URL carries a shared-secret
token (see backend/api/routes/integrations.py) that the snapshot endpoint
requires — God's Eye View fetches the URL server-side, so the token stays off
the browser.

The schema of each entry matches God's Eye View's own source files (see
``config/cctv_sources.*.json`` there). Only ``id``, ``lat`` and ``lon`` are
required for a camera to render; ``headingDeg`` and ``fovDeg`` draw its viewshed
cone. A camera without a finite latitude/longitude is left out of the catalog
entirely rather than placed at (0, 0).

This produces data only. Whether it is ever served, and to whom, is decided by
the opt-in, LAN-restricted endpoints in backend/api/routes/integrations.py.
"""
from __future__ import annotations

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


def _finite_number(value: Any) -> bool:
    """True only for a real, finite number — not a bool, None, or NaN/inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


def snapshot_url_for(
    camera_id: str, public_base_url: str, token: Optional[str] = None
) -> str:
    """Build the God's Eye View snapshot URL for one camera id.

    When ``token`` is given it is embedded as a ``token`` query parameter so the
    snapshot endpoint can authenticate the request. God's Eye View fetches this
    URL server-side (its Node frame proxy, not the browser), so the token does
    not reach a browser's history, Referer or logs — it lives only in the
    catalog file on the God's Eye View host.
    """
    base = public_base_url.rstrip("/")
    path = SNAPSHOT_PATH_TEMPLATE.format(camera_id=quote(str(camera_id), safe=""))
    url = f"{base}{path}"
    if token:
        url += "?token=" + quote(str(token), safe="")
    return url


def camera_to_catalog_entry(
    camera: Any, public_base_url: str, token: Optional[str] = None
) -> Optional[dict]:
    """
    Convert one camera to a God's Eye View catalog entry, or None.

    Returns None when the camera has no finite latitude/longitude — such a
    camera cannot be placed on the globe and is omitted rather than guessed.

    ``camera`` is duck-typed: any object exposing ``camera_id``, ``latitude``,
    ``longitude`` and optionally ``heading_deg`` / ``fov_deg`` works, so this is
    testable without the ORM. ``token`` is embedded in the snapshot URL.
    """
    lat = getattr(camera, "latitude", None)
    lon = getattr(camera, "longitude", None)
    if not _finite_number(lat) or not _finite_number(lon):
        return None

    camera_id = camera.camera_id
    snapshot_url = snapshot_url_for(camera_id, public_base_url, token)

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
        entry["headingDeg"] = float(heading)
        entry["headingConfidence"] = "high"

    return entry


def build_gods_eye_view_catalog(
    cameras: Iterable[Any], public_base_url: str, token: Optional[str] = None
) -> list[dict]:
    """
    Build the God's Eye View catalog (a list of entries) from cameras.

    Cameras without a finite location are skipped. Order is preserved. ``token``
    is embedded in each entry's snapshot URL for the endpoint to authenticate.
    """
    catalog: list[dict] = []
    for camera in cameras:
        entry = camera_to_catalog_entry(camera, public_base_url, token)
        if entry is not None:
            catalog.append(entry)
    return catalog
