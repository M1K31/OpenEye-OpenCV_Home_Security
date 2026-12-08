# Copyright (c) 2025 Mikel Smart
# This file is part of OpenEye-OpenCV_Home_Security

"""
Unit tests for the camera latitude/longitude pairing rule.

A camera needs BOTH coordinates to appear on the God's Eye View map; one
without the other is silently dropped from the catalog, so CameraCreate rejects
a half-located camera. (The resulting-state check for partial updates lives in
the update route, since it needs the existing row's values.)
"""
import pytest
from pydantic import ValidationError

from backend.api.schemas.camera import CameraCreate

_REQUIRED = {"camera_id": "front_door", "camera_type": "rtsp",
             "source": "rtsp://example/stream"}


def _create(**extra):
    return CameraCreate(**_REQUIRED, **extra)


def test_both_coordinates_is_valid():
    cam = _create(latitude=40.0, longitude=-73.0)
    assert cam.latitude == 40.0 and cam.longitude == -73.0


def test_neither_coordinate_is_valid():
    cam = _create()
    assert cam.latitude is None and cam.longitude is None


def test_latitude_without_longitude_is_rejected():
    with pytest.raises(ValidationError):
        _create(latitude=40.0)


def test_longitude_without_latitude_is_rejected():
    with pytest.raises(ValidationError):
        _create(longitude=-73.0)


def test_pairing_error_mentions_both_fields():
    with pytest.raises(ValidationError) as ei:
        _create(latitude=40.0)
    assert "latitude and longitude" in str(ei.value)
