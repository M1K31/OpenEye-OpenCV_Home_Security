# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
Renaming, deleting, merging and confirming have to reach everywhere a person is.

A person is a folder, a record, a name on detections, a label on clusters, a set
of encodings and a name in automations. Each action used to change some of those,
and the rest went on describing somebody who had been renamed or removed.
"""

import numpy as np
import pytest

from backend.core import face_recognition, person_reassignment
from backend.core.face_clustering import FaceClusteringService
from backend.core.gallery import images_in, uploaded_dir
from backend.core.paths import paths
from backend.database import models
from backend.utils.safe_paths import UnsafePathError
from tests.api.test_people_from_a_cluster import (  # noqa: F401 (fixtures)
    add_faces, api, mixed, person, recogniser, retrained,
)

Face = models.FaceDetectionEvent


def add_cluster(db, label, count, name=None):
    cluster = models.FaceCluster(label=label, is_identified=not label.startswith("unknown"),
                                 face_count=count)
    db.add(cluster)
    db.commit()
    ids = add_faces(db, count, name=name or label, cluster=cluster)
    if count:
        person_reassignment.rebuild_gallery(name or label, db, dry_run=False)
    return cluster.id, ids


def add_person(db, name):
    db.add(models.Person(name=name, origin="user"))
    db.commit()


@pytest.fixture
def delete_person(client, admin_auth_headers, db_session):
    def delete(name):
        response = client.delete(f"/api/faces/people/{name}", headers=admin_auth_headers)
        assert response.status_code == 200, response.text
        db_session.expire_all()
    return delete


def names(db):
    db.expire_all()
    return sorted(name for (name,) in db.query(Face.person_name))


def snapshots():
    return len(images_in(paths.snapshots_dir))


class TestRenaming:
    @pytest.fixture
    def ana(self, db_session, recogniser):
        add_person(db_session, "Ana")
        cluster_id, ids = add_cluster(db_session, "Ana", 3)
        recogniser.known_face_names[:] = ["Ana", "Ben"]
        recogniser.known_face_encodings[:] = [np.zeros(128), np.ones(128)]
        return cluster_id

    def rename(self, api, old, new, expect=200):
        response = api.call("PUT", f"/faces/people/{old}", name=new)
        assert response.status_code == expect, response.text
        return response.json()

    def test_the_new_name_is_used_everywhere(self, api, ana, db_session, recogniser):
        db_session.add(models.AutomationRule(name="Hello", person_name="Ana", actions="[]"))
        db_session.commit()
        person_id = person(db_session, "Ana").id

        assert self.rename(api, "Ana", "Anna")["photo_count"] == 3

        assert api.people() == {"Anna": 3}
        assert names(db_session) == ["Anna"] * 3
        assert person(db_session, "Ana") is None
        assert person(db_session, "Anna").id == person_id
        assert db_session.query(models.FaceCluster).one().label == "Anna"
        assert db_session.query(models.AutomationRule).one().person_name == "Anna"
        assert recogniser.known_face_names == ["Anna", "Ben"]

    def test_a_linked_account_follows(self, api, ana, db_session):
        user = db_session.query(models.User).first()
        user.face_profile_name = "Ana"
        db_session.commit()
        self.rename(api, "Ana", "Anna")
        db_session.expire_all()
        assert db_session.get(models.User, user.id).face_profile_name == "Anna"

    def test_naming_a_placeholder_confirms_them(self, api, mixed, db_session):
        self.rename(api, "unknown1", "Ana")
        assert person(db_session, "Ana").is_confirmed
        assert db_session.query(models.FaceCluster).one().is_identified

    def test_only_the_case_can_change(self, api, ana):
        self.rename(api, "Ana", "ANA")
        assert api.people() == {"ANA": 3}

    @pytest.mark.parametrize("taken", ["Ben", "ben"])
    def test_a_name_in_use_is_refused_and_nothing_changes(self, api, ana, db_session, taken):
        add_person(db_session, "Ben")
        self.rename(api, "Ana", taken, expect=400)
        assert names(db_session) == ["Ana"] * 3
        assert api.people() == {"Ana": 3}

    @pytest.mark.parametrize("new", ["Unknown", "unknown7", "///"])
    def test_a_placeholder_is_not_a_name(self, api, ana, new):
        self.rename(api, "Ana", new, expect=400)


class TestDeletingAPerson:
    def test_nothing_is_left_of_them(self, delete_person, db_session):
        add_person(db_session, "Ana")
        add_cluster(db_session, "Ana", 3)
        add_cluster(db_session, "unknown1", 2)
        user = db_session.query(models.User).first()
        user.face_profile_name = "Ana"
        db_session.commit()

        delete_person("Ana")

        assert person(db_session, "Ana") is None
        assert names(db_session) == ["unknown1"] * 2
        assert snapshots() == 2
        assert [c.label for c in db_session.query(models.FaceCluster)] == ["unknown1"]
        assert db_session.get(models.User, user.id).face_profile_name is None

    def test_an_entry_called_unknown_does_not_take_every_unknown_face(self, delete_person, db_session):
        """Marking faces Unknown used to create this entry, so people will delete it."""
        add_faces(db_session, 2, name="Unknown")
        person_reassignment.rebuild_gallery("Unknown", db_session, dry_run=False)

        delete_person("Unknown")

        assert names(db_session) == ["Unknown"] * 2
        assert snapshots() == 2

    def test_other_people_in_their_cluster_keep_their_faces(self, delete_person, db_session):
        cluster_id, _ = add_cluster(db_session, "Ana", 2)
        cluster = db_session.get(models.FaceCluster, cluster_id)
        add_faces(db_session, 1, name="Ben", cluster=cluster)

        delete_person("Ana")

        ben = db_session.query(Face).one()
        assert (ben.person_name, ben.cluster_id) == ("Ben", None)


class TestDeletingACluster:
    def delete(self, api, cluster_id, **options):
        response = api.call("DELETE", f"/clusters/{cluster_id}", **options)
        assert response.status_code == 200, response.text
        return response.json()

    def test_deleting_every_face_removes_their_pictures_too(self, api, mixed, db_session):
        cluster_id, _ = mixed
        self.delete(api, cluster_id, delete_faces=True)

        assert db_session.query(Face).count() == 0
        assert snapshots() == 0
        assert api.people() == {}

    def test_it_empties_a_named_persons_camera_photos_but_not_uploads(self, api, db_session, retrained):
        cluster_id, _ = add_cluster(db_session, "Ana", 3)
        (uploaded_dir("Ana") / "chosen.jpg").write_bytes(b"jpeg")
        self.delete(api, cluster_id, delete_faces=True)

        assert api.people() == {"Ana": 1}
        assert retrained == ["Ana"]

    def test_chosen_names_survive_ungrouping(self, api, db_session):
        cluster_id, _ = add_cluster(db_session, "Ana", 2)
        self.delete(api, cluster_id)

        assert names(db_session) == ["Ana"] * 2
        assert api.people() == {"Ana": 2}

    def test_a_placeholder_goes_with_its_group(self, api, mixed, db_session):
        cluster_id, _ = mixed
        self.delete(api, cluster_id)

        assert names(db_session) == ["Unknown"] * 6
        assert api.people() == {}


class TestMerging:
    def merge(self, api, *ids, name=None, expect=200):
        response = api.call("POST", "/clusters/merge", cluster_ids=list(ids), new_name=name)
        assert response.status_code == expect, response.text
        return response.json()

    def test_a_new_name_creates_that_person_with_every_face(self, api, db_session, recogniser):
        first, _ = add_cluster(db_session, "unknown1", 3)
        second, _ = add_cluster(db_session, "unknown2", 2)
        self.merge(api, first, second, name="Ana")

        assert api.people() == {"Ana": 5}
        assert names(db_session) == ["Ana"] * 5
        assert person(db_session, "Ana").is_confirmed
        cluster = db_session.query(models.FaceCluster).one()
        assert (cluster.label, cluster.face_count) == ("Ana", 5)

    def test_a_name_already_chosen_is_kept(self, api, db_session):
        first, _ = add_cluster(db_session, "unknown1", 2)
        second, _ = add_cluster(db_session, "Ana", 2)
        self.merge(api, first, second)
        assert api.people() == {"Ana": 4}

    def test_two_chosen_names_need_a_decision(self, api, db_session):
        first, _ = add_cluster(db_session, "Ana", 2)
        second, _ = add_cluster(db_session, "Ben", 2)
        self.merge(api, first, second, expect=400)
        assert db_session.query(models.FaceCluster).count() == 2

    def test_unnamed_groups_become_one_placeholder(self, api, db_session):
        first, _ = add_cluster(db_session, "unknown1", 2)
        second, _ = add_cluster(db_session, "unknown2", 2)
        self.merge(api, first, second)
        assert api.people() == {"unknown1": 4}
        assert not db_session.query(models.FaceCluster).one().is_identified

    def test_an_empty_group_does_not_break_it(self, api, db_session):
        first, _ = add_cluster(db_session, "unknown1", 0)
        second, _ = add_cluster(db_session, "unknown2", 2)
        self.merge(api, first, second, name="Ana")
        assert api.people() == {"Ana": 2}


class TestConfirming:
    def shown(self, api, cluster_id):
        faces = api.call("GET", f"/clusters/{cluster_id}/faces").json()["faces"]
        return {f["id"] for f in faces if f["confirmed_at"]}

    @pytest.fixture
    def group(self, db_session):
        cluster_id, ids = add_cluster(db_session, "unknown1", 6)
        db_session.query(Face).update({
            "location_top": 0, "location_right": 1, "location_bottom": 1, "location_left": 0})
        db_session.commit()
        return cluster_id, ids

    def test_confirmed_faces_are_remembered(self, api, group):
        cluster_id, ids = group
        api.call("POST", f"/clusters/{cluster_id}/faces/{ids[0]}/review", action="confirm")
        api.call("POST", f"/clusters/{cluster_id}/faces/bulk-review", action="confirm", face_ids=ids[1:3])
        assert self.shown(api, cluster_id) == set(ids[:3])

    def test_moving_a_face_out_undoes_it(self, api, group, db_session):
        cluster_id, ids = group
        for action in ("confirm", "reject"):
            api.call("POST", f"/clusters/{cluster_id}/faces/bulk-review", action=action, face_ids=ids[:1])
        assert db_session.get(Face, ids[0]).confirmed_at is None

    def test_reclustering_does_not_break_up_confirmed_faces(self, api, group, db_session):
        cluster_id, ids = group
        api.call("POST", f"/clusters/{cluster_id}/faces/bulk-review", action="confirm", face_ids=ids[:4])
        FaceClusteringService().cluster_unknown_faces(db_session, recalculate=True)

        db_session.expire_all()
        held = {f.id for f in db_session.query(Face).filter(Face.cluster_id == cluster_id)}
        assert held == set(ids[:4])
        assert db_session.get(models.FaceCluster, cluster_id).face_count == 4


class TestNamesThatAreNotFolders:
    """".." is a folder that exists, and it holds more than the gallery."""

    @pytest.fixture
    def outside(self, tmp_path, monkeypatch):
        gallery = tmp_path / "data" / "faces"
        gallery.mkdir(parents=True)
        photo = gallery.parent / "recording.jpg"
        photo.write_bytes(b"jpg")
        monkeypatch.setattr(paths, "faces_dir", gallery)
        monkeypatch.setattr(face_recognition.get_face_manager(), "faces_folder", gallery)
        return photo

    @pytest.mark.parametrize("name", ["%2E%2E", "%2E%2E%5Cevil"])
    def test_they_are_refused(self, client, admin_auth_headers, outside, name):
        url = f"/api/faces/people/{name}"
        codes = [response.status_code for response in (
            client.put(url, json={"name": "Ana"}, headers=admin_auth_headers),
            client.delete(f"{url}/photos/recording.jpg", headers=admin_auth_headers),
            client.delete(url, headers=admin_auth_headers),
        )]
        assert outside.exists()
        assert codes == [400, 400, 400]

    def test_the_recogniser_refuses_them_too(self, outside):
        with pytest.raises(UnsafePathError):
            face_recognition.get_face_manager().delete_person("..")
        assert outside.exists()
