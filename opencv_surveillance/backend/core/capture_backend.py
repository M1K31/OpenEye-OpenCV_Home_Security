# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
Which OpenCV capture API to open a local camera with.

Left to itself, OpenCV picks a backend per platform. That choice is right on
macOS and Linux and wrong on Windows, where it selects Media Foundation (MSMF):

  * MSMF is slow to open — often seconds per device. Discovery probes indices in
    a loop, so the cost multiplies: an eight-index scan that should take under a
    second can take most of a minute, which reads as a hang.
  * It fails outright on a number of common UVC webcams that DirectShow drives
    without complaint, so a camera that works in every other application appears
    broken here.

DirectShow is the older API and the one that works. It is what OBS, Zoom and
most capture software use on Windows for exactly these reasons.

macOS and Linux are deliberately left on the default. On macOS the default
resolves to AVFoundation and handles capture-by-index correctly, whereas naming
CAP_AVFOUNDATION explicitly logs "can't be used to capture by index" and falls
back here anyway. On Linux the default V4L2 is already correct. Only Windows is
steered.

This applies to opening a device BY INDEX. A network stream opened by URL uses
CAP_FFMPEG, through open_stream().
"""

import os
import sys

import cv2

__all__ = ["local_device_backend", "open_local_device", "backend_name",
           "open_stream", "is_network_stream", "stream_open_timeout",
           "stream_read_timeout"]


def local_device_backend() -> int:
    """The cv2 capture API to use when opening a camera by index."""
    if sys.platform == "win32":
        return cv2.CAP_DSHOW
    return cv2.CAP_ANY


def backend_name() -> str:
    """Human-readable name for logs and diagnostics."""
    return "DirectShow" if sys.platform == "win32" else "platform default"


def open_local_device(index: int) -> "cv2.VideoCapture":
    """
    Open a local camera by index using the right backend for this platform.

    A single function rather than a constant passed around, so that a future
    platform quirk has one place to live and every call site inherits it. There
    were five of these before it existed, and a fix applied to some of them is
    the kind that looks done and is not.
    """
    return cv2.VideoCapture(index, local_device_backend())


# OpenCV's own limit, kept for HLS: a playlist is silent for a whole segment at a
# time, often 10 seconds.
HLS_TIMEOUT = 30.0


def is_network_stream(source) -> bool:
    return str(source).startswith(("rtsp://", "rtsps://", "http://", "https://"))


def _is_hls(source) -> bool:
    return ".m3u8" in str(source)


def stream_open_timeout(source) -> float:
    """Seconds a network stream may take to open."""
    return float(os.getenv("OPENEYE_STREAM_OPEN_TIMEOUT", HLS_TIMEOUT if _is_hls(source) else 15))


def stream_read_timeout(source) -> float:
    """Seconds without data after which a network stream counts as gone."""
    if _is_hls(source):
        return HLS_TIMEOUT
    return float(os.getenv("OPENEYE_STREAM_READ_TIMEOUT", "10"))


def open_stream(source: str) -> "cv2.VideoCapture":
    """
    Open a network stream or device path through FFmpeg.

    The time limits are OpenCV's own. FFmpeg's "stimeout" option, used here
    before, was renamed in FFmpeg 5 and ignored from then on, which left
    OpenCV's default of 30 seconds for every read from a silent camera.
    """
    limits = []
    if is_network_stream(source):
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
            "rtsp_transport;tcp|fflags;nobuffer|flags;low_delay|max_delay;250000"
        )
        limits = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(stream_open_timeout(source) * 1000),
                  cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(stream_read_timeout(source) * 1000)]
    capture = cv2.VideoCapture(source, cv2.CAP_FFMPEG, limits)
    try:
        capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:
        pass
    return capture
