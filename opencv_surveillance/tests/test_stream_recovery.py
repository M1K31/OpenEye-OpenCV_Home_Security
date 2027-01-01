# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""A network camera that goes away comes back by itself, however long it was away."""
import socket
import threading
import time

import numpy as np
import pytest

from backend.api.routes.cameras import _is_camera_live
from backend.core import camera_manager, capture_backend, capture_process
from backend.core.camera_manager import RTSPCamera


class Stream:
    """A cv2.VideoCapture whose camera a test can switch off."""

    def __init__(self, online, read_seconds=0.0):
        self.online, self.read_seconds = online, read_seconds

    def isOpened(self):
        return True

    def read(self):
        if self.online.is_set():
            return True, np.zeros((48, 64, 3), np.uint8)
        time.sleep(self.read_seconds)
        return False, None

    def release(self):
        pass


def _wait_for(condition, seconds=10):
    deadline = time.time() + seconds
    while not condition() and time.time() < deadline:
        time.sleep(0.02)
    return condition()


@pytest.fixture
def watch(monkeypatch):
    """Run a camera's real capture loop on the capture a test gives it."""
    monkeypatch.setenv("OPENEYE_RECONNECT_SETTLE_SECONDS", "0")
    monkeypatch.setenv("OPENEYE_REOPEN_PROVE_SECONDS_STREAM", "0.1")
    monkeypatch.setattr(RTSPCamera, "RECONNECT_BACKOFF_MAX", 0.2)
    running = []

    def start(capture, source="rtsp://camera/stream"):
        camera = RTSPCamera(source=source, camera_id="gate", enable_face_detection=False)
        camera.capture, camera.is_running = capture, True
        loop = threading.Thread(target=camera._background_processor, daemon=True)
        running.append((camera, loop))
        loop.start()
        return camera

    yield start
    for camera, loop in running:
        camera._stop_background.set()
        loop.join(timeout=5)
        if camera.capture is not None:
            camera.capture.release()


def test_a_camera_still_away_at_the_first_reconnect_comes_back_later(watch, monkeypatch):
    online, opened = threading.Event(), []
    online.set()

    def reopen(*_args, **_kwargs):
        opened.append(time.time())
        return Stream(online)

    monkeypatch.setattr(capture_backend.cv2, "VideoCapture", reopen)
    camera = watch(Stream(online))
    assert _wait_for(lambda: camera._published_seq > 0)

    online.clear()
    assert _wait_for(lambda: len(opened) >= 3), "gave up after the first failed reconnect"
    assert not _is_camera_live(camera), "reported as live while it is away"

    online.set()
    seen = camera._published_seq
    assert _wait_for(lambda: camera._published_seq > seen)
    assert _is_camera_live(camera)


def test_one_read_that_times_out_is_enough_to_reconnect(watch, monkeypatch):
    """Twenty of them, as for reads that fail at once, would take minutes."""
    monkeypatch.setenv("OPENEYE_STREAM_READ_TIMEOUT", "0.3")
    online, healthy = threading.Event(), threading.Event()
    online.set()
    healthy.set()
    monkeypatch.setattr(capture_backend.cv2, "VideoCapture", lambda *a, **k: Stream(healthy))
    camera = watch(Stream(online, read_seconds=0.3))
    assert _wait_for(lambda: camera._published_seq > 0)

    online.clear()
    frozen = time.time()
    seen = camera._published_seq
    assert _wait_for(lambda: camera._published_seq > seen + 1)
    assert time.time() - frozen < 2


def test_a_camera_that_accepts_the_connection_but_says_nothing_is_given_up_on(monkeypatch):
    monkeypatch.setenv("OPENEYE_STREAM_OPEN_TIMEOUT", "1")
    with socket.create_server(("127.0.0.1", 0)) as silent:
        started = time.time()
        capture = capture_backend.open_stream(f"rtsp://127.0.0.1:{silent.getsockname()[1]}/cam")
    assert not capture.isOpened()
    assert time.time() - started < 5


@pytest.fixture
def worker(monkeypatch):
    """A capture in its own process, which delivers this many frames and then dies or hangs."""
    monkeypatch.setattr(camera_manager, "CAPTURE_ISOLATION", True)
    monkeypatch.setenv("OPENEYE_CAPTURE_FACTORY", "tests.fake_capture:open_fake")

    def start(frames, then="fail", source="0"):
        monkeypatch.setenv("OPENEYE_FAKE_FRAMES", str(frames))
        monkeypatch.setenv("OPENEYE_FAKE_THEN", then)
        client = capture_process.CaptureClient(source, "gate")
        client.start()
        return client

    return start


def test_a_dead_capture_worker_is_replaced_by_the_capture_loop(watch, worker):
    client = worker(frames=3)
    watch(client, source="0")
    assert _wait_for(lambda: client.restart_count >= 1, 20), "the dead worker was left in place"


def test_workers_for_an_absent_camera_are_started_less_and_less_often(watch, worker):
    client = worker(frames=0)
    client.RESTART_BACKOFF_MIN = client._backoff = 0.05
    watch(client, source="0")
    # Wait on the delay itself: the count goes up first, while the worker is still
    # being replaced, so reading the delay right after it is a race.
    assert _wait_for(lambda: client._backoff >= 0.05 * 2 ** 3, 30), "the delay never grew"
    assert client.restart_count >= 3


@pytest.mark.parametrize("source, frames, allowed", [
    ("rtsp://camera/stream", 0, 1.5),        # still opening
    ("http://camera/live.m3u8", 2, 3.0),     # between two HLS segments
])
def test_a_worker_is_not_replaced_within_its_streams_own_limits(
        worker, monkeypatch, source, frames, allowed):
    monkeypatch.setenv("OPENEYE_STREAM_OPEN_TIMEOUT", "1")
    monkeypatch.setenv("OPENEYE_STREAM_READ_TIMEOUT", "0.5")
    monkeypatch.setattr(capture_backend, "HLS_TIMEOUT", 3.0)
    monkeypatch.setattr(capture_process.CaptureClient, "STALL_TIMEOUT", 0.5)
    client = worker(frames=frames, then="hang", source=source)
    try:
        if frames:
            assert _wait_for(lambda: client.seconds_since_frame() is not None)
        quiet_since = time.time()
        time.sleep(0.8)
        assert not client.needs_restart(), "replaced while it was still allowed to be silent"
        assert _wait_for(client.needs_restart), "never replaced"
        assert time.time() - quiet_since < allowed + 1
    finally:
        client.stop()


@pytest.mark.parametrize("source, limits", [
    ("rtsp://camera/stream", (7000, 4000)),
    ("https://camera/index.m3u8", (7000, 30000)),
])
def test_the_configured_limits_reach_the_stream(monkeypatch, source, limits):
    monkeypatch.setenv("OPENEYE_STREAM_OPEN_TIMEOUT", "7")
    monkeypatch.setenv("OPENEYE_STREAM_READ_TIMEOUT", "4")
    given = []
    monkeypatch.setattr(capture_backend.cv2, "VideoCapture",
                        lambda _source, _api, params: given.extend(params) or Stream(threading.Event()))
    capture_backend.open_stream(source)
    cv2 = capture_backend.cv2
    assert given == [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, limits[0],
                     cv2.CAP_PROP_READ_TIMEOUT_MSEC, limits[1]]
