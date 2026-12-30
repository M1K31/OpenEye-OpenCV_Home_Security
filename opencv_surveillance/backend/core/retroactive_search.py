# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""
Look for people who are now known among faces seen before they were.

Only faces that nobody has named and that belong to no cluster are searched. A
name somebody chose stays, and a clustered face is reviewed with its cluster.
"""

import logging
from collections import Counter
from datetime import timedelta
from typing import Dict, Optional

import numpy as np

from backend.core.timeutil import utcnow
from backend.database.models import FaceDetectionEvent, Person

logger = logging.getLogger(__name__)


def name_past_faces(db, face_manager, *, hours_back: int, max_events: int,
                    tolerance: float, person_name: Optional[str] = None,
                    wait: bool = False) -> Dict:
    """
    Name past unknown faces after the nearest trained person within tolerance.

    With person_name, only faces nearest that person are named.

    A clustering run gives names to the same faces, so the two never overlap. If
    one is going, wait for it or raise ClusteringBusy.
    """
    from backend.core.face_clustering import clustering_run

    with clustering_run(wait):
        return _name_past_faces(db, face_manager, hours_back, max_events,
                                tolerance, person_name)


def _name_past_faces(db, face_manager, hours_back, max_events, tolerance, person_name) -> Dict:
    from backend.core.face_clustering import FaceClusteringService

    decode = FaceClusteringService().decode_face_encoding
    encodings, names = face_manager.saved_faces()
    if not encodings:
        return {"events_searched": 0, "events_updated": 0, "new_identifications": {},
                "errors": 0, "message": "No known faces to search for"}
    known = np.array(encodings)
    person_ids = {name: id for id, name in db.query(Person.id, Person.name)}

    faces = db.query(FaceDetectionEvent).filter(
        FaceDetectionEvent.detected_at >= utcnow() - timedelta(hours=hours_back),
        FaceDetectionEvent.face_encoding.isnot(None),
        FaceDetectionEvent.person_name == "Unknown",
        FaceDetectionEvent.cluster_id.is_(None),
    ).order_by(FaceDetectionEvent.detected_at.desc()).limit(max_events).all()

    found = Counter()
    errors = 0
    for face in faces:
        try:
            distances = np.linalg.norm(known - decode(face.face_encoding), axis=1)
        except ValueError as e:
            errors += 1
            logger.warning("Could not read the encoding of face %s: %s", face.id, e)
            continue
        nearest = int(np.argmin(distances))
        name = names[nearest]
        if distances[nearest] > tolerance or person_name not in (None, name):
            continue
        face.person_name = name
        face.person_id = person_ids.get(name)
        face.confidence = float(1 - distances[nearest])
        found[name] += 1
    db.commit()

    return {
        "events_searched": len(faces),
        "events_updated": sum(found.values()),
        "new_identifications": dict(found),
        "errors": errors,
    }
