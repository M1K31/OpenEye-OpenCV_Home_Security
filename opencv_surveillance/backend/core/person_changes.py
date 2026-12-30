# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security

"""
Renaming and removing people, everywhere they are recorded.

A person is a gallery folder, a Person row, a name on detections, a label on
clusters, encodings in the recogniser, and a name in automations and accounts.
A route that changes only some of those leaves the rest describing somebody who
is no longer called that, or no longer there.

Moving detections between people lives in person_reassignment.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import List, Optional

from backend.core import person_reassignment

logger = logging.getLogger(__name__)


class NameNotAllowed(ValueError):
    """The name cannot be given to this person. The message is for the user."""


@dataclass
class Removed:
    detections: int = 0
    clusters: int = 0
    snapshots: int = 0
    people: List[str] = field(default_factory=list)


def remove_snapshot_file(snapshot_path: Optional[str]) -> bool:
    """
    Delete a detection's snapshot from disk. Returns True if a file was removed.

    Snapshot paths are stored inconsistently — some absolute, some rooted at
    "/data/snapshots/...", some bare filenames — because they were written by
    different code paths over time. Rather than trust the stored string, resolve
    it against the configured snapshots directory and refuse anything that lands
    outside it: a path from the database should never be able to direct a delete
    at an arbitrary location on disk.
    """
    if not snapshot_path:
        return False

    try:
        from backend.core.paths import paths

        snap_root = os.path.realpath(str(paths.snapshots_dir))
        raw = str(snapshot_path).replace("\\", "/")

        marker = "data/snapshots/"
        idx = raw.rfind(marker)
        relative = raw[idx + len(marker):] if idx != -1 else os.path.basename(raw)

        candidate = os.path.realpath(os.path.join(snap_root, relative))

        # Containment check, not decoration: without it a stored value of
        # "../../etc/something" would escape the snapshots directory.
        if not candidate.startswith(snap_root + os.sep):
            logger.warning(
                "Refusing to delete snapshot outside the snapshots directory: %r",
                snapshot_path)
            return False

        if os.path.isfile(candidate):
            os.remove(candidate)
            return True
        return False

    except Exception as e:
        # A missing or unreadable file must not fail the database deletion; the
        # row is the thing that matters, the file is best-effort cleanup.
        logger.warning("Could not remove snapshot %r: %s", snapshot_path, e)
        return False


def delete_detections(db, *which) -> Removed:
    """
    Delete the detections matching these conditions, and what was made from them.

    Their snapshots go, their clusters are recounted or removed, and the people
    they belonged to lose those photos and are trained again without them.
    Uploaded photos are kept.
    """
    from backend.database.models import FaceDetectionEvent

    rows = db.query(
        FaceDetectionEvent.snapshot_path, FaceDetectionEvent.person_name,
        FaceDetectionEvent.cluster_id).filter(*which).all()
    people = sorted({r.person_name for r in rows
                     if r.person_name and r.person_name != "Unknown"})

    db.query(FaceDetectionEvent).filter(*which).delete(synchronize_session=False)
    gone = person_reassignment.settle_clusters(
        db, sorted({r.cluster_id for r in rows if r.cluster_id}))

    snapshots = sum(1 for r in rows if remove_snapshot_file(r.snapshot_path))
    for name in people:
        person_reassignment.rebuild_gallery(name, db, dry_run=False, allow_empty=True)
    person_reassignment.retrain_later(people)

    return Removed(detections=len(rows), clusters=len(gone),
                   snapshots=snapshots, people=people)


def rename_person(db, old_name: str, new_name: str) -> str:
    """
    Rename a person who has a gallery. Returns the name as stored.

    Raises FileNotFoundError when there is nobody by the old name, and
    NameNotAllowed when the new one is taken, a placeholder or unusable.
    """
    from backend.core.face_clustering import _is_unnamed
    from backend.core.face_recognition import get_face_manager
    from backend.core.gallery import person_dir
    from backend.core.person_names import clean_person_name, known_names, resolve_person_name
    from backend.database import models

    if not person_dir(old_name).is_dir():
        raise FileNotFoundError(old_name)
    if old_name == "Unknown":
        raise NameNotAllowed(
            "'Unknown' is every face nobody has recognised, not one person. "
            "Move the detections that are theirs instead.")

    name = clean_person_name(new_name)
    if not name:
        raise NameNotAllowed("Invalid new person name")
    if name == old_name:
        return name
    if _is_unnamed(name):
        raise NameNotAllowed(f"'{name}' is used for people nobody has named yet")

    # Without the old name, so that only its case or punctuation can change.
    others = [known for known in known_names(db) if known != old_name]
    existing = resolve_person_name(db, new_name, others)
    if existing in others:
        raise NameNotAllowed(
            f"Person '{existing}' already exists. Merge them from Face Clustering "
            f"or move the detections instead.")

    row = db.query(models.Person).filter(models.Person.name == old_name).first()
    if row is not None:
        row.name = name
        db.flush()
    # Naming a placeholder is somebody vouching for them.
    person = person_reassignment.confirm_person(db, name)

    db.query(models.FaceDetectionEvent).filter(
        models.FaceDetectionEvent.person_name == old_name
    ).update({"person_name": name, "person_id": person.id}, synchronize_session=False)
    db.query(models.FaceCluster).filter(
        models.FaceCluster.label == old_name
    ).update({"label": name, "person_id": person.id, "is_identified": True},
             synchronize_session=False)
    db.query(models.AutomationRule).filter(
        models.AutomationRule.person_name == old_name
    ).update({"person_name": name}, synchronize_session=False)
    db.query(models.User).filter(
        models.User.face_profile_name == old_name
    ).update({"face_profile_name": name}, synchronize_session=False)
    db.query(models.FaceTrainingSession).filter(
        models.FaceTrainingSession.person_name == old_name
    ).update({"person_name": name}, synchronize_session=False)

    # The folder moves before the commit, so a rename the disk refuses leaves
    # the records as they were.
    os.rename(person_dir(old_name), person_dir(name))
    try:
        db.commit()
    except Exception:
        os.rename(person_dir(name), person_dir(old_name))
        raise

    get_face_manager().rename_person(old_name, name)
    logger.info("Renamed person '%s' to '%s'", old_name, name)
    return name


def delete_person(db, name: str) -> Optional[Removed]:
    """
    Remove a person: gallery, encodings, detections, snapshots and record.

    None when they have no gallery. Automations are left for the user to review.
    """
    from backend.core.face_recognition import get_face_manager
    from backend.core.gallery import person_dir
    from backend.database import models

    if not person_dir(name).is_dir():
        return None

    person = db.query(models.Person).filter(models.Person.name == name).first()
    removed = Removed(people=[name])

    # Clusters of theirs can also hold faces since given to somebody else.
    clusters = [cluster_id for (cluster_id,) in db.query(models.FaceCluster.id).filter(
        models.FaceCluster.label == name)]
    if clusters:
        db.query(models.FaceDetectionEvent).filter(
            models.FaceDetectionEvent.cluster_id.in_(clusters),
        ).update({"cluster_id": None, "confirmed_at": None}, synchronize_session=False)
        removed.clusters = db.query(models.FaceCluster).filter(
            models.FaceCluster.id.in_(clusters)).delete(synchronize_session=False)

    # "Unknown" is on every face nobody has recognised. Older versions could
    # list it as a person, and removing that entry must not remove those faces.
    snapshots = []
    if name.lower() != "unknown":
        theirs = models.FaceDetectionEvent.person_name == name
        rows = db.query(models.FaceDetectionEvent.snapshot_path,
                        models.FaceDetectionEvent.cluster_id).filter(theirs).all()
        snapshots = [r.snapshot_path for r in rows]
        removed.detections = db.query(models.FaceDetectionEvent).filter(
            theirs).delete(synchronize_session=False)
        removed.clusters += len(person_reassignment.settle_clusters(
            db, sorted({r.cluster_id for r in rows if r.cluster_id})))

    if person is not None:
        for model in (models.FaceDetectionEvent, models.FaceCluster):
            db.query(model).filter(model.person_id == person.id).update(
                {"person_id": None}, synchronize_session=False)
        db.delete(person)
    db.query(models.User).filter(
        models.User.face_profile_name == name
    ).update({"face_profile_name": None}, synchronize_session=False)
    db.commit()

    # Files go last: a database error leaves the person whole, and a folder that
    # cannot be removed is still listed, so deleting them again finishes it.
    # Snapshots before that folder, because only this call knows which they were.
    removed.snapshots = sum(1 for s in snapshots if remove_snapshot_file(s))
    if not get_face_manager().delete_person(name):
        raise OSError(f"The photos of '{name}' could not be deleted. Try again.")
    return removed
