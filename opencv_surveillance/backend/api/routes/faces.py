# Copyright (c) 2025 Mikel Smart
# This file is part of OpenEye-OpenCV_Home_Security
"""
Face Recognition Management API Routes
Provides endpoints for managing people and training face recognition
"""

from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Depends, BackgroundTasks
from fastapi.responses import JSONResponse
from typing import List
import os
import logging
from datetime import datetime, timedelta
from sqlalchemy.orm import Session

from backend.api.schemas import face as face_schema
from backend.api.schemas.pagination import PaginatedResponse
from backend.core.face_recognition import get_face_manager, is_training_in_progress
from backend.core.gallery import count_images, iter_images, uploaded_dir
from backend.core.paths import paths
from backend.core.camera_manager import manager as camera_manager
from backend.core.live_frame import get_live_frame
from backend.core.auth import get_current_active_user, require_user, require_admin
from backend.api.schemas import user as user_schema
from backend.core.person_names import clean_person_name, resolve_person_name
from backend.core.person_reassignment import (
    confirm_person,
    find_lost_people,
    restore_people,
)
from backend.database.session import get_db

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/faces/people", response_model=PaginatedResponse[face_schema.Person])
def list_people(current_user: user_schema.User = Depends(
        get_current_active_user)):
    """
    Get list of all people in the face recognition system

    **Authentication Required**: Any authenticated user

    Returns:
        PaginatedResponse with people data and pagination metadata
    """
    try:
        face_manager = get_face_manager()
        people_data = face_manager.list_people()
        total = len(people_data)

        # Convert dictionaries to Person model instances for Pydantic v2 validation
        people = [
            face_schema.Person(**person_dict)
            for person_dict in people_data
        ]

        # page_size must be >= 1 per PaginationMetadata schema
        page_size = total if total > 0 else 50  # Default to 50 for empty lists

        return {
            "data": people,
            "pagination": {
                "total": total,
                "filtered": total,
                "page": 1,
                "page_size": page_size,
                "total_pages": 1,  # Always at least 1 page (may be empty)
                "has_more": False
            }
        }
    except Exception as e:
        logger.error(f"Error listing people: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/faces/people",
             response_model=face_schema.Person,
             status_code=201)
def add_person(
    person: face_schema.PersonCreate,
    current_user: user_schema.User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """
    Add a new person to the face recognition system

    **Authentication Required**: Admin or User role
    """
    try:
        face_manager = get_face_manager()

        # Validate person name
        if not person.name or not person.name.strip():
            raise HTTPException(
                status_code=400,
                detail="Person name cannot be empty")

        clean_name = resolve_person_name(db, person.name)

        if not clean_name:
            raise HTTPException(status_code=400, detail="Invalid person name")

        # Check if person folder already exists
        person_path = paths.faces_dir / clean_name
        
        # If person folder exists, handle merge/overwrite options
        if os.path.exists(person_path) and os.path.isdir(person_path):
            if not person.overwrite_if_exists:
                # The folder can predate the record of who it belongs to.
                confirm_person(db, clean_name)
                db.commit()
            # Handle overwrite option
            if person.overwrite_if_exists:
                import shutil
                shutil.rmtree(person_path)
                logger.info(f"Overwrote existing person folder: {clean_name}")
                # Continue to create new folder below
            # Handle merge option (just return existing person)
            elif person.merge_if_exists:
                # Count existing photos and get preview
                photo_files = [
                    # Relative to the person folder, so a sorted gallery
                    # yields 'detected/x.jpg' and a legacy flat one still
                    # yields 'x.jpg' — both resolve under /faces/<name>/.
                    str(image.relative_to(person_path))
                    for image in iter_images(clean_name)
                ]
                photo_count = len(photo_files)
                
                # Get preview photo URL
                preview_photo_url = None
                if photo_files:
                    photo_files.sort()
                    preview_photo_url = f"/faces/{clean_name}/{photo_files[0]}"
                
                logger.info(f"Person '{clean_name}' folder already exists with {photo_count} photos - merging")
                
                return face_schema.Person(
                    name=clean_name,
                    photo_count=photo_count,
                    path=str(person_path),
                    preview_photo_url=preview_photo_url
                )
            # Default: return existing person info (don't error)
            else:
                # Count existing photos and get preview
                photo_files = [
                    # Relative to the person folder, so a sorted gallery
                    # yields 'detected/x.jpg' and a legacy flat one still
                    # yields 'x.jpg' — both resolve under /faces/<name>/.
                    str(image.relative_to(person_path))
                    for image in iter_images(clean_name)
                ]
                photo_count = len(photo_files)
                
                # Get preview photo URL
                preview_photo_url = None
                if photo_files:
                    photo_files.sort()
                    preview_photo_url = f"/faces/{clean_name}/{photo_files[0]}"
                
                logger.info(f"Person '{clean_name}' folder already exists with {photo_count} photos - returning existing person")
                
                return face_schema.Person(
                    name=clean_name,
                    photo_count=photo_count,
                    path=str(person_path),
                    preview_photo_url=preview_photo_url
                )
        
        # Add person (creates new folder)
        success = face_manager.add_person(clean_name)

        if not success:
            raise HTTPException(
                status_code=400, detail=f"Person '{clean_name}' already exists"
            )

        # Record the person, not just the folder.
        #
        # This endpoint used to create a directory and nothing else, so somebody
        # created here existed on disk and in no table — which is the exact
        # condition the Person model was added to end. Reassignment already
        # creates the row; this path, where a human deliberately names someone,
        # did not, so the two disagreed about who exists.
        #
        # origin='user' and a confirmation timestamp, for the same reason
        # reassignment sets them: a person created by hand is confirmed from the
        # outset, not a guess awaiting review.
        confirm_person(db, clean_name)
        db.commit()

        # Return person info (new person, no photos yet)
        return face_schema.Person(
            name=clean_name,
            photo_count=0,
            path=str(person_path),
            preview_photo_url=None)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error adding person: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/faces/lost-people", response_model=face_schema.LostPeople)
def list_lost_people(
    db: Session = Depends(get_db),
    current_user: user_schema.User = Depends(get_current_active_user),
):
    """
    People named on detections who are missing from the People page.

    Changes nothing. Restoring them is a separate request that names each one.
    """
    return {"people": find_lost_people(db)}


@router.post("/faces/lost-people/restore", response_model=face_schema.RestoredPeople)
def restore_lost_people(
    request: face_schema.RestorePeopleRequest,
    db: Session = Depends(get_db),
    current_user: user_schema.User = Depends(require_user),
):
    """
    Rebuild the chosen people from the detections that carry their names.

    **Authentication Required**: Admin or User role
    """
    lost = {person["name"] for person in find_lost_people(db)}
    unexpected = sorted(set(request.names) - lost)
    if unexpected:
        raise HTTPException(
            status_code=400,
            detail=f"Not missing, so nothing to restore: {', '.join(unexpected)}")

    return {"restored": restore_people(db, sorted(set(request.names)))}


@router.get("/faces/people/{person_name}", response_model=face_schema.Person)
def get_person(
        person_name: str,
        current_user: user_schema.User = Depends(get_current_active_user)):
    """
    Get details for a specific person

    **Authentication Required**: Any authenticated user
    """
    try:
        face_manager = get_face_manager()
        person_path = paths.faces_dir / person_name

        # Check if person exists
        if not os.path.exists(person_path):
            raise HTTPException(
                status_code=404, detail=f"Person '{person_name}' not found"
            )

        # Count photos and get preview
        photo_count = 0
        preview_photo_url = None
        if os.path.isdir(person_path):
            # Relative to the person folder, so a sorted gallery yields
            # "detected/x.jpg" and a legacy flat one still yields "x.jpg" —
            # both resolve under /faces/<name>/.
            photo_files = sorted(
                str(image.relative_to(person_path))
                for image in iter_images(person_name)
            )
            photo_count = len(photo_files)

            # Get preview photo URL
            if photo_files:
                preview_photo_url = f"/faces/{person_name}/{photo_files[0]}"

        return face_schema.Person(
            name=person_name,
            photo_count=photo_count,
            path=str(person_path),
            preview_photo_url=preview_photo_url
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting person: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/faces/people/{person_name}", response_model=face_schema.Person)
def update_person(
    person_name: str,
    new_person: face_schema.PersonUpdate,
    current_user: user_schema.User = Depends(require_user),
):
    """
    Update a person's information (rename)

    **Authentication Required**: Admin or User role
    """
    try:
        face_manager = get_face_manager()
        old_path = os.path.join(face_manager.faces_folder, person_name)

        # Check if person exists
        if not os.path.exists(old_path):
            raise HTTPException(
                status_code=404, detail=f"Person '{person_name}' not found"
            )

        # Validate new name
        if not new_person.name or not new_person.name.strip():
            raise HTTPException(
                status_code=400, detail="New person name cannot be empty"
            )

        # Sanitize new name
        clean_name = clean_person_name(new_person.name)

        if not clean_name:
            raise HTTPException(
                status_code=400,
                detail="Invalid new person name")

        # Check if new name already exists
        new_path = os.path.join(face_manager.faces_folder, clean_name)
        if os.path.exists(new_path) and clean_name != person_name:
            raise HTTPException(
                status_code=400, detail=f"Person '{clean_name}' already exists"
            )

        # Rename the directory
        if clean_name != person_name:
            os.rename(old_path, new_path)
            logger.info(f"Renamed person '{person_name}' to '{clean_name}'")

        # Count photos and get preview
        photo_files = [
            f
            for f in os.listdir(new_path)
            if f.lower().endswith((".jpg", ".jpeg", ".png"))
        ]
        photo_count = len(photo_files)
        
        # Get preview photo URL
        preview_photo_url = None
        if photo_files:
            photo_files.sort()
            preview_photo_url = f"/faces/{clean_name}/{photo_files[0]}"

        return face_schema.Person(
            name=clean_name,
            photo_count=photo_count,
            path=str(new_path),
            preview_photo_url=preview_photo_url
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating person: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/faces/people/{person_name}",
               response_model=face_schema.DeleteResponse)
def delete_person(
    person_name: str,
    db: Session = Depends(get_db),
    current_user: user_schema.User = Depends(require_admin),
):
    """
    Delete a person, their photos, and the database rows that referenced them.

    The database half of this was missing. delete_person removed the person's
    directory from disk and nothing else, so every face_detection_events row for
    that person survived — still carrying snapshot_path values pointing at images
    that had just been deleted. Any view listing detections kept rendering them,
    and the browser collected a 404 for each one. Measured on this install before
    the fix: 19 orphaned rows across six deleted people, every snapshot missing.

    Deleting the rows rather than blanking the name is deliberate. Their images
    are gone, so the records cannot be reviewed, re-clustered or corrected — they
    are not history any more, just broken references. Someone removing a wrongly
    grouped "unknown" person is asking for it to go away, not to linger as
    unviewable entries.

    **Authentication Required**: Admin role only
    """
    try:
        face_manager = get_face_manager()
        success = face_manager.delete_person(person_name)

        if not success:
            raise HTTPException(
                status_code=404, detail=f"Person '{person_name}' not found"
            )

        # Anything still pointing at the now-deleted person.
        #
        # Note the exact match: values like "Unknown" are the placeholder for a
        # face that was seen but not recognised, not a person anyone deleted, and
        # must survive untouched.
        detections_removed = (
            db.query(models.FaceDetectionEvent)
            .filter(models.FaceDetectionEvent.person_name == person_name)
            .delete(synchronize_session=False)
        )

        clusters_cleared = (
            db.query(models.FaceCluster)
            .filter(models.FaceCluster.label == person_name)
            .delete(synchronize_session=False)
        )

        # Automations are NOT deleted. A rule is a thing the user built on
        # purpose, and silently removing it because a face was deleted would be a
        # surprise; report it instead so they can decide.
        affected_rules = (
            db.query(models.AutomationRule)
            .filter(models.AutomationRule.person_name == person_name)
            .count()
        )

        db.commit()

        logger.info(
            "Deleted person '%s': %s detection(s), %s cluster(s) removed; "
            "%s automation rule(s) still reference this name",
            person_name, detections_removed, clusters_cleared, affected_rules)

        message = (
            f"Person '{person_name}' deleted, along with {detections_removed} "
            f"detection(s) and {clusters_cleared} cluster(s)."
        )
        if affected_rules:
            message += (
                f" {affected_rules} automation rule(s) still target this name and "
                f"were left in place — review them."
            )

        return face_schema.DeleteResponse(success=True, message=message)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting person: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/faces/people/{person_name}/photos",
            response_model=List[face_schema.PhotoInfo])
def list_person_photos(
        person_name: str,
        current_user: user_schema.User = Depends(get_current_active_user)):
    """
    List all photos for a specific person

    **Authentication Required**: Any authenticated user
    """
    try:
        face_manager = get_face_manager()
        person_path = paths.faces_dir / person_name

        # Check if person exists
        if not os.path.exists(person_path):
            raise HTTPException(
                status_code=404, detail=f"Person '{person_name}' not found"
            )

        # Get all photos
        photos = []
        if os.path.isdir(person_path):
            for image in iter_images(person_name):
                file_stats = image.stat()
                photos.append(
                    face_schema.PhotoInfo(
                        # Relative, so detected/ and uploaded/ are visible in
                        # the listing and the URL still resolves.
                        filename=str(image.relative_to(person_path)),
                        path=str(image),
                        size_bytes=file_stats.st_size,
                        uploaded_at=datetime.fromtimestamp(file_stats.st_mtime),
                    ))

        # Sort by upload date (newest first)
        photos.sort(key=lambda x: x.uploaded_at, reverse=True)

        return photos

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing photos: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _safe_upload_path(person_path, filename: str) -> str:
    """
    Where an uploaded photograph is allowed to be written.

    Refuses rather than rewrites: a caller who sent "../../x.jpg" gets a 400,
    not a file quietly stored somewhere else under a name they did not pick.
    """
    from backend.utils.safe_paths import UnsafePathError, safe_child

    try:
        return str(safe_child(person_path, filename, what="filename"))
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/faces/people/{person_name}/photos",
             response_model=face_schema.ValidatedUploadResponse)
async def upload_photos(
    person_name: str,
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
    # Defaults to TRUE. Uploading photographs of somebody is a request for the
    # system to recognise them; a copy sitting untrained in a folder is not what
    # anyone was asking for.
    #
    # It defaulted to False, and the Faces page did not send it, so uploads there
    # never trained. That is the entire reason a "Train Model" button existed:
    # a step the user had to know to take, with nothing saying so, and which
    # retrained every person in the system to add three photographs of one.
    #
    # Pass auto_train=false explicitly to upload without training — useful when
    # adding photographs in several batches.
    auto_train: bool = Form(True),
    skip_validation: bool = Form(False),
    current_user: user_schema.User = Depends(require_user),
):
    """
    Upload one or more photos for a person with face validation.

    Each photo is checked for face presence before saving:
    - **existing_match**: Face matches the target person (good)
    - **cross_match**: Face matches a *different* known person (warning)
    - **new_face**: Face found but no match in database (OK for new person)
    - **no_face**: No face detected — photo is rejected

    **Parameters:**
    - **auto_train**: Train this person after the upload. Defaults to true;
      pass false to add photographs without training yet.
    - **skip_validation**: If true, save all photos without face checks

    **Authentication Required**: Admin or User role
    """
    try:
        face_manager = get_face_manager()
        # Uploads go to uploaded/, and nothing automatic may ever delete them.
        #
        # This is the half of the split that matters. Rebuilding a person's
        # gallery from their detections is the only reliable way to move
        # training data when detections are reassigned — gallery filenames
        # cannot be traced back to the detections they came from — but a blind
        # rebuild would destroy exactly these: the photographs somebody chose,
        # which are usually far better than a 144x144 camera crop.
        from backend.core.gallery import ensure_layout, uploaded_dir as _uploaded
        ensure_layout(person_name)
        person_path = _uploaded(person_name)

        if not os.path.exists(person_path):
            raise HTTPException(
                status_code=404, detail=f"Person '{person_name}' not found"
            )

        photo_results = []
        warnings = []
        uploaded_count = 0
        rejected_count = 0
        MAX_FILE_SIZE = 10 * 1024 * 1024
        MAX_TOTAL_SIZE = 100 * 1024 * 1024
        total_size = 0

        for file in files:
            if not file.filename.lower().endswith((".jpg", ".jpeg", ".png")):
                photo_results.append(face_schema.PhotoValidationResult(
                    filename=file.filename, has_face=False,
                    match_result="invalid_format",
                    warning="Invalid file type (must be .jpg, .jpeg, or .png)",
                ))
                rejected_count += 1
                continue

            content = await file.read()
            file_size = len(content)

            if file_size > MAX_FILE_SIZE:
                photo_results.append(face_schema.PhotoValidationResult(
                    filename=file.filename, has_face=False,
                    warning=f"File exceeds {MAX_FILE_SIZE // (1024*1024)}MB limit",
                ))
                rejected_count += 1
                continue

            total_size += file_size
            if total_size > MAX_TOTAL_SIZE:
                photo_results.append(face_schema.PhotoValidationResult(
                    filename=file.filename, has_face=False,
                    warning="Total upload size limit exceeded",
                ))
                rejected_count += 1
                break

            if not skip_validation:
                import asyncio
                import numpy as np
                import cv2
                from backend.core.face_recognition import _face_recognition_lock

                def _validate_and_match_photo(raw_bytes: bytes):
                    nparr = np.frombuffer(raw_bytes, np.uint8)
                    img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                    if img is None:
                        return ("invalid_image", 0, None, None)

                    rgb_img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                    with _face_recognition_lock:
                        try:
                            import face_recognition as fr
                            locs = fr.face_locations(rgb_img)
                        except Exception as e:
                            logger.error(f"Face detection failed for {file.filename}: {e}")
                            locs = []

                        if not locs:
                            return ("no_face", 0, None, None)

                        m_result = "new_face"
                        m_person = None
                        m_conf = None
                        try:
                            encs = fr.face_encodings(rgb_img, locs)
                            if encs and face_manager.known_face_encodings:
                                encoding = encs[0]
                                distances = fr.face_distance(
                                    face_manager.known_face_encodings, encoding
                                )
                                best_idx = int(np.argmin(distances))
                                best_distance = float(distances[best_idx])

                                if best_distance < face_manager.recognition_threshold:
                                    matched_name = face_manager.known_face_names[best_idx]
                                    m_conf = round(1.0 - best_distance, 4)
                                    if matched_name == person_name:
                                        m_result = "existing_match"
                                        m_person = matched_name
                                    else:
                                        m_result = "cross_match"
                                        m_person = matched_name
                        except Exception as e:
                            logger.error(f"Face matching failed for {file.filename}: {e}")

                        return (m_result, len(locs), m_person, m_conf)

                match_result, face_count, matched_person, match_confidence = (
                    await asyncio.to_thread(_validate_and_match_photo, content)
                )

                if match_result == "invalid_image":
                    photo_results.append(face_schema.PhotoValidationResult(
                        filename=file.filename, has_face=False,
                        match_result="invalid_image",
                        warning="Could not decode image",
                    ))
                    rejected_count += 1
                    continue

                if match_result == "no_face" or face_count == 0:
                    photo_results.append(face_schema.PhotoValidationResult(
                        filename=file.filename, has_face=False,
                        match_result="no_face",
                        warning="No face detected — photo was NOT saved",
                    ))
                    warnings.append(f"{file.filename}: No face detected")
                    rejected_count += 1
                    continue

                if match_result == "cross_match" and matched_person:
                    warnings.append(
                        f"{file.filename}: Face matches '{matched_person}' "
                        f"({match_confidence:.1%}), not '{person_name}'"
                    )

                # Save the photo (face was detected)
                #
                # file.filename is whatever the client sent in the multipart
                # body — os.path.join with "../../x.jpg" escapes the gallery,
                # and with an absolute path discards person_path completely.
                # The extension filter above constrains the suffix, not the
                # prefix, so it is no help here.
                file_path = _safe_upload_path(person_path, file.filename)
                if os.path.exists(file_path):
                    name, ext = os.path.splitext(os.path.basename(file.filename))
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    file_path = _safe_upload_path(
                        person_path, f"{name}_{timestamp}{ext}"
                    )

                with open(file_path, "wb") as f:
                    f.write(content)

                uploaded_count += 1
                photo_results.append(face_schema.PhotoValidationResult(
                    filename=file.filename, has_face=True,
                    face_count=face_count, match_result=match_result,
                    matched_person=matched_person,
                    match_confidence=match_confidence, saved=True,
                ))
                logger.info(
                    f"Uploaded {os.path.basename(file_path)} for {person_name} "
                    f"({match_result}, {file_size} bytes)"
                )
            else:
                # Skip validation — save directly. The filename is still
                # untrusted; skip_validation refers to face detection, not to
                # where the file is allowed to land.
                file_path = _safe_upload_path(person_path, file.filename)
                if os.path.exists(file_path):
                    name, ext = os.path.splitext(os.path.basename(file.filename))
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    file_path = _safe_upload_path(
                        person_path, f"{name}_{timestamp}{ext}"
                    )

                with open(file_path, "wb") as f:
                    f.write(content)

                uploaded_count += 1
                photo_results.append(face_schema.PhotoValidationResult(
                    filename=file.filename, has_face=True, saved=True,
                    warning="Validation skipped",
                ))

        if uploaded_count == 0 and rejected_count == 0:
            raise HTTPException(
                status_code=400,
                detail="No valid image files uploaded (must be .jpg, .jpeg, or .png)",
            )

        msg = f"Uploaded {uploaded_count}, rejected {rejected_count} photo(s)"

        if auto_train and uploaded_count > 0:
            # This person only. A full retrain re-encodes every photograph of
            # everybody to learn three new faces, and answers with stale results
            # until it finishes.
            background_tasks.add_task(face_manager.train_person, person_name)
            msg += f" — learning {person_name}'s face in the background"

        return face_schema.ValidatedUploadResponse(
            uploaded_count=uploaded_count,
            rejected_count=rejected_count,
            person_name=person_name,
            message=msg,
            photo_results=photo_results,
            warnings=warnings,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error uploading photos: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete(
    "/faces/people/{person_name}/photos/{filename}",
    response_model=face_schema.DeleteResponse,
)
def delete_person_photo(
    person_name: str,
    filename: str,
    current_user: user_schema.User = Depends(require_user),
):
    """
    Delete a specific photo for a person

    **Authentication Required**: Admin or User role
    """
    try:
        face_manager = get_face_manager()
        person_path = paths.faces_dir / person_name

        # Check if person exists
        if not os.path.exists(person_path):
            raise HTTPException(
                status_code=404, detail=f"Person '{person_name}' not found"
            )

        # Validate filename (prevent directory traversal)
        if ".." in filename or "/" in filename or "\\" in filename:
            raise HTTPException(status_code=400, detail="Invalid filename")

        # Check if file exists
        file_path = os.path.join(person_path, filename)
        if not os.path.exists(file_path):
            raise HTTPException(
                status_code=404,
                detail=f"Photo '{filename}' not found")

        # Validate file type
        if not filename.lower().endswith((".jpg", ".jpeg", ".png")):
            raise HTTPException(status_code=400, detail="Invalid file type")

        # Delete the file
        os.remove(file_path)
        logger.info(f"Deleted photo: {filename} for person: {person_name}")

        return face_schema.DeleteResponse(
            success=True, message=f"Photo '{filename}' deleted successfully"
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting photo: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/faces/training-status")
def get_training_status(
    current_user: user_schema.User = Depends(get_current_active_user),
):
    """
    Check if face recognition training is currently in progress.

    Used by the UI to display a warning that face detections may be skipped
    during training to prevent crashes.

    **Authentication Required**: Any authenticated user

    Returns:
        Object with training_in_progress boolean and warning message
    """
    training = is_training_in_progress()
    return {
        "training_in_progress": training,
        "message": "Face recognition training in progress. Live face detection is temporarily paused to prevent system crashes. Detections will resume automatically when training completes." if training else None
    }


@router.post("/faces/repair-encodings")
def repair_face_encodings(
    db: Session = Depends(get_db),
    current_user: user_schema.User = Depends(require_user),
):
    """
    Retrain any identified person the system currently cannot recognise.

    The same repair runs automatically on startup; this endpoint exists so a
    user who notices a profile showing photos but no matches can force it
    without restarting the service.

    A person ends up in this state when their gallery photos never produced
    encodings, or when they exist only as detections attributed to them with no
    gallery at all. Both are repaired: the first by retraining, the second by
    enrolling their detections first. People who already have encodings are
    skipped, so calling this repeatedly is harmless.

    **Authentication Required**: Admin or User role
    """
    try:
        from backend.core.face_enrolment import repair_people_missing_encodings

        summary = repair_people_missing_encodings(db)
        repaired = summary["repaired"]
        return {
            "success": True,
            "message": (
                f"Repaired {len(repaired)} person(s)" if repaired
                else "No people needed repair"
            ),
            **summary,
        }
    except Exception as e:
        logger.error(f"Face encoding repair failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/faces/train", response_model=face_schema.TrainingResponse)
def train_face_recognition(
    request: face_schema.TrainingRequest = None,
    current_user: user_schema.User = Depends(require_admin),
):
    """
    Train the face recognition model with current photos

    **Authentication Required**: Admin role only
    **Note**: Training can take several minutes depending on the number of photos.
    During training, live face detection is temporarily paused to prevent crashes.
    """
    try:
        face_manager = get_face_manager()

        logger.info("Starting face recognition training...")
        result = face_manager.train_face_recognition()

        return face_schema.TrainingResponse(
            total_people=result["total_people"],
            total_encodings=result["total_encodings"],
            training_time=result["training_time"],
            success=True,
            message=f"Training completed: {result['total_encodings']} encodings for {result['total_people']} people",
        )

    except Exception as e:
        logger.error(f"Error training model: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/faces/people/{person_name}/train")
def train_person(
    person_name: str,
    current_user: user_schema.User = Depends(require_user),
):
    """
    Train face recognition for a specific person only.

    This is more efficient than full training when adding photos to a single person.

    **Authentication Required**: Admin or User role

    **Path Parameters:**
    - **person_name**: Name of the person to train

    **Returns:**
    - Training statistics for this person
    """
    try:
        face_manager = get_face_manager()

        logger.info(f"Starting selective training for person: {person_name}")
        result = face_manager.train_person(person_name)

        if not result.get("success", False):
            raise HTTPException(
                status_code=404,
                detail=result.get("message", f"Failed to train '{person_name}'")
            )

        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error training person {person_name}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/faces/statistics", response_model=face_schema.FaceStatistics)
def get_face_statistics(
    current_user: user_schema.User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """
    Get face recognition statistics (cached for 2 minutes)

    **Authentication Required**: Any authenticated user
    **Performance**: Results are cached for 2 minutes
    """
    try:
        from backend.core.performance import timed_lru_cache
        from backend.database.models import FaceDetectionEvent
        from datetime import datetime, timedelta

        @timed_lru_cache(seconds=120, maxsize=4)
        def _get_cached_stats():
            face_manager = get_face_manager()
            manager_stats = face_manager.get_statistics()
            
            # Query database for accurate "today" counts
            today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
            recognitions_today = db.query(FaceDetectionEvent).filter(
                FaceDetectionEvent.detected_at >= today_start
            ).count()
            
            # Get last recognition from database
            last_event = db.query(FaceDetectionEvent).order_by(
                FaceDetectionEvent.detected_at.desc()
            ).first()
            last_recognition = last_event.detected_at.isoformat() if last_event else None
            
            return {
                "total_people": manager_stats.get("total_people", 0),
                "total_encodings": manager_stats.get("total_encodings", 0),
                "recognitions_today": recognitions_today,
                "last_recognition": last_recognition,
            }

        stats = _get_cached_stats()

        return face_schema.FaceStatistics(
            total_people=stats.get("total_people", 0),
            total_encodings=stats.get("total_encodings", 0),
            recognitions_today=stats.get("recognitions_today", 0),
            last_recognition=stats.get("last_recognition"),
        )

    except Exception as e:
        logger.error(f"Error getting statistics: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/faces/gallery")
def get_gallery_summary(
    current_user: user_schema.User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """
    How many likenesses each profile holds, and the limit they are held against.

    **Authentication Required**: Any authenticated user

    Exists because a gallery that stops growing is a decision, and a decision the
    user cannot see is indistinguishable from a failure. Recognition compares
    every detected face against every encoding on every frame, so the gallery is
    bounded: near-identical encodings are refused at training time, and a cap
    evicts the least distinctive if a profile still reaches it. Without somewhere
    to see that, "photos stopped increasing" reads as training being broken.

    Deliberately reports counts rather than the distance threshold that produces
    them. That threshold is a distance in a 128-dimensional embedding space; it
    has no intuitive meaning, and its failure modes are silent — too high quietly
    strips a gallery to a handful of encodings, too low disables the bound and
    the per-frame cost returns. The number of photos kept is the part a person
    can reason about.
    """
    try:
        from backend.core.face_recognition import (
            DUPLICATE_DISTANCE,
            MAX_ENCODINGS_PER_PERSON,
        )
        from backend.database.models import FaceCluster

        face_manager = get_face_manager()
        names = list(getattr(face_manager, "known_face_names", []) or [])

        counts = {}
        for name in names:
            counts[name] = counts.get(name, 0) + 1

        trained_at = {}
        try:
            for label, when in db.query(FaceCluster.label, FaceCluster.trained_at).all():
                if label:
                    trained_at[label] = when.isoformat() if when else None
        except Exception as e:
            # A missing trained_at column must not take the whole page down.
            logger.debug("Could not read cluster training times: %s", e)

        people = [
            {
                "name": name,
                "encodings": count,
                "at_cap": count >= MAX_ENCODINGS_PER_PERSON,
                "last_trained": trained_at.get(name),
            }
            for name, count in sorted(counts.items(), key=lambda kv: -kv[1])
        ]

        return {
            "people": people,
            "total_encodings": len(names),
            "max_per_person": MAX_ENCODINGS_PER_PERSON,
            "duplicate_distance": DUPLICATE_DISTANCE,
        }
    except Exception as e:
        logger.error(f"Error building gallery summary: {e}")
        raise HTTPException(status_code=500, detail="Could not read the gallery")


@router.get("/faces/settings", response_model=face_schema.FaceSettings)
def get_face_settings(
    current_user: user_schema.User = Depends(get_current_active_user),
):
    """
    Get current face recognition settings

    **Authentication Required**: Any authenticated user
    """
    try:
        face_manager = get_face_manager()

        return face_schema.FaceSettings(
            enabled=True,  # TODO: Make this configurable
            detection_method=face_manager.detection_method,
            recognition_threshold=face_manager.recognition_threshold,
            faces_folder=str(paths.faces_dir),
        )

    except Exception as e:
        logger.error(f"Error getting settings: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/faces/settings", response_model=face_schema.FaceSettings)
def update_face_settings(
    settings: face_schema.FaceSettings,
    current_user: user_schema.User = Depends(require_admin),
):
    """
    Update face recognition settings

    **Authentication Required**: Admin role only
    """
    try:
        face_manager = get_face_manager()

        # Update settings
        face_manager.set_detection_method(settings.detection_method)
        face_manager.set_recognition_threshold(settings.recognition_threshold)

        # Return updated settings
        return face_schema.FaceSettings(
            enabled=settings.enabled,
            detection_method=face_manager.detection_method,
            recognition_threshold=face_manager.recognition_threshold,
            faces_folder=str(paths.faces_dir),
        )

    except Exception as e:
        logger.error(f"Error updating settings: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/faces/camera/{camera_id}/enable")
def enable_face_detection(
    camera_id: str,
    enabled: bool = True,
    current_user: user_schema.User = Depends(require_user),
):
    """
    Enable or disable face detection for a specific camera

    **Authentication Required**: Admin or User role
    """
    try:
        camera = camera_manager.get_camera(camera_id)

        if not camera:
            raise HTTPException(
                status_code=404, detail=f"Camera '{camera_id}' not found"
            )

        camera.enable_face_detection(enabled)

        status_text = 'enabled' if enabled else 'disabled'
        return JSONResponse(
            content={
                "camera_id": camera_id,
                "face_detection_enabled": enabled,
                "message": f"Face detection {status_text} for camera '{camera_id}'",
            })

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error toggling face detection: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# VOICE COMMAND ENDPOINTS (v3.11.0 - Ecosystem Integration)
# ============================================================================


from backend.api.schemas import ecosystem as eco_schema
from backend.database import models
import secrets
import uuid


@router.post("/faces/training/start", response_model=eco_schema.FaceTrainingStartResponse)
def start_face_training(
    request: eco_schema.FaceTrainingStartRequest,
    current_user: user_schema.User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Start an interactive face training session.
    
    Used by voice command "Train face for [name]" from MagicMirror.
    Creates a training session that captures photos progressively.
    
    **Authentication Required**: Admin or User role
    """
    try:
        # Check if person already exists
        face_manager = get_face_manager()
        existing_people = [p['name'] for p in face_manager.list_people()]
        
        if request.person_name in existing_people:
            # Allow adding more photos to existing person
            logger.info(f"Adding training photos to existing person: {request.person_name}")
        
        # Create training session
        session_id = str(uuid.uuid4())
        expires_at = datetime.now() + timedelta(minutes=10)  # 10 minute session timeout
        
        session = models.FaceTrainingSession(
            session_id=session_id,
            person_name=request.person_name,
            camera_id=request.camera_id,
            photos_required=request.photos_required,
            auto_capture=request.auto_capture,
            status="active",
            expires_at=expires_at
        )
        db.add(session)
        db.commit()
        
        logger.info(f"Started face training session {session_id} for {request.person_name}")
        
        return eco_schema.FaceTrainingStartResponse(
            success=True,
            session_id=session_id,
            person_name=request.person_name,
            photos_required=request.photos_required,
            instructions="Please look at the camera and slowly turn your head left and right"
        )
        
    except Exception as e:
        logger.error(f"Error starting face training: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/faces/training/capture", response_model=eco_schema.FaceTrainingCaptureResponse)
def capture_training_photo(
    request: eco_schema.FaceTrainingCaptureRequest,
    current_user: user_schema.User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Capture a training photo during an active session.
    
    Used by voice command "Capture training photo" from MagicMirror.
    
    **Authentication Required**: Admin or User role
    """
    import cv2
    import json
    
    try:
        # Find active session
        session = db.query(models.FaceTrainingSession).filter(
            models.FaceTrainingSession.session_id == request.session_id,
            models.FaceTrainingSession.status == "active"
        ).first()
        
        if not session:
            raise HTTPException(status_code=404, detail="Training session not found or expired")
        
        if session.expires_at < datetime.now():
            session.status = "expired"
            db.commit()
            raise HTTPException(status_code=410, detail="Training session has expired")
        
        # Get camera frame
        camera_id = session.camera_id
        camera = None
        
        if camera_id:
            camera = camera_manager.get_camera(camera_id)
        else:
            # Use first available camera
            cameras = camera_manager.list_cameras()
            if cameras:
                camera = camera_manager.get_camera(cameras[0])
        
        if not camera:
            raise HTTPException(status_code=503, detail="No camera available for capture")
        
        frame = get_live_frame(camera, getattr(camera, "camera_id", "unknown"))
        
        # Check for face in frame
        face_manager = get_face_manager()
        face_locations = face_manager.detector.detect_faces(frame)
        
        if not face_locations:
            return eco_schema.FaceTrainingCaptureResponse(
                success=False,
                photo_number=session.photos_captured,
                total_needed=session.photos_required,
                remaining=session.photos_required - session.photos_captured,
                quality_score=0.0,
                feedback="No face detected. Please position your face in the camera view."
            )
        
        # Save the photo
        # Through gallery.person_dir so the name is validated, rather than
        # joined straight onto faces_dir. It originates from a request when the
        # session is created, so it is untrusted here too.
        from backend.core.gallery import person_dir as _person_dir

        person_dir = _person_dir(session.person_name)
        person_dir.mkdir(parents=True, exist_ok=True)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        filename = f"training_{timestamp}.jpg"
        filepath = person_dir / filename
        
        cv2.imwrite(str(filepath), frame)
        
        # Update session
        session.photos_captured += 1
        captured_photos = json.loads(session.captured_photos) if session.captured_photos else []
        captured_photos.append(str(filepath))
        session.captured_photos = json.dumps(captured_photos)
        db.commit()
        
        remaining = session.photos_required - session.photos_captured
        
        # Generate feedback
        if remaining > 0:
            feedback = f"Good! {remaining} more photo(s) needed. Try turning your head slightly."
        else:
            feedback = "All photos captured! Say 'Complete training' to finish."
        
        return eco_schema.FaceTrainingCaptureResponse(
            success=True,
            photo_number=session.photos_captured,
            total_needed=session.photos_required,
            remaining=remaining,
            quality_score=0.9,  # TODO: Calculate actual quality
            feedback=feedback
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error capturing training photo: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/faces/training/complete", response_model=eco_schema.FaceTrainingCompleteResponse)
def complete_face_training(
    request: eco_schema.FaceTrainingCompleteRequest,
    background_tasks: BackgroundTasks,
    current_user: user_schema.User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Complete a face training session and enroll the face.
    
    Used by voice command "Complete training" from MagicMirror.
    Triggers model retraining with the captured photos.
    
    **Authentication Required**: Admin or User role
    """
    try:
        # Find session
        session = db.query(models.FaceTrainingSession).filter(
            models.FaceTrainingSession.session_id == request.session_id
        ).first()
        
        if not session:
            raise HTTPException(status_code=404, detail="Training session not found")
        
        if session.status != "active":
            raise HTTPException(status_code=400, detail=f"Session is {session.status}")
        
        if session.photos_captured == 0:
            raise HTTPException(status_code=400, detail="No photos captured. Capture at least one photo.")
        
        # Mark session as completed
        session.status = "completed"
        session.completed_at = datetime.now()
        db.commit()
        
        # Trigger model retraining in background
        face_manager = get_face_manager()
        background_tasks.add_task(face_manager.train_model)
        
        logger.info(f"Completed face training for {session.person_name} with {session.photos_captured} photos")
        
        return eco_schema.FaceTrainingCompleteResponse(
            success=True,
            face_id=session.person_name,
            person_name=session.person_name,
            photos_used=session.photos_captured,
            encoding_quality=0.9  # TODO: Calculate actual quality
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error completing face training: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/faces/identify", response_model=eco_schema.FaceIdentifyResponse)
def identify_face_in_frame(
    request: eco_schema.FaceIdentifyRequest,
    current_user: user_schema.User = Depends(require_user)
):
    """
    Identify a person in the current camera frame.
    
    Used by voice command "Who's at the [location]" from MagicMirror.
    Returns the identified person's name and confidence.
    
    **Authentication Required**: Admin or User role
    """
    try:
        camera = camera_manager.get_camera(request.camera_id)
        if not camera:
            raise HTTPException(status_code=404, detail=f"Camera '{request.camera_id}' not found")
        
        frame = get_live_frame(camera, getattr(camera, "camera_id", "unknown"))
        
        # Run face recognition
        face_manager = get_face_manager()
        _, detected_faces = face_manager.recognize_faces_in_frame(frame)

        if not detected_faces:
            return eco_schema.FaceIdentifyResponse(
                success=True,
                identified=False,
                person_name=None,
                confidence=None,
                face_id=None,
                bounding_box=None
            )
        
        # Return the first (highest confidence) result
        best_match = detected_faces[0]
        
        is_known = best_match['name'] != 'Unknown'
        
        return eco_schema.FaceIdentifyResponse(
            success=True,
            identified=is_known,
            person_name=best_match['name'] if is_known else None,
            confidence=best_match.get('confidence', 0.0),
            face_id=best_match['name'] if is_known else None,
            bounding_box={
                "x": best_match['location'][3],  # left
                "y": best_match['location'][0],  # top
                "width": best_match['location'][1] - best_match['location'][3],  # right - left
                "height": best_match['location'][2] - best_match['location'][0]  # bottom - top
            }
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error identifying face: {e}")
        raise HTTPException(status_code=500, detail=str(e))
