# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""The clustering schedule can be changed, and is still changed after a restart."""

import asyncio
import contextlib
from datetime import datetime, timedelta

import numpy as np
import pytest
from sqlalchemy import text

from backend.core import clustering_scheduler
from backend.core.clustering_scheduler import ClusteringScheduler
from backend.core.face_clustering import FaceClusteringService, clustering_run
from backend.core.timeutil import utcnow
from backend.database import crud, models


@pytest.fixture
def scheduler(db_session, monkeypatch):
    monkeypatch.setattr(clustering_scheduler, "get_db_context",
                        lambda: contextlib.nullcontext(db_session))
    monkeypatch.setattr(clustering_scheduler, "_scheduler", ClusteringScheduler())
    return clustering_scheduler._scheduler


@pytest.fixture
def post(client, admin_auth_headers, scheduler):
    def call(path, expect=200, **kwargs):
        response = client.post(f"/api/clusters/{path}", headers=admin_auth_headers, **kwargs)
        assert response.status_code == expect, response.text
        return response.json()
    return call


def after_a_restart():
    async def start():
        fresh = ClusteringScheduler()
        await fresh.start()
        await fresh.stop()
        return fresh.get_statistics()
    return asyncio.run(start())


def test_the_schedule_survives_a_restart(post):
    post("scheduler/settings", params={
        "auto_enabled": False, "interval_minutes": 180, "min_faces_threshold": 25})
    status = after_a_restart()
    assert (status["auto_cluster_enabled"], status["interval_minutes"],
            status["min_faces_threshold"]) == (False, 180, 25)


def test_changing_one_setting_leaves_the_others(post):
    post("scheduler/settings", params={"interval_minutes": 180})
    post("scheduler/settings", params={"auto_enabled": False})
    assert after_a_restart()["interval_minutes"] == 180


def test_an_unreadable_stored_setting_falls_back_to_the_default(scheduler, db_session):
    crud.set_system_setting(db_session, "clustering_interval_minutes", "soon", "int")
    assert after_a_restart()["interval_minutes"] == 60


@pytest.mark.parametrize("params", [
    {"interval_minutes": 1}, {"interval_minutes": 100000}, {"min_faces_threshold": 1}])
def test_an_impossible_schedule_is_refused(post, params):
    post("scheduler/settings", expect=422, params=params)


@pytest.mark.parametrize("path", ["cluster", "scheduler/trigger"])
def test_a_second_run_is_told_one_is_going(post, path):
    with clustering_run():
        reply = post(path, expect=409, json={})
    assert "already" in reply["detail"]


def test_the_totals_are_right_straight_after_a_change(client, admin_auth_headers, db_session):
    def total():
        return client.get("/api/clusters/statistics/summary",
                          headers=admin_auth_headers).json()["total_clusters"]
    before = total()
    db_session.add(models.FaceCluster(label="unknown1", face_count=0))
    db_session.commit()
    assert total() == before + 1


def test_grouped_faces_count_as_grouped(db_session):
    """Grouping names them unknownN, which used to drop them from both totals."""
    cluster = models.FaceCluster(label="unknown1", face_count=3)
    db_session.add(cluster)
    db_session.commit()
    for name, cluster_id in [("unknown1", cluster.id)] * 3 + [("Unknown", None), ("Ana", None)]:
        db_session.add(models.FaceDetectionEvent(person_name=name, cluster_id=cluster_id))
    db_session.commit()
    stats = FaceClusteringService().get_statistics(db_session)
    assert (stats["total_unknown_faces"], stats["clustered_faces"],
            stats["unclustered_faces"], stats["clustering_rate"]) == (4, 3, 1, 75.0)


@pytest.mark.parametrize("eps, expected_runs", [(0.5, 1), (0.3, 2)])
def test_faces_a_person_already_tried_to_group_do_not_start_a_run(
        post, scheduler, db_session, monkeypatch, eps, expected_runs):
    """Unless they were compared more strictly than the schedule would."""
    for i in range(12):
        encoding = np.zeros(128)
        encoding[i] = 5.0
        db_session.add(models.FaceDetectionEvent(
            person_name="Unknown", confidence=0.9, detected_at=utcnow(),
            face_encoding=FaceClusteringService().encode_face_encoding(encoding)))
    db_session.commit()
    runs = []
    real = FaceClusteringService.cluster_unknown_faces
    monkeypatch.setattr(FaceClusteringService, "cluster_unknown_faces",
                        lambda self, *a, **k: runs.append(1) or real(self, *a, **k))
    post("cluster", json={"eps": eps})
    asyncio.run(scheduler.check(datetime.now() + timedelta(hours=2)))
    assert len(runs) == expected_runs


def test_unknown_faces_are_counted_where_text_search_minds_capitals(db_session):
    """PostgreSQL does. SQLite can be told to."""
    db_session.add(models.FaceDetectionEvent(person_name="Unknown"))
    db_session.commit()
    db_session.execute(text("PRAGMA case_sensitive_like = ON"))
    try:
        statistics = FaceClusteringService().get_statistics(db_session)
    finally:
        db_session.execute(text("PRAGMA case_sensitive_like = OFF"))
    assert statistics["total_unknown_faces"] == 1
