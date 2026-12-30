# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
Clustering runs when there are faces to group, and never holds up the app.

It used to count confirmed people's faces, which clustering ignores, so it ran
every hour whether or not there was anything to do, on the thread that serves
every request.
"""

import asyncio
import contextlib
import threading
from datetime import datetime, timedelta

import numpy as np
import pytest

from backend.core import clustering_scheduler, person_reassignment
from backend.core.clustering_scheduler import ClusteringScheduler
from backend.core.face_clustering import ClusteringBusy, FaceClusteringService
from backend.core.timeutil import utcnow
from backend.database import models

ENCODE = FaceClusteringService().encode_face_encoding


@pytest.fixture
def runs(monkeypatch):
    """Which thread each clustering run happened on. The grouping itself is real."""
    seen = []
    real = FaceClusteringService.cluster_unknown_faces

    def cluster(self, db, recalculate=False):
        seen.append(threading.current_thread())
        return real(self, db, recalculate)

    monkeypatch.setattr(FaceClusteringService, "cluster_unknown_faces", cluster)
    return seen


@pytest.fixture
def refreshes(monkeypatch):
    seen = []
    monkeypatch.setattr(person_reassignment, "refresh_confirmed_people",
                        lambda db, retrain=True: seen.append(1) or {})
    return seen


@pytest.fixture
def scheduler(db_session, monkeypatch, refreshes):
    monkeypatch.setattr(clustering_scheduler, "get_db_context",
                        lambda: contextlib.nullcontext(db_session))
    monkeypatch.delenv("OPENEYE_CLUSTER_SCHEDULE_MODE", raising=False)
    return ClusteringScheduler(auto_export_enabled=False, auto_train_enabled=False)


def add(db, count, name="Unknown", alike=True, hours_ago=0.0, start=0):
    for i in range(count):
        encoding = np.zeros(128)
        encoding[start if alike else start + i] = 5.0
        db.add(models.FaceDetectionEvent(
            person_name=name, camera_id="porch", confidence=0.9,
            snapshot_path="/data/snapshots/x.jpg", face_encoding=ENCODE(encoding),
            detected_at=utcnow() - timedelta(hours=hours_ago)))
    db.commit()


def check(scheduler, minutes=0):
    asyncio.run(scheduler.check(datetime.now() + timedelta(minutes=minutes)))


def test_new_unknown_faces_are_grouped(scheduler, db_session, runs):
    add(db_session, 10)
    check(scheduler)
    assert db_session.query(models.FaceCluster).count() == 1


def test_confirmed_people_do_not_start_a_run(scheduler, db_session, runs):
    db_session.add(models.Person(name="Ana", origin="user"))
    add(db_session, 50, name="Ana")
    check(scheduler)
    assert runs == []


def test_a_few_new_faces_wait_for_more(scheduler, db_session, runs):
    add(db_session, 9)
    check(scheduler)
    assert runs == []


def test_a_few_new_faces_do_not_wait_longer_than_a_day(scheduler, db_session, runs):
    add(db_session, 3, hours_ago=25)
    check(scheduler)
    assert db_session.query(models.FaceCluster).count() == 1


def test_faces_that_matched_nobody_do_not_start_another_run(scheduler, db_session, runs):
    add(db_session, 12, alike=False, hours_ago=30)
    for hour in range(3):
        check(scheduler, minutes=61 * hour)
    assert len(runs) == 1
    add(db_session, 10, start=50)
    check(scheduler, minutes=61 * 3)
    assert len(runs) == 2


def test_the_interval_is_kept_between_runs(scheduler, db_session, runs):
    add(db_session, 10)
    check(scheduler)
    add(db_session, 10, start=50)
    check(scheduler, minutes=30)
    assert len(runs) == 1
    check(scheduler, minutes=61)
    assert len(runs) == 2


def test_a_shorter_interval_applies_to_the_current_wait(scheduler, db_session, runs):
    add(db_session, 10)
    check(scheduler)
    add(db_session, 10, start=50)
    scheduler.update_settings(interval_minutes=15)
    check(scheduler, minutes=20)
    assert len(runs) == 2


def test_switched_off_means_nothing_runs(scheduler, db_session, runs):
    add(db_session, 10)
    scheduler.update_settings(auto_cluster_enabled=False)
    check(scheduler)
    assert runs == []


def test_overnight_mode_runs_once_inside_the_window(scheduler, db_session, runs):
    scheduler.schedule_mode = "window"
    night = datetime(2026, 12, 29, 2, 5)
    add(db_session, 10)
    asyncio.run(scheduler.check(night - timedelta(hours=4)))
    assert runs == []
    asyncio.run(scheduler.check(night))
    add(db_session, 10, start=50)
    asyncio.run(scheduler.check(night + timedelta(minutes=30)))
    assert len(runs) == 1


def test_people_are_kept_current_when_there_is_nothing_to_group(
        scheduler, db_session, runs, refreshes):
    db_session.add(models.Person(name="Ana", origin="user"))
    add(db_session, 1, name="Ana")
    check(scheduler)
    assert (runs, len(refreshes)) == ([], 1)
    check(scheduler, minutes=61)
    assert len(refreshes) == 1, "nothing new to learn from"
    add(db_session, 1, name="Ana")
    check(scheduler, minutes=122)
    assert len(refreshes) == 2


def test_people_are_kept_current_when_too_few_faces_to_group(db_session, refreshes):
    FaceClusteringService().cluster_unknown_faces(db_session)
    assert len(refreshes) == 1


@pytest.mark.parametrize("how", ["check", "trigger_manual_clustering"])
def test_the_app_keeps_answering_while_faces_are_grouped(scheduler, db_session, runs, how):
    add(db_session, 10)
    asyncio.run(getattr(scheduler, how)())
    assert runs and runs[0] is not threading.main_thread()


def test_two_runs_never_overlap(db_session, monkeypatch, refreshes):
    add(db_session, 10)
    service = FaceClusteringService(auto_export_enabled=False)

    def second_run(db, limit=None):
        with pytest.raises(ClusteringBusy):
            FaceClusteringService().cluster_unknown_faces(db)
        return [], []

    monkeypatch.setattr(service, "get_all_faces_for_clustering", second_run)
    service.cluster_unknown_faces(db_session)
    monkeypatch.undo()
    assert service.cluster_unknown_faces(db_session)["clusters_created"] == 1


def test_a_failed_run_is_counted_and_tried_again(scheduler, db_session, monkeypatch):
    add(db_session, 10)

    def fail(self, db, recalculate=False):
        raise RuntimeError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(FaceClusteringService, "cluster_unknown_faces", fail)
        check(scheduler)
    assert scheduler.get_statistics()["failed_runs"] == 1
    check(scheduler, minutes=61)
    assert db_session.query(models.FaceCluster).count() == 1


@pytest.mark.parametrize("new_faces", [0, 10])
def test_a_profile_that_could_not_be_refreshed_is_tried_again(
        scheduler, db_session, monkeypatch, new_faces):
    db_session.add(models.Person(name="Ana", origin="user"))
    add(db_session, 1, name="Ana")
    add(db_session, new_faces)
    tries = []

    def refresh(db, retrain=True):
        tries.append(1)
        if len(tries) == 1:
            raise OSError("disk full")
        return {}

    monkeypatch.setattr(person_reassignment, "refresh_confirmed_people", refresh)
    for hour in range(3):
        check(scheduler, minutes=61 * hour)
    assert len(tries) == 2


def test_a_face_that_arrives_during_a_run_is_still_new(scheduler, db_session, runs, monkeypatch):
    add(db_session, 10, alike=False)
    real = FaceClusteringService.refresh_people

    def one_arrives(db):
        add(db, 1, hours_ago=25, start=60)
        return real(db)

    with monkeypatch.context() as patch:
        patch.setattr(FaceClusteringService, "refresh_people", staticmethod(one_arrives))
        check(scheduler)
    check(scheduler, minutes=61)
    assert len(runs) == 2
    check(scheduler, minutes=122)
    assert len(runs) == 2
