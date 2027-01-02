# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
Searching past faces for people who are now known.

Stored encodings are base64 text. Both searches read them as raw bytes, so every
face failed and nothing was ever found.
"""

import asyncio
import contextlib
import threading
from datetime import timedelta

import numpy as np
import pytest

from backend.core import face_recognition, retroactive_search, scheduled_tasks
from backend.core.face_clustering import FaceClusteringService, clustering_run
from backend.core.timeutil import utcnow
from backend.database import models
from tests.api.test_people_from_a_cluster import recogniser  # noqa: F401 (fixture)

Face = models.FaceDetectionEvent
ENCODE = FaceClusteringService().encode_face_encoding


def face_like(value):
    encoding = np.zeros(128)
    encoding[0] = value
    return encoding


@pytest.fixture
def known(recogniser, monkeypatch):  # noqa: F811
    monkeypatch.setattr(recogniser, "recognition_threshold", 0.6)
    monkeypatch.setattr(recogniser, "detection_method", "hog")
    train(recogniser, Ana=0.0, Ben=5.0)
    return recogniser


def train(recogniser, **people):  # noqa: F811
    recogniser.known_face_names = list(people)
    recogniser.known_face_encodings = [face_like(value) for value in people.values()]
    recogniser.save_encodings()


def add(db, value, name="Unknown", hours_ago=1, **extra):
    row = Face(person_name=name, camera_id="porch", confidence=0.5,
               face_encoding=ENCODE(face_like(value)),
               detected_at=utcnow() - timedelta(hours=hours_ago), **extra)
    db.add(row)
    db.commit()
    return row.id


def name_of(db, face_id):
    db.expire_all()
    return db.get(Face, face_id).person_name


@pytest.fixture
def search(client, admin_auth_headers):
    def call(name, expect=200, **body):
        response = client.post(f"/api/scheduled-tasks/search-person/{name}",
                               headers=admin_auth_headers, json=body)
        assert response.status_code == expect, response.text
        return response.json().get("result")
    return call


def test_searching_for_a_person_finds_their_past_faces(known, search, db_session):
    db_session.add(models.Person(name="Ana", origin="user"))
    ana, stranger = add(db_session, 0.2), add(db_session, 2.5)
    result = search("Ana")
    assert (result["matches_found"], result["errors"]) == (1, 0)
    assert name_of(db_session, ana) == "Ana"
    assert db_session.get(Face, ana).person_id is not None
    assert db_session.get(Face, ana).confidence == pytest.approx(0.8)
    assert name_of(db_session, stranger) == "Unknown"


def test_the_strictness_is_respected(known, search, db_session):
    face = add(db_session, 0.45)
    assert search("Ana", tolerance=0.4)["matches_found"] == 0
    assert search("Ana", tolerance=0.5)["matches_found"] == 1
    assert name_of(db_session, face) == "Ana"


def test_a_face_nearer_somebody_else_is_not_taken(known, search, db_session):
    train(known, Ana=0.0, Ben=0.3)
    face = add(db_session, 0.3)
    assert search("Ana")["matches_found"] == 0
    assert name_of(db_session, face) == "Unknown"


def test_only_the_hours_asked_for_are_searched(known, search, db_session):
    add(db_session, 0.0, hours_ago=5)
    assert search("Ana", hours_back=4)["events_searched"] == 0
    assert search("Ana", hours_back=6)["events_searched"] == 1


def test_an_untrained_person_cannot_be_searched_for(known, search):
    search("Nobody", expect=404)


def run_task(db_session, monkeypatch, **config):
    monkeypatch.setattr(scheduled_tasks, "get_db_context",
                        lambda: contextlib.nullcontext(db_session))
    manager = scheduled_tasks.ScheduledTasksManager()
    return asyncio.run(manager.search_past_faces(config))


def test_the_scheduled_search_leaves_names_people_chose(known, db_session, monkeypatch):
    cluster = models.FaceCluster(label="unknown1", face_count=1)
    db_session.add(cluster)
    db_session.commit()
    chosen = add(db_session, 0.0, name="Ben")
    grouped = add(db_session, 0.0, name="unknown1", cluster_id=cluster.id)
    unknown = add(db_session, 5.1)
    result = run_task(db_session, monkeypatch, search_unknown_only=False)
    assert name_of(db_session, chosen) == "Ben"
    assert name_of(db_session, grouped) == "unknown1"
    assert name_of(db_session, unknown) == "Ben"
    assert result["new_identifications"] == {"Ben": 1}
    assert result["errors"] == 0


def test_the_scheduled_search_does_not_hold_up_the_app(known, db_session, monkeypatch):
    threads = []
    real = retroactive_search.name_past_faces
    monkeypatch.setattr(retroactive_search, "name_past_faces", lambda *a, **k: (
        threads.append(threading.current_thread()), real(*a, **k))[1])
    run_task(db_session, monkeypatch)
    assert threads and threads[0] is not threading.main_thread()


def test_a_search_does_not_rename_faces_while_they_are_grouped(known, search, db_session):
    face = add(db_session, 0.0)
    with clustering_run():
        search("Ana", expect=409)
    assert name_of(db_session, face) == "Unknown"
    assert search("Ana")["matches_found"] == 1


def test_the_scheduled_search_waits_for_faces_to_be_grouped(known, db_session, monkeypatch):
    add(db_session, 0.0)
    grouping, searched, overlapped = threading.Event(), threading.Event(), []

    def group_faces():
        with clustering_run():
            grouping.set()
            overlapped.append(searched.wait(0.5))

    thread = threading.Thread(target=group_faces)
    thread.start()
    assert grouping.wait(5)
    result = run_task(db_session, monkeypatch)
    searched.set()
    thread.join()
    assert (overlapped, result["events_updated"]) == ([False], 1)


def test_a_search_during_training_uses_the_last_finished_training(known, search, db_session):
    """Training empties both lists and refills them, so they can disagree."""
    face = add(db_session, 5.0)
    known.known_face_names = ["Ana"]
    known.known_face_encodings = [face_like(5.0)]
    assert search("Ana")["matches_found"] == 0
    assert search("Ben")["matches_found"] == 1
    assert name_of(db_session, face) == "Ben"
    assert known.known_face_names == ["Ana"], "the training under way is left alone"


def test_saving_a_setting_during_training_does_not_save_the_training(known):
    known.known_face_names = ["Ana"]
    known.known_face_encodings = []
    known.set_recognition_threshold(0.45)
    known.set_detection_method("cnn")
    assert known.saved_faces()[1] == ["Ana", "Ben"]
    known.load_encodings()
    assert (known.recognition_threshold, known.detection_method) == (0.45, "cnn")
    assert known.known_face_names == ["Ana", "Ben"]


def test_a_setting_can_be_saved_before_anybody_is_trained(recogniser, monkeypatch):  # noqa: F811
    monkeypatch.setattr(recogniser, "recognition_threshold", 0.6)
    recogniser.set_recognition_threshold(0.45)
    assert recogniser._read_encodings()["threshold"] == 0.45
    assert recogniser.saved_faces() == ([], [])


def test_deleting_somebody_waits_for_training_to_finish(known):
    folder = known.faces_folder / "Ben"
    folder.mkdir(parents=True)
    with face_recognition._face_recognition_lock:
        deleting = threading.Thread(target=known.delete_person, args=("Ben",))
        deleting.start()
        deleting.join(0.5)
        assert known.known_face_names == ["Ana", "Ben"]
    deleting.join(5)
    assert known.saved_faces()[1] == known.known_face_names == ["Ana"]


def test_scheduled_training_waits_for_another_without_holding_up_the_app(
        known, db_session, monkeypatch):
    monkeypatch.setattr(scheduled_tasks, "get_db_context",
                        lambda: contextlib.nullcontext(db_session))
    monkeypatch.setattr(face_recognition, "FACE_RECOGNITION_AVAILABLE", True)
    folder = known.faces_folder / "Ana"
    folder.mkdir(parents=True)
    (folder / "1.jpg").write_bytes(b"not a picture")

    async def retrain():
        with face_recognition._face_recognition_lock:
            task = asyncio.create_task(
                scheduled_tasks.ScheduledTasksManager()._run_model_retrain({}))
            await asyncio.sleep(0.3)
            assert known.known_face_names == ["Ana", "Ben"]
            assert not task.done()
        return await task

    assert asyncio.run(retrain())["photos_failed"] == 1
