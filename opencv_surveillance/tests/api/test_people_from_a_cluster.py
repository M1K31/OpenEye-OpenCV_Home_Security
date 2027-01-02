# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
Naming faces in a cluster has to create the person, not only the label.

The cluster window's "Create New" renamed detections and made a cluster with
that name. It wrote no person record, no gallery and no training, and the People
page lists galleries, so everybody created from a mixed cluster was missing from
it while the request reported success.
"""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.core import person_reassignment
from backend.core.paths import paths
from backend.database import models


@pytest.fixture(autouse=True)
def recogniser(monkeypatch, tmp_path):
    """The real manager on this test's folders, with nothing trained."""
    from backend.core.face_recognition import get_face_manager

    manager = get_face_manager()
    monkeypatch.setattr(manager, "faces_folder", paths.faces_dir)
    monkeypatch.setattr(manager, "encodings_file", str(tmp_path / "encodings.pkl"))
    monkeypatch.setattr(manager, "known_face_encodings", [])
    monkeypatch.setattr(manager, "known_face_names", [])
    monkeypatch.setattr(manager, "trained_photos", {})
    return manager


@pytest.fixture(autouse=True)
def retrained(monkeypatch):
    """Who was sent for training. Encoding itself needs dlib and real faces."""
    people = []
    monkeypatch.setattr(person_reassignment, "_retrain", people.extend)

    class RunsAtOnce:
        """In place of the background thread, so nothing is checked too early."""
        def __init__(self, target, args=(), daemon=None):
            self.start = lambda: target(*args)

    monkeypatch.setattr(person_reassignment, "threading", SimpleNamespace(Thread=RunsAtOnce))
    return people


def add_faces(db, count, name="unknown1", cluster=None, snapshots=True):
    faces = []
    for _ in range(count):
        face = models.FaceDetectionEvent(
            camera_id="cam", person_name=name, confidence=0.5,
            detected_at=datetime(2026, 1, 1) + timedelta(minutes=len(faces)),
            cluster_id=cluster.id if cluster else None)
        db.add(face)
        db.flush()
        if snapshots:
            (paths.snapshots_dir / f"face_{face.id}.jpg").write_bytes(b"jpeg")
            face.snapshot_path = f"/data/snapshots/face_{face.id}.jpg"
        faces.append(face)
    db.commit()
    return [face.id for face in faces]


@pytest.fixture
def mixed(db_session):
    """An auto-named cluster of six faces, with the gallery it was trained from."""
    cluster = models.FaceCluster(label="unknown1", is_identified=False, face_count=6)
    db_session.add(cluster)
    db_session.commit()
    ids = add_faces(db_session, 6, cluster=cluster)
    person_reassignment.rebuild_gallery("unknown1", db_session, dry_run=False)
    return cluster.id, ids


@pytest.fixture
def api(client, user_auth_headers, db_session):
    class Api:
        def call(self, method, path, **json):
            response = client.request(method, f"/api{path}", headers=user_auth_headers,
                                      **({"json": json} if json else {}))
            db_session.expire_all()
            return response

        def move(self, cluster_id, face_ids, name):
            response = self.call(
                "POST", f"/clusters/{cluster_id}/faces/bulk-review",
                face_ids=face_ids, action="reject", reassign_to=name)
            assert response.status_code == 200, response.text
            return response.json()

        def people(self):
            return {p["name"]: p["photo_count"]
                    for p in self.call("GET", "/faces/people").json()["data"]}

    return Api()


def person(db, name):
    return db.query(models.Person).filter(models.Person.name == name).first()


class TestSplittingAMixedCluster:
    def test_everyone_created_is_listed_with_their_photos(self, api, mixed):
        cluster_id, ids = mixed
        for name, faces in (("Ana", ids[:2]), ("Ben", ids[2:4]), ("Cam", ids[4:])):
            api.move(cluster_id, faces, name)

        assert api.people() == {"Ana": 2, "Ben": 2, "Cam": 2}

    def test_the_people_are_confirmed_and_linked_to_their_faces(self, api, mixed, db_session):
        cluster_id, ids = mixed
        api.move(cluster_id, ids[:2], "Ana")
        api.move(cluster_id, ids[2:], "Ben")

        for name, faces in (("Ana", ids[:2]), ("Ben", ids[2:])):
            row = person(db_session, name)
            assert row is not None and row.is_confirmed
            linked = db_session.query(models.FaceDetectionEvent).filter_by(person_id=row.id)
            assert sorted(f.id for f in linked) == faces

    def test_the_mixed_group_stops_holding_the_faces_moved_out(self, api, mixed, retrained):
        cluster_id, ids = mixed
        result = api.move(cluster_id, ids[:2], "Ana")

        assert api.people()["unknown1"] == 4
        assert {"Ana", "unknown1"} <= set(retrained)
        assert result["faces_reassigned"] == 2
        assert result["cluster_deleted"] is False

    def test_the_group_is_pictured_by_a_face_it_still_holds(self, api, mixed, db_session):
        from backend.core.face_clustering import FaceClusteringService
        import numpy as np

        service = FaceClusteringService()
        cluster_id, ids = mixed
        for face_id in ids:
            face = db_session.get(models.FaceDetectionEvent, face_id)
            person_number = 0.0 if face_id in ids[:2] else 1.0
            face.face_encoding = service.encode_face_encoding(np.full(128, person_number))
        cluster = db_session.get(models.FaceCluster, cluster_id)
        cluster.representative_snapshot_path = f"/data/snapshots/face_{ids[0]}.jpg"
        cluster.representative_encoding = service.encode_face_encoding(np.zeros(128))
        db_session.commit()

        api.move(cluster_id, ids[:2], "Ana")

        cluster = db_session.get(models.FaceCluster, cluster_id)
        assert cluster.representative_snapshot_path in {
            f"/data/snapshots/face_{i}.jpg" for i in ids[2:]}
        assert service.decode_face_encoding(cluster.representative_encoding).mean() == 1.0

    def test_the_cluster_goes_when_its_last_face_does(self, api, mixed, db_session):
        cluster_id, ids = mixed
        assert api.move(cluster_id, ids, "Ana")["cluster_deleted"] is True
        assert db_session.query(models.FaceCluster).count() == 0

    def test_a_single_face_creates_the_person_too(self, api, mixed, db_session):
        cluster_id, ids = mixed
        response = api.call("POST", f"/clusters/{cluster_id}/faces/{ids[0]}/review",
                            action="reject", reassign_to="Ana")

        assert response.status_code == 200, response.text
        assert api.people() == {"Ana": 1, "unknown1": 5}
        assert person(db_session, "Ana").is_confirmed

    def test_a_name_with_nothing_usable_in_it_is_refused(self, api, mixed, db_session):
        cluster_id, ids = mixed
        response = api.call("POST", f"/clusters/{cluster_id}/faces/bulk-review",
                            face_ids=ids[:1], action="reject", reassign_to="///")

        assert response.status_code == 400
        assert db_session.get(models.FaceDetectionEvent, ids[0]).person_name == "unknown1"


class TestRejectingWithoutAName:
    def test_moving_every_face_keeps_them_in_the_new_cluster(self, api, mixed, db_session):
        """Deleting the emptied cluster used to unlink the faces just moved."""
        cluster_id, ids = mixed
        response = api.call("POST", f"/clusters/{cluster_id}/faces/bulk-review",
                            face_ids=ids, action="reject")

        new_id = response.json()["new_cluster_id"]
        cluster = db_session.get(models.FaceCluster, new_id)
        assert cluster.face_count == 6
        assert {f.cluster_id for f in db_session.query(models.FaceDetectionEvent)} == {new_id}

    def test_the_same_holds_for_a_single_face(self, api, db_session):
        cluster = models.FaceCluster(label="unknown1", face_count=1)
        db_session.add(cluster)
        db_session.commit()
        (face_id,) = add_faces(db_session, 1, cluster=cluster)

        response = api.call("POST", f"/clusters/{cluster.id}/faces/{face_id}/review",
                            action="reject")

        new_id = response.json()["new_cluster_id"]
        assert db_session.get(models.FaceDetectionEvent, face_id).cluster_id == new_id


class TestNamingAWholeCluster:
    def test_it_records_a_confirmed_person(self, api, mixed, db_session):
        cluster_id, ids = mixed
        response = api.call("POST", f"/clusters/{cluster_id}/assign-name", person_name="Ana")

        assert response.status_code == 200, response.text
        row = person(db_session, "Ana")
        assert row is not None and row.is_confirmed
        assert db_session.query(models.FaceDetectionEvent).filter_by(person_id=row.id).count() == 6


class TestOneNamingRule:
    @pytest.mark.parametrize("typed, stored", [
        ("O'Brien", "O'Brien"),
        ("O\u2019Brien", "O'Brien"),
        ("  Dr. Lee. ", "Dr. Lee"),
        ("Jose\u0301", "Jos\u00e9"),
        ("a/b", "ab"),
    ])
    def test_every_route_stores_the_same_name(self, api, mixed, db_session, typed, stored):
        cluster_id, ids = mixed
        assert api.call("POST", "/faces/people", name=typed).json()["name"] == stored
        api.call("POST", "/faces/history/bulk-reassign", face_ids=ids[:2], new_person_name=typed)
        api.move(cluster_id, ids[2:4], typed)
        api.call("POST", f"/clusters/{cluster_id}/assign-name", person_name=typed)

        assert api.people() == {stored: 6}
        assert [p.name for p in db_session.query(models.Person)] == [stored]

    def test_an_existing_name_is_used_as_it_is(self, api, mixed, db_session):
        """Names saved before the rule must not gain a second spelling."""
        db_session.add(models.Person(name="Lee, Ana", origin="user"))
        db_session.commit()
        cluster_id, ids = mixed
        api.move(cluster_id, ids, "Lee, Ana")

        assert api.people() == {"Lee, Ana": 6}


class TestMarkingAsUnknown:
    def test_unknown_does_not_become_a_person(self, api, db_session):
        ids = add_faces(db_session, 2, name="Ana")
        response = api.call("POST", "/faces/history/bulk-reassign",
                            face_ids=ids, new_person_name="Unknown")

        assert response.status_code == 200, response.text
        assert person(db_session, "Unknown") is None
        assert "Unknown" not in api.people()
        faces = db_session.query(models.FaceDetectionEvent).all()
        assert {(f.person_name, f.person_id) for f in faces} == {("Unknown", None)}


class TestRestoringLostPeople:
    @pytest.fixture
    def lost(self, db_session):
        """What the old cluster window left behind."""
        ghost = models.FaceCluster(label="Ana", is_identified=True, face_count=3)
        empty = models.FaceCluster(label="Ben", is_identified=True, face_count=2)
        db_session.add_all([ghost, empty])
        db_session.commit()
        add_faces(db_session, 3, name="Ana", cluster=ghost)
        add_faces(db_session, 2, name="Ben")
        add_faces(db_session, 2, name="Unknown")
        add_faces(db_session, 2, name="unknown4")

    def test_the_preview_lists_them_and_changes_nothing(self, api, lost, db_session):
        response = api.call("GET", "/faces/lost-people")

        assert response.json()["people"] == [
            {"name": "Ana", "detections": 3, "photos": 3},
            {"name": "Ben", "detections": 2, "photos": 2},
        ]
        assert api.people() == {}
        assert db_session.query(models.Person).count() == 0

    def test_restoring_brings_them_back(self, api, lost, db_session, retrained):
        response = api.call("POST", "/faces/lost-people/restore", names=["Ana", "Ben"])

        assert response.status_code == 200, response.text
        assert api.people() == {"Ana": 3, "Ben": 2}
        assert person(db_session, "Ana").is_confirmed
        assert set(retrained) == {"Ana", "Ben"}
        assert api.call("GET", "/faces/lost-people").json()["people"] == []

    def test_only_the_chosen_people_are_restored(self, api, lost):
        api.call("POST", "/faces/lost-people/restore", names=["Ana"])
        assert api.people() == {"Ana": 3}

    def test_faces_under_another_spelling_join_the_person_already_listed(self, api, db_session):
        """Created as O'Brien, stored as OBrien, then named again in a cluster."""
        add_faces(db_session, 1, name="OBrien")
        person_reassignment.rebuild_gallery("OBrien", db_session, dry_run=False)
        add_faces(db_session, 2, name="O'Brien")

        listed = api.call("GET", "/faces/lost-people").json()["people"]
        assert [p["name"] for p in listed] == ["O'Brien"]
        api.call("POST", "/faces/lost-people/restore", names=["O'Brien"])

        assert api.people() == {"OBrien": 3}
        assert api.call("GET", "/faces/lost-people").json()["people"] == []

    def test_a_name_that_is_not_lost_is_refused(self, api, lost):
        response = api.call("POST", "/faces/lost-people/restore", names=["Nobody"])
        assert response.status_code == 400
        assert api.people() == {}

    def test_the_group_they_came_from_gives_up_their_photos(self, api, mixed, db_session):
        cluster_id, ids = mixed
        db_session.query(models.FaceDetectionEvent).filter(
            models.FaceDetectionEvent.id.in_(ids[:2])).update(
                {"person_name": "Ana", "cluster_id": None}, synchronize_session=False)
        db_session.commit()
        api.call("POST", "/faces/lost-people/restore", names=["Ana"])

        assert api.people() == {"Ana": 2, "unknown1": 4}

    def test_a_viewer_cannot_restore(self, client, lost, auth_headers):
        response = client.post("/api/faces/lost-people/restore", json={"names": ["Ana"]},
                               headers=auth_headers)
        assert response.status_code == 403

    def test_a_group_with_as_many_photos_as_before_is_still_retrained(
            self, api, mixed, db_session, retrained):
        """Two photos leave and two arrive, so the count alone says nothing changed."""
        cluster_id, ids = mixed
        db_session.query(models.FaceDetectionEvent).filter(
            models.FaceDetectionEvent.id.in_(ids[:2])).update(
                {"person_name": "Ana", "cluster_id": None}, synchronize_session=False)
        add_faces(db_session, 2, cluster=db_session.get(models.FaceCluster, cluster_id))
        api.call("POST", "/faces/lost-people/restore", names=["Ana"])

        assert set(retrained) == {"Ana", "unknown1"}


class TestTheRecordsAgree:
    """A face's name, the person it is linked to and its cluster say the same thing."""

    def identity(self, db, face_id):
        face = db.get(models.FaceDetectionEvent, face_id)
        return face.person_name, face.person_id

    @pytest.fixture
    def named(self, db_session):
        from backend.core.face_clustering import FaceClusteringService

        def make(name, count=2, encoding=None):
            cluster = models.FaceCluster(label="unknown1", face_count=count,
                                         representative_encoding=encoding)
            db_session.add(cluster)
            db_session.commit()
            ids = add_faces(db_session, count, cluster=cluster)
            FaceClusteringService().assign_name_to_cluster(db_session, cluster.id, name)
            return cluster.id, ids
        return make

    def test_deleting_a_cluster_keeps_a_chosen_name_and_its_link(self, named, db_session):
        from backend.core.face_clustering import FaceClusteringService

        cluster_id, ids = named("Ana")
        FaceClusteringService().delete_cluster(db_session, cluster_id)
        db_session.expire_all()
        assert self.identity(db_session, ids[0]) == ("Ana", person(db_session, "Ana").id)

    def test_rejecting_faces_to_a_new_group_unlinks_them(self, named, api, db_session):
        cluster_id, ids = named("Ana", 3)
        api.move(cluster_id, ids[:1], None)
        assert self.identity(db_session, ids[0]) == ("Unknown", None)

    def test_consolidating_links_everyone_to_the_person_kept(self, named, db_session):
        import numpy as np
        from backend.core.face_clustering import FaceClusteringService

        service = FaceClusteringService()
        same_face = service.encode_face_encoding(np.zeros(128))
        ids = named("Ana", 3, same_face)[1] + named("Ben", 2, same_face)[1]
        service.consolidate_duplicate_clusters(db_session, dry_run=False)
        db_session.expire_all()

        ana = person(db_session, "Ana").id
        assert {self.identity(db_session, i) for i in ids} == {("Ana", ana)}

    def test_a_group_is_not_pictured_by_a_face_that_left(self, api, mixed, db_session):
        cluster_id, ids = mixed
        db_session.query(models.FaceDetectionEvent).filter(
            models.FaceDetectionEvent.id.in_(ids[1:])).update(
                {"snapshot_path": None}, synchronize_session=False)
        db_session.get(models.FaceCluster, cluster_id).representative_snapshot_path = (
            f"/data/snapshots/face_{ids[0]}.jpg")
        db_session.commit()
        api.move(cluster_id, ids[:1], "Ana")

        assert db_session.get(
            models.FaceCluster, cluster_id).representative_snapshot_path is None

    def test_a_move_whose_photos_could_not_be_written_says_so(self, api, mixed, db_session):
        cluster_id, ids = mixed
        paths.faces_dir.mkdir(parents=True, exist_ok=True)
        (paths.faces_dir / "Ana").write_text("in the way")
        result = api.move(cluster_id, ids[:2], "Ana")

        assert "photos of Ana could not be updated" in result["message"]
        assert self.identity(db_session, ids[0])[0] == "Ana"
        assert db_session.get(models.FaceCluster, cluster_id).face_count == 4


class TestAnotherSpellingOfAListedPerson:
    @pytest.fixture
    def ana(self, db_session):
        add_faces(db_session, 1, name="Ana")
        person_reassignment.rebuild_gallery("Ana", db_session, dry_run=False)

    def test_an_export_includes_their_faces(self, ana, api, db_session, recogniser, monkeypatch):
        from backend.core.face_clustering import FaceClusteringService

        cluster = models.FaceCluster(label="ana", face_count=2)
        db_session.add(cluster)
        db_session.commit()
        add_faces(db_session, 2, name="ana", cluster=cluster)
        stranger = add_faces(db_session, 1, name="Ben", cluster=cluster)[0]
        trained = []
        monkeypatch.setattr(recogniser, "train_from_cluster_export",
                            lambda name, photos: trained.append((name, len(photos))) or {})
        FaceClusteringService()._auto_export_and_train_cluster(db_session, cluster.id, "ana")
        db_session.expire_all()

        assert api.people() == {"Ana": 3}
        assert trained == [("Ana", 2)]
        names = [n for (n,) in db_session.query(models.FaceDetectionEvent.person_name)]
        assert sorted(names) == ["Ana", "Ana", "Ana", "Ben"]
        assert db_session.get(models.FaceDetectionEvent, stranger).person_name == "Ben"

    def test_adding_them_again_confirms_the_person(self, ana, api, db_session):
        response = api.call("POST", "/faces/people", name="ana")

        assert response.status_code == 201, response.text
        assert response.json()["name"] == "Ana"
        assert person(db_session, "Ana").is_confirmed
