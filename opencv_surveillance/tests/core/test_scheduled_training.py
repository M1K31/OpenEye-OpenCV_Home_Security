# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
The "Model Retraining" task learns from photos.

It used to reload the encodings that were already saved, find nothing new, and
report success. "Train Model & Search Past Events" and a cluster's
export-and-train did the same.
"""

import asyncio
import contextlib
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from backend.core import face_recognition, scheduled_tasks
from backend.core.gallery import ensure_layout, person_dir
from backend.core.paths import paths
from backend.database import models
from tests.api.test_people_from_a_cluster import add_faces, recogniser  # noqa: F401 (fixture)

TaskType = scheduled_tasks.TaskType


@pytest.fixture
def encoded(monkeypatch):
    """Stand in for dlib: a photo's text is the face in it. Lists what was encoded."""
    seen = []

    def load(path):
        seen.append(str(path).replace("\\", "/").split("/faces/")[-1])
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if text == "damaged":
            raise OSError("cannot identify image file")
        return text

    def encode(text):
        if text == "nobody":
            return []
        face = np.zeros(128)
        face[0] = float(text)
        return [face]

    monkeypatch.setattr(face_recognition, "FACE_RECOGNITION_AVAILABLE", True)
    monkeypatch.setattr(face_recognition, "_face_recognition", SimpleNamespace(
        load_image_file=load,
        face_distance=lambda known, face: np.linalg.norm(np.array(known) - face, axis=1)))
    monkeypatch.setattr(face_recognition, "_encode_gallery_image", encode)
    return seen


@pytest.fixture
def faces(recogniser, encoded, db_session, monkeypatch):  # noqa: F811
    monkeypatch.setattr(scheduled_tasks, "get_db_context",
                        lambda: contextlib.nullcontext(db_session))
    return recogniser


def photo(person, name, face, folder="uploaded"):
    ensure_layout(person)
    path = person_dir(person) / folder / name
    path.write_text(str(face), encoding="utf-8")
    return path


def retrain(**config):
    return asyncio.run(
        scheduled_tasks.ScheduledTasksManager()._run_model_retrain(config))


def test_new_photos_are_learned(faces):
    photo("Ana", "1.jpg", 0)
    photo("Ben", "1.jpg", 5)
    result = retrain()
    assert sorted(faces.saved_faces()[1]) == ["Ana", "Ben"]
    assert result["model_trained"] is True
    assert result["photos_learned"] == 2
    assert result["people_trained"] == ["Ana", "Ben"]


def test_nothing_is_encoded_when_no_photo_changed(faces, encoded):
    photo("Ana", "1.jpg", 0)
    retrain()
    encoded.clear()
    result = retrain()
    assert encoded == []
    assert result["model_trained"] is False
    assert faces.saved_faces()[1] == ["Ana"]


def test_only_the_added_photo_is_encoded(faces, encoded):
    photo("Ana", "1.jpg", 0)
    photo("Ben", "1.jpg", 5)
    retrain()
    encoded.clear()
    photo("Ana", "2.jpg", 1)
    retrain()
    assert encoded == ["Ana/uploaded/2.jpg"]
    assert sorted(faces.saved_faces()[1]) == ["Ana", "Ana", "Ben"]


def test_a_removed_or_replaced_photo_is_forgotten(faces):
    gone = photo("Ana", "1.jpg", 0)
    photo("Ana", "2.jpg", 1)
    photo("Ben", "1.jpg", 5)
    retrain()
    gone.unlink()
    photo("Ben", "1.jpg", 7.5)
    retrain()
    encodings, names = faces.saved_faces()
    assert sorted((n, e[0]) for n, e in zip(names, encodings)) == [("Ana", 1), ("Ben", 7.5)]


def test_a_photo_replaced_by_one_of_the_same_size_is_learned(faces):
    path = photo("Ana", "1.jpg", 1)
    os.utime(path, (1, 1))
    retrain()
    photo("Ana", "1.jpg", 2)
    retrain()
    assert [e[0] for e in faces.saved_faces()[0]] == [2]


def test_old_failures_do_not_hide_what_was_learned(faces):
    photo("Ana", "1.jpg", "nobody")
    photo("Ana", "2.jpg", 0)
    gone = photo("Ana", "3.jpg", 1)
    retrain()
    gone.unlink()
    photo("Ana", "4.jpg", 2)
    result = retrain()
    assert (result["photos_learned"], result["photos_failed"]) == (1, 0)


def test_losing_the_last_usable_photo_counts_as_a_change(faces):
    photo("Ana", "1.jpg", "nobody")
    gone = photo("Ana", "2.jpg", 0)
    retrain()
    gone.unlink()
    assert retrain()["people_trained"] == ["Ana"]
    assert faces.saved_faces()[1] == []


@pytest.mark.parametrize("already_there", [0, 1])
def test_training_that_could_not_be_saved_is_done_again(faces, monkeypatch, already_there):
    if already_there:
        photo("Ana", "0.jpg", 0)
        retrain()
    photo("Ana", "1.jpg", 1)
    with monkeypatch.context() as full_disk:
        full_disk.setattr(faces, "_write_encodings", Mock(side_effect=OSError("disk full")))
        with pytest.raises(RuntimeError, match="Ana: .*could not be saved"):
            retrain()
    assert retrain()["people_trained"] == ["Ana"]
    assert len(faces.saved_faces()[1]) == 1 + already_there


def test_a_cluster_export_does_not_hide_photos_deleted_before_updating(faces):
    """Encodings without a record: the scheduled run must start that person over."""
    faces.known_face_names = ["Ana"]
    faces.known_face_encodings = [np.ones(128) * 9]
    faces.train_from_cluster_export("Ana", [str(photo("Ana", "1.jpg", 0))])
    retrain()
    assert [e[0] for e in faces.saved_faces()[0]] == [0]


def test_what_was_learned_is_remembered_after_a_restart(faces, encoded):
    photo("Ana", "1.jpg", 0)
    retrain()
    faces.set_recognition_threshold(0.5)
    faces.trained_photos = {}
    faces.load_encodings()
    encoded.clear()
    retrain()
    assert encoded == []


def test_an_install_from_before_this_record_learns_everybody_once(faces, encoded):
    photo("Ana", "1.jpg", 0)
    faces.train_face_recognition()
    store = faces._encodings_json_path()
    with open(store, encoding="utf-8") as f:
        data = json.load(f)
    del data["trained_photos"]
    with open(store, "w", encoding="utf-8") as f:
        json.dump(data, f)
    faces.load_encodings()
    assert retrain()["people_trained"] == ["Ana"]
    assert faces.saved_faces()[1] == ["Ana"]


@pytest.mark.parametrize("train", [
    lambda faces: faces.train_face_recognition(),
    lambda faces: faces.train_person("Ana"),
    lambda faces: faces.train_from_cluster_export(
        "Ana", [str(person_dir("Ana") / "uploaded" / "1.jpg")]),
])
def test_photos_learned_another_way_are_not_encoded_again(faces, encoded, train):
    photo("Ana", "1.jpg", 0)
    train(faces)
    encoded.clear()
    retrain()
    assert encoded == []


def test_a_renamed_person_is_not_encoded_again(faces, encoded):
    photo("Ana", "1.jpg", 0)
    retrain()
    person_dir("Ana").rename(person_dir("Anna"))
    faces.rename_person("Ana", "Anna")
    encoded.clear()
    retrain()
    assert encoded == []
    assert faces.saved_faces()[1] == ["Anna"]


def test_a_person_renamed_onto_another_is_trained_again(faces, encoded):
    photo("Ana", "1.jpg", 0)
    photo("Anna", "2.jpg", 1)
    retrain()
    person_dir("Ana").joinpath("uploaded", "1.jpg").rename(
        person_dir("Anna") / "uploaded" / "1.jpg")
    faces.rename_person("Ana", "Anna")
    retrain()
    assert faces.saved_faces()[1] == ["Anna", "Anna"]


@pytest.mark.parametrize("unrecorded", ["Ana", "Anna"])
def test_joining_people_forgets_photos_deleted_before_updating(faces, unrecorded):
    photo("Ana", "1.jpg", 0)
    gone = photo(unrecorded, "gone.jpg", 9)
    photo("Anna", "2.jpg", 1)
    retrain()
    gone.unlink()
    del faces.trained_photos[unrecorded]
    for path in (person_dir("Ana") / "uploaded").iterdir():
        path.rename(person_dir("Anna") / "uploaded" / f"Ana-{path.name}")
    faces.rename_person("Ana", "Anna")
    retrain()
    assert sorted(e[0] for e in faces.saved_faces()[0]) == [0, 1]
    assert set(faces.saved_faces()[1]) == {"Anna"}


def test_a_photo_removed_while_training_is_not_counted_as_learned(faces, monkeypatch):
    photo("Ana", "1.jpg", 0)
    retrain()
    photo("Ana", "2.jpg", 1)
    going = photo("Ana", "3.jpg", 2)
    real = faces.train_from_cluster_export

    def train(*args):
        going.unlink()
        return real(*args)

    monkeypatch.setattr(faces, "train_from_cluster_export", train)
    result = retrain()
    assert (result["photos_learned"], result["photos_failed"]) == (1, 1)


def test_one_person_who_cannot_be_trained_does_not_stop_the_others(faces, monkeypatch):
    photo("Ana", "1.jpg", 0)
    photo("Ben", "1.jpg", 5)
    real = faces.train_person

    def train(name):
        if name == "Ana":
            raise OSError("disk fault")
        return real(name)

    monkeypatch.setattr(faces, "train_person", train)
    with pytest.raises(RuntimeError, match="Ana: disk fault"):
        retrain()
    assert faces.saved_faces()[1] == ["Ben"]


def test_a_photo_without_a_face_is_reported_and_not_tried_again(faces, encoded):
    photo("Ana", "1.jpg", "nobody")
    result = retrain()
    assert (result["photos_failed"], result["model_trained"]) == (1, False)
    encoded.clear()
    retrain()
    assert encoded == []


def test_a_photo_that_cannot_be_read_is_tried_again(faces):
    photo("Ana", "1.jpg", 0)
    photo("Ana", "2.jpg", "damaged")
    assert retrain()["photos_failed"] == 1
    photo("Ana", "2.jpg", "1.00000")  # the same size as before
    retrain()
    assert faces.saved_faces()[1] == ["Ana", "Ana"]


def test_an_empty_gallery_does_not_forget_the_person(faces):
    """Photos that vanished are more likely a fault than a request."""
    only = photo("Ana", "1.jpg", 0)
    retrain()
    only.unlink()
    retrain()
    assert faces.saved_faces()[1] == ["Ana"]


def test_webp_photos_count_for_one_person_too(faces):
    photo("Ana", "1.webp", 0)
    faces.train_person("Ana")
    assert faces.saved_faces()[1] == ["Ana"]


def test_past_faces_are_searched_even_when_training_was_done_earlier(faces, monkeypatch):
    """An upload trains straight away but searches nothing, so this is the search."""
    searches = []

    async def search(self, config):
        searches.append(config)
        return {"events_updated": 3}

    monkeypatch.setattr(scheduled_tasks.ScheduledTasksManager, "search_past_faces", search)
    photo("Ana", "1.jpg", 0)
    faces.train_person("Ana")
    assert retrain()["events_updated"] == 3
    assert retrain(retroactive_search=False)["events_updated"] == 0
    assert len(searches) == 1


def test_confirmed_faces_from_the_cameras_are_learned(faces, db_session, monkeypatch):
    (paths.snapshots_dir).mkdir(parents=True, exist_ok=True)
    db_session.add(models.Person(name="Ana", origin="user"))
    face_id, = add_faces(db_session, 1, name="Ana")
    (paths.snapshots_dir / f"face_{face_id}.jpg").write_text("2")
    assert retrain(include_clusters=False)["people_trained"] == []
    assert retrain()["people_trained"] == ["Ana"]


def test_missing_face_recognition_is_a_failure_not_a_success(
        faces, client, admin_auth_headers, monkeypatch):
    monkeypatch.setattr(face_recognition, "FACE_RECOGNITION_AVAILABLE", False)
    for url in ("train-and-search", "tasks/model_retrain/run"):
        response = client.post(f"/api/scheduled-tasks/{url}", headers=admin_auth_headers)
        assert response.status_code == 500
        assert "not installed" in response.json()["detail"]


def test_the_button_says_what_it_did(faces, client, admin_auth_headers):
    def press():
        response = client.post("/api/scheduled-tasks/train-and-search",
                               headers=admin_auth_headers)
        assert response.status_code == 200, response.text
        return response.json()["message"]

    photo("Ana", "1.jpg", 0)
    assert press() == "Learned 1 new photo of Ana. No past faces matched."
    assert press() == "No new photos to learn from. No past faces matched."
    photo("Ana", "2.jpg", "nobody")
    assert press() == ("No new photos to learn from. 1 photo could not be used. "
                       "No past faces matched.")


def test_exporting_a_cluster_trains_the_person(
        faces, client, admin_auth_headers, db_session):
    cluster = models.FaceCluster(label="Ana", face_count=1)
    db_session.add(cluster)
    db_session.commit()
    cluster_id = cluster.id
    face_id, = add_faces(db_session, 1, name="Ana", cluster=cluster)
    (paths.snapshots_dir / f"face_{face_id}.jpg").write_text("2")
    response = client.post(f"/api/clusters/export-and-train/{cluster_id}",
                           headers=admin_auth_headers)
    assert response.status_code == 200, response.text
    assert response.json()["model_retrained"] is True
    assert faces.saved_faces()[1] == ["Ana"]


def test_switching_a_task_on_is_kept_if_the_app_is_killed(
        faces, client, admin_auth_headers, monkeypatch):
    monkeypatch.setattr(scheduled_tasks, "_manager", None)
    response = client.put("/api/scheduled-tasks/tasks/model_retrain",
                          headers=admin_auth_headers, json={"enabled": True})
    assert response.status_code == 200, response.text
    restarted = scheduled_tasks.ScheduledTasksManager()
    asyncio.run(restarted._load_settings())
    assert restarted.tasks[TaskType.MODEL_RETRAIN].enabled is True
