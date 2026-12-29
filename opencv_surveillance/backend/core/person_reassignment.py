# Copyright (c) 2025 Mikel Smart
# This file is part of OpenEye-OpenCV_Home_Security

"""
Moving detections between people, and moving their training data with them.

Assignment used to relabel detection records and nothing else. `bulk-reassign`
set `person_name`, cleared `cluster_id`, and never touched the gallery or the
encodings — so after assigning 300 detections to Mikel, the installation held:

    unknown1   400 detections   701 gallery images   701 encodings
    Mikel      300 detections   205 gallery images   205 encodings

The same face trained under two identities. New faces matched whichever was
nearer, so the placeholder kept collecting: a loop that does not resolve on its
own, and the reason "unknown1 still shows 701" was reported as a bug.

The fix is to treat a person's `detected/` gallery as DERIVED from their
detections, and rebuild it whenever those change. That works because every
detection records its own snapshot, so the gallery can be regenerated exactly —
without needing to trace existing gallery files back to detections, which their
filenames do not permit.

Both sides are rebuilt and retrained, because a cluster genuinely can hold two
people and separating them must leave both correct. `uploaded/` is never
touched: those photographs were chosen by a person, and no automatic process
gets to remove them.
"""

from __future__ import annotations

import logging
import shutil
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class ReassignmentPlan:
    target: str = ""
    detections_moved: int = 0
    people_affected: List[str] = field(default_factory=list)
    gallery_before: Dict[str, int] = field(default_factory=dict)
    gallery_after: Dict[str, int] = field(default_factory=dict)
    dry_run: bool = True
    notes: List[str] = field(default_factory=list)
    # People whose photos could not be rewritten after their detections moved.
    failed: List[str] = field(default_factory=list)

    @property
    def warning(self) -> str:
        """What to tell the user about a move that was only partly finished."""
        if not self.failed:
            return ""
        return (f"The photos of {', '.join(self.failed)} could not be updated. Check that "
                "the faces folder can be written to, then move a face again to retry.")

    def describe(self) -> str:
        lines = [
            f"Reassign {self.detections_moved} detection(s) to '{self.target}'"
            + ("  [preview]" if self.dry_run else ""),
            "",
            f"  {'person':<14} {'gallery before':>15} {'gallery after':>14}",
        ]
        for person in sorted(set(self.people_affected)):
            lines.append(
                f"  {person:<14} {self.gallery_before.get(person, 0):>15} "
                f"{self.gallery_after.get(person, 0):>14}")
        lines.extend(f"  note: {n}" for n in self.notes)
        return "\n".join(lines)


def prune_orphaned_placeholders(db, dry_run: bool = True) -> dict:
    """
    Remove auto-named placeholders that no longer describe anyone.

    An `unknownN` gallery exists to hold faces nobody has identified yet. Once
    those detections are assigned to a real person, the placeholder describes
    nothing — but its folder survives, and with it the encodings trained from
    it.

    That is not cosmetic. On a live install `unknown1` held **no detections, no
    person record, and twelve images**, and the recogniser still carried twelve
    encodings under that name — encodings of a face that had since been
    identified as somebody else. The placeholder could therefore win a match
    against the very person whose detections had been moved out of it, and be
    recreated.

    Only `detected/` is removed, and only for names matching the auto-generated
    pattern. That directory is derived from detections by definition, so for a
    person with none the correct contents are none: this makes derived data
    agree with its source rather than discarding anything authored. A gallery
    with anything in `uploaded/` is left alone entirely — somebody put those
    there deliberately, and that makes it a real person under an unfortunate
    name.
    """
    from backend.core.face_clustering import AUTO_UNKNOWN_NAME
    from backend.core.gallery import detected_dir, person_dir, uploaded_dir, images_in
    from backend.core.paths import paths
    from backend.database.models import FaceDetectionEvent

    result = {"examined": [], "pruned": [], "kept": [], "dry_run": dry_run}

    faces_root = paths.faces_dir
    if not faces_root.is_dir():
        return result

    for entry in sorted(faces_root.iterdir()):
        if not entry.is_dir() or not AUTO_UNKNOWN_NAME.match(entry.name):
            continue

        name = entry.name
        result["examined"].append(name)

        detections = db.query(FaceDetectionEvent).filter(
            FaceDetectionEvent.person_name == name).count()
        if detections:
            result["kept"].append(f"{name}: still has {detections} detection(s)")
            continue

        if images_in(uploaded_dir(name)):
            result["kept"].append(f"{name}: has photographs somebody uploaded")
            continue

        images = images_in(detected_dir(name))
        if dry_run:
            result["pruned"].append(f"{name}: would remove {len(images)} image(s)")
            continue

        for image in images:
            try:
                image.unlink()
            except OSError as exc:
                logger.warning("Could not remove %s: %s", image, exc)

        # Take the directories only if they are genuinely empty.
        for directory in (detected_dir(name), uploaded_dir(name), person_dir(name)):
            try:
                directory.rmdir()
            except OSError:
                pass

        # Drop the encodings too.
        #
        # Removing the images is only half of it: the recogniser holds its
        # encodings in memory and on disk, and would go on matching faces
        # against a name that now describes nobody — recreating the placeholder
        # from the very person whose detections were moved out of it.
        #
        # Removed by name rather than by retraining everything: a full retrain
        # re-encodes every photograph of everyone to forget one name, and there
        # are hundreds.
        try:
            from backend.core.face_recognition import get_face_manager

            manager = get_face_manager()
            with _training_lock():
                stale = [i for i, held in enumerate(manager.known_face_names)
                         if held == name]
                for index in reversed(stale):
                    del manager.known_face_encodings[index]
                    del manager.known_face_names[index]
                if stale:
                    manager.statistics["total_encodings"] = len(manager.known_face_encodings)
                    manager.statistics["total_people"] = len(set(manager.known_face_names))
                    manager.save_encodings()
                    result["pruned"].append(
                        f"{name}: dropped {len(stale)} encoding(s)")
                    logger.info("Dropped %d encoding(s) for placeholder '%s'",
                                len(stale), name)
        except Exception as exc:
            # The images are already gone, which is the larger half. Say so
            # rather than failing the whole prune.
            logger.warning("Could not drop encodings for '%s': %s", name, exc)

        # Clean up any empty FaceCluster or Person record still carrying the
        # retired placeholder name (best-effort so lightweight test doubles
        # without full ORM support remain unaffected).
        try:
            from backend.database.models import FaceCluster, Person
            if hasattr(db, "commit"):
                db.query(FaceCluster).filter(
                    FaceCluster.label == name
                ).delete(synchronize_session=False)
                db.query(Person).filter(
                    Person.name == name
                ).delete(synchronize_session=False)
                db.commit()
        except Exception as exc:
            logger.debug("Optional DB record cleanup for placeholder '%s' skipped: %s", name, exc)

        result["pruned"].append(f"{name}: removed {len(images)} image(s)")
        logger.info(
            "Removed placeholder gallery '%s' (%d images, no detections)",
            name, len(images))

    return result


def _retire_if_empty_placeholder(person_name: str, final_count: int, db) -> None:
    """Remove an auto-generated placeholder folder and its encodings once emptied."""
    from backend.core.face_clustering import AUTO_UNKNOWN_NAME
    from backend.core.gallery import detected_dir, images_in, person_dir, uploaded_dir
    from backend.database.models import FaceCluster, FaceDetectionEvent, Person

    if not AUTO_UNKNOWN_NAME.match(person_name or "") or final_count > 0:
        return
    if images_in(uploaded_dir(person_name)):
        return

    remaining_total = db.query(FaceDetectionEvent).filter(
        FaceDetectionEvent.person_name == person_name
    ).count()
    if remaining_total > 0:
        return

    for directory in (detected_dir(person_name), uploaded_dir(person_name), person_dir(person_name)):
        try:
            directory.rmdir()
        except OSError:
            pass

    try:
        from backend.core.face_recognition import get_face_manager
        manager = get_face_manager()
        with _training_lock():
            stale = [i for i, held in enumerate(manager.known_face_names)
                     if held == person_name]
            for index in reversed(stale):
                del manager.known_face_encodings[index]
                del manager.known_face_names[index]
            if stale:
                manager.statistics["total_encodings"] = len(manager.known_face_encodings)
                manager.statistics["total_people"] = len(set(manager.known_face_names))
                manager.save_encodings()
    except Exception as exc:
        logger.warning("Could not drop encodings for retired placeholder '%s': %s", person_name, exc)

    try:
        if hasattr(db, "commit"):
            db.query(FaceCluster).filter(
                FaceCluster.label == person_name
            ).delete(synchronize_session=False)
            db.query(Person).filter(
                Person.name == person_name
            ).delete(synchronize_session=False)
            db.commit()
    except Exception as exc:
        logger.debug("Optional DB record cleanup for placeholder '%s' skipped: %s", person_name, exc)


def rebuild_gallery(person_name: str, db, dry_run: bool = True,
                    allow_empty: bool = False) -> int:
    """
    Regenerate a person's detected/ gallery from their own detections.

    Returns the number of images the gallery holds afterwards.

    Only detected/ is rebuilt. uploaded/ is authored by a person and is never
    touched by anything automatic — that separation is the whole reason phase 3
    exists, and without it this function would silently delete the best training
    images a person has.

    Images whose detection has since been deleted or thinned away do not come
    back. That is the intended meaning of derived: the gallery reflects the
    detections, not the other way round.

    allow_empty is for a caller whose user asked for those detections to go. It
    lifts the refusal, below, to empty a named person's gallery.
    """
    from backend.core.face_clustering import AUTO_UNKNOWN_NAME, _resolve_snapshot_path
    from backend.core.gallery import (
        detected_dir,
        ensure_layout,
        images_in,
    )
    from backend.database.models import FaceDetectionEvent

    is_placeholder = bool(AUTO_UNKNOWN_NAME.match(person_name or ""))
    ensure_layout(person_name)
    target_dir = detected_dir(person_name)

    rows = db.query(FaceDetectionEvent).filter(
        FaceDetectionEvent.person_name == person_name,
        FaceDetectionEvent.snapshot_path.isnot(None),
    ).all()

    wanted: Dict[str, str] = {}
    for row in rows:
        source = _resolve_snapshot_path(row.snapshot_path)
        if not source:
            continue
        # Same naming the exporter uses, so a rebuild is stable: running it
        # twice produces the same filenames rather than a second copy of
        # everything.
        stamp = row.detected_at.strftime("%Y%m%d_%H%M%S") if row.detected_at else "00000000_000000"
        camera = (row.camera_id or "camera").replace("/", "_")
        wanted[f"{stamp}_{camera}_{row.id}.jpg"] = source

    if dry_run:
        return len(wanted)

    import os

    existing = {p.name: p for p in images_in(target_dir)}

    # Refuse to empty a REAL person's gallery that still has images.
    #
    # If a confirmed person has no snapshot-carrying detections but their
    # gallery is full, something upstream is wrong — a rename in flight, a
    # half-finished reassignment — and "delete everything" is far more likely
    # to be a mistake than an instruction. This happened: a rebuild run while
    # Mikel's detections had just been renamed away took his gallery from 205
    # images to 0.
    #
    # By contrast, an `unknownN` placeholder is *expected* to empty out when all
    # of its detections are assigned to a real person — keeping its derived
    # gallery alive would leave the placeholder competing with the person it
    # just became.
    if not wanted and existing and not is_placeholder and not allow_empty:
        logger.warning(
            "Refusing to empty %s's gallery: %s image(s) present but no "
            "snapshot-carrying detections. Fix the detections first.",
            person_name, len(existing))
        return len(existing)

    # Copy BEFORE deleting, so a missing source can never leave a gap. The old
    # order deleted the stale set first and then discovered it could not write
    # the replacements.
    copied = 0
    for name, source in wanted.items():
        destination = target_dir / name
        if destination.exists():
            continue
        try:
            if os.path.exists(source):
                shutil.copy2(source, destination)
                copied += 1
        except Exception as e:
            logger.warning("Could not copy %s into %s: %s", source, person_name, e)

    for name, path in existing.items():
        if name not in wanted:
            try:
                path.unlink()
            except OSError as e:
                logger.warning("Could not remove stale gallery image %s: %s", path, e)

    final = len(images_in(target_dir))
    _retire_if_empty_placeholder(person_name, final, db)

    logger.debug("Rebuilt %s: %s wanted, %s copied, %s held",
                 person_name, len(wanted), copied, final)
    return final


def _retrain(people: List[str]) -> None:
    """Retrain the given people. Runs on a worker thread."""
    from backend.core.face_clustering import AUTO_UNKNOWN_NAME
    from backend.core.face_recognition import get_face_manager
    from backend.core.gallery import count_images, person_dir

    manager = get_face_manager()
    for person in people:
        try:
            # Skip placeholders that were emptied and retired during reassignment
            if AUTO_UNKNOWN_NAME.match(person or "") and (
                not person_dir(person).exists() or count_images(person) == 0
            ):
                logger.info("Skipping retrain for retired placeholder '%s'", person)
                continue
            result = manager.train_person(person)
            logger.info("Retrained '%s' after reassignment: %s", person, result)
        except Exception as e:
            logger.error("Retraining '%s' failed: %s", person, e)


def retrain_later(people: List[str]) -> None:
    """
    Retrain in the background, because re-encoding several hundred images takes
    a minute or two and the caller is a click. The records are already correct;
    this only catches the recogniser up.
    """
    if people:
        threading.Thread(target=_retrain, args=(list(people),), daemon=True).start()


def confirm_person(db, name: str):
    """
    The row for a person somebody has named, created or confirmed as needed.

    None for a placeholder: "Unknown" and unknownN say nobody has been named.
    """
    from backend.core.face_clustering import _is_unnamed
    from backend.database.models import Person

    if _is_unnamed(name):
        return None

    person = db.query(Person).filter(Person.name == name).first()
    if person is None:
        person = Person(name=name, origin="user", confirmed_at=datetime.utcnow())
        db.add(person)
        db.flush()
        logger.info("Recorded person '%s'", name)
    elif not person.is_confirmed:
        person.confirmed_at = datetime.utcnow()
        db.flush()
    return person


def settle_clusters(db, cluster_ids) -> List[int]:
    """
    Make clusters agree with the detections they still hold, after some left.

    Counts, the centroid and the picture shown all come from the remaining
    faces; a cluster with none left is deleted. Returns the ids that are gone.
    """
    import numpy as np

    from backend.core.face_clustering import FaceClusteringService
    from backend.database.models import FaceCluster, FaceDetectionEvent

    service = FaceClusteringService()
    deleted = []

    # Before anything is counted: this application's sessions do not autoflush,
    # so moves made on loaded rows are otherwise invisible to these queries.
    db.flush()

    for cluster_id in cluster_ids:
        cluster = service.get_cluster_by_id(db, cluster_id)
        if cluster is None:
            # Already gone: retiring an emptied placeholder takes its cluster.
            deleted.append(cluster_id)
            continue

        faces = db.query(
            FaceDetectionEvent.face_encoding, FaceDetectionEvent.snapshot_path,
        ).filter(FaceDetectionEvent.cluster_id == cluster_id).all()

        if not faces:
            # A query rather than db.delete(), which also clears cluster_id on
            # faces it believes are in the cluster, including any just moved.
            db.query(FaceCluster).filter(FaceCluster.id == cluster_id).delete(
                synchronize_session=False)
            deleted.append(cluster_id)
            logger.info("Deleted cluster %s: its last face was moved", cluster_id)
            continue

        cluster.face_count = len(faces)
        # The picture shown may be of somebody who just left.
        cluster.representative_snapshot_path = next(
            (snapshot for _, snapshot in faces if snapshot), None)
        encoded = [(service.decode_face_encoding(encoding), snapshot)
                   for encoding, snapshot in faces if encoding]
        if encoded:
            centroid = np.mean([encoding for encoding, _ in encoded], axis=0)
            cluster.representative_encoding = service.encode_face_encoding(centroid)
            pictured = [pair for pair in encoded if pair[1]]
            if pictured:
                cluster.representative_snapshot_path = min(
                    pictured,
                    key=lambda pair: service.compute_face_distance(centroid, pair[0]),
                )[1]

    db.commit()
    return deleted


def reassign(db, face_ids: List[int], target_name: str,
             dry_run: bool = True, retrain: bool = True) -> ReassignmentPlan:
    """
    Move detections to a person, and move their training data with them.

    Args:
        db: database session
        face_ids: detections to move
        target_name: the person they belong to, or "Unknown" for nobody
        dry_run: report what would happen and change nothing
        retrain: retrain affected people in the background afterwards
    """
    from backend.core.gallery import count_images
    from backend.core.person_names import clean_person_name, resolve_person_name
    from backend.database.models import FaceDetectionEvent

    plan = ReassignmentPlan(target=clean_person_name(target_name), dry_run=dry_run)
    if not plan.target:
        plan.notes.append("no target person given")
        return plan

    rows = db.query(FaceDetectionEvent).filter(
        FaceDetectionEvent.id.in_(face_ids)).all()
    if not rows:
        plan.notes.append("no matching detections")
        return plan

    target = plan.target = resolve_person_name(db, target_name)

    # Everyone losing detections, plus the one gaining them. Both sides need
    # rebuilding: a cluster can hold two people, and separating them must leave
    # both correct rather than only the one being named.
    affected = {r.person_name for r in rows if r.person_name and r.person_name != "Unknown"}
    if target != "Unknown":
        affected.add(target)
    plan.people_affected = sorted(affected)
    plan.detections_moved = len(rows)
    plan.gallery_before = {p: count_images(p) for p in plan.people_affected}

    if dry_run:
        # Predict each gallery by counting what would remain or arrive.
        moving = {r.id for r in rows}
        for person in plan.people_affected:
            if person == target:
                keeps = db.query(FaceDetectionEvent).filter(
                    FaceDetectionEvent.person_name == person,
                    FaceDetectionEvent.snapshot_path.isnot(None)).count()
                arriving = sum(1 for r in rows if r.snapshot_path)
                plan.gallery_after[person] = keeps + arriving
            else:
                remaining = db.query(FaceDetectionEvent).filter(
                    FaceDetectionEvent.person_name == person,
                    FaceDetectionEvent.snapshot_path.isnot(None),
                    ~FaceDetectionEvent.id.in_(moving)).count()
                plan.gallery_after[person] = remaining
        plan.notes.append("uploaded/ galleries are never touched")
        return plan

    # Assigning detections to a name IS a person being created by a human, so it
    # is confirmed from the outset — which switches it off the keep-everything
    # retention rule.
    person_row = confirm_person(db, target)

    db.query(FaceDetectionEvent).filter(
        FaceDetectionEvent.id.in_(face_ids)
    ).update(
        {
            "person_name": target,
            "person_id": person_row.id if person_row else None,
            # Cleared deliberately: this detection is no longer evidence about
            # whatever group it was in. Clustering will place it again on its
            # own merits, and can no longer rename it — a placeholder may not
            # overwrite a name a person chose.
            "cluster_id": None,
            # Whatever was confirmed about it was about where it used to be.
            "confirmed_at": None,
        },
        synchronize_session=False,
    )
    db.commit()

    for person in plan.people_affected:
        try:
            plan.gallery_after[person] = rebuild_gallery(person, db, dry_run=False)
        except OSError:
            # The move is committed. Raising would report it as failed and stop
            # the caller settling the cluster the faces left.
            logger.exception("Could not update the photos of '%s'", person)
            plan.gallery_after[person] = plan.gallery_before[person]
            plan.failed.append(person)

    plan.dry_run = False
    logger.info("Reassigned %s detection(s) to '%s'; rebuilt %s",
                plan.detections_moved, target, ", ".join(plan.people_affected))

    if retrain:
        retrain_later([p for p in plan.people_affected if p not in plan.failed])
        plan.notes.append("retraining both sides in the background")

    return plan


def find_lost_people(db) -> List[dict]:
    """
    People named on detections who have nothing on the People page to show.

    The cluster window used to rename detections without creating the person.
    The names survived, so everything else can be rebuilt from them. Reads only.
    """
    from collections import defaultdict
    from pathlib import Path

    from backend.core.face_clustering import _is_unnamed, _resolve_snapshot_path
    from backend.core.gallery import count_images, person_dir
    from backend.core.person_names import known_names, resolve_person_name
    from backend.database.models import FaceDetectionEvent

    named = defaultdict(list)
    for name, snapshot in db.query(
            FaceDetectionEvent.person_name, FaceDetectionEvent.snapshot_path):
        if not _is_unnamed(name):
            named[name].append(snapshot)

    lost = []
    known = known_names(db)
    for name in sorted(named):
        stored = resolve_person_name(db, name, known)
        if _is_unnamed(stored):
            logger.warning("Detections named %r cannot be given a profile", name)
            continue
        # Faces under another spelling of a listed person are not in their profile.
        if stored == name and count_images(stored):
            continue
        sources = (_resolve_snapshot_path(s) for s in named[name])
        photos = sum(1 for source in sources if source and Path(source).exists())
        # An empty profile that is already listed is only worth restoring when
        # there are photos to put in it.
        if photos or not person_dir(stored).is_dir():
            lost.append({"name": name, "detections": len(named[name]),
                         "photos": photos})
    return lost


def restore_people(db, names: List[str]) -> List[str]:
    """Rebuild the chosen lost people from their detections, and train them."""
    from backend.core.face_clustering import AUTO_UNKNOWN_NAME
    from backend.core.gallery import detected_dir, images_in
    from backend.core.paths import paths
    from backend.core.person_names import resolve_person_name
    from backend.database.models import FaceDetectionEvent

    restored, left = [], set()
    for name in names:
        stored = resolve_person_name(db, name)
        theirs = db.query(FaceDetectionEvent).filter(
            FaceDetectionEvent.person_name == name)
        left.update(cluster_id for (cluster_id,) in theirs.with_entities(
            FaceDetectionEvent.cluster_id).distinct() if cluster_id)
        theirs.update(
            {"person_name": stored, "person_id": confirm_person(db, stored).id,
             "cluster_id": None, "confirmed_at": None},
            synchronize_session=False)
        restored.append(stored)
    settle_clusters(db, left)

    for name in restored:
        rebuild_gallery(name, db, dry_run=False)

    # The groups they were taken from kept their pictures, and were trained on
    # them, so those have to be put right too.
    retrain = list(restored)
    if paths.faces_dir.is_dir():
        for folder in sorted(paths.faces_dir.iterdir()):
            if not folder.is_dir() or not AUTO_UNKNOWN_NAME.match(folder.name):
                continue
            # Compared by name: as many can arrive as leave.
            before = {image.name for image in images_in(detected_dir(folder.name))}
            rebuild_gallery(folder.name, db, dry_run=False)
            if {image.name for image in images_in(detected_dir(folder.name))} != before:
                retrain.append(folder.name)

    retrain_later(retrain)
    logger.info("Restored %s from their detections", ", ".join(restored))
    return restored


@dataclass
class RetirementPlan:
    person: str = ""
    detections: int = 0
    detected_images: int = 0
    uploaded_images: int = 0
    encodings: int = 0
    clusters: List[int] = field(default_factory=list)
    refused: Optional[str] = None
    dry_run: bool = True

    def describe(self) -> str:
        if self.refused:
            return f"Refusing to retire '{self.person}': {self.refused}"
        verb = "Would retire" if self.dry_run else "Retired"
        return (
            f"{verb} '{self.person}'\n"
            f"  detections    {self.detections}\n"
            f"  detected/     {self.detected_images} image(s)\n"
            f"  uploaded/     {self.uploaded_images} image(s)\n"
            f"  encodings     {self.encodings}\n"
            f"  clusters      {self.clusters or 'none'}"
        )


def retire_person(db, person_name: str, dry_run: bool = True,
                  force: bool = False) -> RetirementPlan:
    """
    Remove a placeholder identity whose faces now belong to real people.

    An auto-named cluster that has been fully reassigned leaves an empty
    identity behind: no detections, but a gallery and a set of encodings that
    the recogniser still matches against. That is a smaller version of the
    problem reassignment exists to fix — a face competing with itself under two
    names — so the identity has to go, not just its detections.

    Refuses by default when the person still has detections, or holds uploaded
    photographs. Detections mean they are still somebody; uploaded photographs
    mean a person deliberately put them there, and deleting those is not a
    cleanup, it is data loss. `force` overrides, for a caller that has asked.
    """
    from backend.core.gallery import detected_dir, person_dir, uploaded_dir, images_in
    from backend.core.face_recognition import get_face_manager
    from backend.database.models import FaceCluster, FaceDetectionEvent, Person

    plan = RetirementPlan(person=person_name, dry_run=dry_run)

    plan.detections = db.query(FaceDetectionEvent).filter(
        FaceDetectionEvent.person_name == person_name).count()
    plan.detected_images = len(images_in(detected_dir(person_name)))
    plan.uploaded_images = len(images_in(uploaded_dir(person_name)))
    plan.clusters = [c.id for c in db.query(FaceCluster).filter(
        FaceCluster.label == person_name).all()]

    manager = get_face_manager()
    names = list(getattr(manager, "known_face_names", []) or [])
    plan.encodings = names.count(person_name)

    if plan.detections and not force:
        plan.refused = (f"{plan.detections} detection(s) still carry this name — "
                        f"reassign them first")
        return plan
    if plan.uploaded_images and not force:
        plan.refused = (f"{plan.uploaded_images} uploaded photograph(s) — somebody "
                        f"chose those, so removing them is not a cleanup")
        return plan

    if dry_run:
        return plan

    # Encodings first: while they are loaded, the recogniser can still match
    # this identity, and a training run could write them back out.
    if plan.encodings:
        with _training_lock():
            keep = [(e, n) for e, n in zip(manager.known_face_encodings,
                                           manager.known_face_names)
                    if n != person_name]
            manager.known_face_encodings = [e for e, _ in keep]
            manager.known_face_names = [n for _, n in keep]
            manager.save_encodings()

    root = person_dir(person_name)
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)

    for cluster_id in plan.clusters:
        db.query(FaceCluster).filter(FaceCluster.id == cluster_id).delete(
            synchronize_session=False)

    db.query(Person).filter(Person.name == person_name).delete(
        synchronize_session=False)
    db.commit()

    plan.dry_run = False
    logger.info("Retired '%s': %s encoding(s), %s image(s), %s cluster(s)",
                person_name, plan.encodings,
                plan.detected_images + plan.uploaded_images, len(plan.clusters))
    return plan


def _training_lock():
    """The face manager's lock, so encodings are not rewritten mid-edit."""
    from backend.core.face_recognition import _face_recognition_lock
    return _face_recognition_lock


def refresh_confirmed_people(db, retrain: bool = True) -> Dict[str, int]:
    """
    Keep confirmed people's training current, without clustering touching them.

    Clustering used to do this: it pulled in known faces, exported them, and
    retrained. That is also how it renamed three real people by majority vote,
    so confirmed people are now excluded from it entirely.

    Excluding them would otherwise break the refresh loop. The capture policy
    keeps taking one fresh likeness per person per camera per day precisely so a
    profile stays current as somebody's appearance drifts — and if nothing ever
    trains on those captures, the whole daily refresh is wasted effort.

    So the refresh happens here instead, from each person's OWN detections. No
    resemblance, no voting, no cross-person naming: a confirmed person's gallery
    is rebuilt from the detections that carry their name, and they are retrained
    only if that actually changed anything.
    """
    from backend.core.gallery import count_images
    from backend.database.models import Person

    changed: Dict[str, int] = {}
    confirmed = [p.name for p in db.query(Person).all() if p.is_confirmed and p.name]

    for person in confirmed:
        before = count_images(person)
        after = rebuild_gallery(person, db, dry_run=False)
        if after != before:
            changed[person] = after - before

    if changed and retrain:
        logger.info("Refreshing confirmed people after new detections: %s",
                    ", ".join(f"{k} {v:+d}" for k, v in changed.items()))
        retrain_later(list(changed))

    return changed
