# Copyright (c) 2025 Mikel Smart
# This file is part of OpenEye-OpenCV_Home_Security
"""
API routes for face clustering
"""

import asyncio
import logging
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query, status, BackgroundTasks
from sqlalchemy.orm import Session
from typing import List, Optional

from backend.database.session import get_db
from backend.core.performance import paginate, DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from backend.api.schemas.clustering import (
    ClusterResponse,
    ClusterListResponse,
    ClusterFacesResponse,
    ClusteringRequest,
    ClusteringResponse,
    AssignNameRequest,
    AssignNameResponse,
    MergeClustersRequest,
    MergeClustersResponse,
    DeleteClusterRequest,
    DeleteClusterResponse,
    ClusterStatistics,
    FaceReviewAction,
    FaceReviewResponse,
    BulkFaceReviewRequest,
    BulkFaceReviewResponse,
)
from backend.core.face_clustering import ClusteringBusy, FaceClusteringService
from backend.core.auth import get_current_active_user
from backend.database.models import User, FaceCluster, FaceDetectionEvent

router = APIRouter(prefix="/clusters", tags=["face-clustering"])
logger = logging.getLogger(__name__)


_ALREADY_MOVED = "Some of these faces were moved out of the cluster. Reload it and try again."


def _settle(db: Session, cluster_id: int) -> bool:
    """Bring a cluster up to date after faces left it. True if it was deleted."""
    from backend.core.person_reassignment import (
        prune_orphaned_placeholders,
        settle_clusters,
    )

    deleted = bool(settle_clusters(db, [cluster_id]))
    if deleted:
        try:
            prune_orphaned_placeholders(db, dry_run=False)
        except Exception as exc:
            # The faces have moved and are committed; the scheduled cleanup
            # prunes again.
            logger.warning("Placeholder prune after deleting cluster %s failed: %s",
                           cluster_id, exc)
    return deleted


def _move_out(db: Session, cluster_id: int, faces: list, reassign_to, algorithm: str):
    """
    Move faces a user rejected out of a cluster, to a person or a new group.

    Returns (person name or None, new cluster id or None, cluster deleted,
    warning for the user or "").
    """
    if reassign_to and reassign_to.strip():
        # The same path as assigning from the Detections page. It creates the
        # person, their gallery and their training; relabelling the rows here
        # created none of them.
        from backend.core.person_reassignment import reassign

        plan = reassign(db, [face.id for face in faces], reassign_to, dry_run=False)
        if not plan.target:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid person name")
        return plan.target, None, _settle(db, cluster_id), plan.warning

    group = FaceCluster(
        label=None,
        is_identified=False,
        face_count=len(faces),
        clustering_algorithm=algorithm,
        representative_snapshot_path=faces[0].snapshot_path,
        representative_encoding=faces[0].face_encoding,
    )
    db.add(group)
    db.flush()
    group_id = group.id
    # A query, because setting a loaded face's empty confirmed_at to None writes
    # nothing, and would leave a confirmation that arrived after it was read.
    moved = db.query(FaceDetectionEvent).filter(
        FaceDetectionEvent.id.in_([face.id for face in faces]),
        FaceDetectionEvent.cluster_id == cluster_id,
    ).update({"cluster_id": group_id, "person_name": "Unknown",
              "person_id": None, "confirmed_at": None}, synchronize_session=False)
    if moved != len(faces):
        # The new group's count and picture describe all of them.
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_ALREADY_MOVED)
    return None, group_id, _settle(db, cluster_id), ""


def _confirm(db: Session, cluster_id: int, face_ids: list) -> list:
    """
    Record that somebody confirmed these faces. Returns the ids it applied to.

    Only faces still in the cluster: one moved out since it was read must not
    carry the confirmation into a group nobody checked it against.
    """
    now = datetime.utcnow()
    still_here = [FaceDetectionEvent.id.in_(face_ids),
                  FaceDetectionEvent.cluster_id == cluster_id]
    updated = db.query(FaceDetectionEvent).filter(*still_here).update(
        {"confirmed_at": now}, synchronize_session=False)
    if not updated:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_ALREADY_MOVED)
    confirmed = [id_ for (id_,) in db.query(FaceDetectionEvent.id).filter(*still_here)]
    db.commit()
    return confirmed


@router.post("/cluster", response_model=ClusteringResponse)
def cluster_unknown_faces(
    request: ClusteringRequest,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Cluster all unknown faces using DBSCAN algorithm
    
    This endpoint analyzes all unknown face detections and groups
    similar faces together into clusters for easier identification.
    
    **Algorithm:** DBSCAN (Density-Based Spatial Clustering)
    - **eps:** Maximum distance between faces to be in same cluster (0.4-0.6 typical)
    - **min_samples:** Minimum faces needed to form a cluster (2+ recommended)
    
    **Process:**
    1. Extract face encodings from unknown faces
    2. Calculate distances between all face pairs
    3. Group similar faces into clusters
    4. Compute cluster centroids
    5. Assign representative face to each cluster
    
    **Returns:**
    - Number of clusters created
    - Number of faces clustered
    - Number of faces left as noise (unclustered)
    - Clustering time
    """
    try:
        service = FaceClusteringService(
            eps=request.eps or 0.5,
            min_samples=request.min_samples or 2,
            auto_export_enabled=request.auto_export_enabled if request.auto_export_enabled is not None else True,
            auto_export_threshold=request.auto_export_threshold or 5,
            auto_train_enabled=request.auto_train_enabled if request.auto_train_enabled is not None else True,
            auto_name_enabled=request.auto_name_enabled if request.auto_name_enabled is not None else True,
            cluster_known_faces=request.cluster_known_faces if request.cluster_known_faces is not None else True
        )
        
        result = get_clustering_scheduler().cluster(
            db, service, recalculate=request.recalculate)
        return ClusteringResponse(**result)

    except ClusteringBusy as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except Exception as e:
        logger.error(f"Error clustering faces: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to cluster faces: {str(e)}"
        )


@router.get("/", response_model=ClusterListResponse)
def get_all_clusters(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE, description="Items per page"),
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Get all face clusters with pagination

    Performance optimizations:
    - Uses indexed queries on updated_at for sorting
    - Paginated results (default 50, max 1000)
    - Efficient ordering by last updated

    Returns a paginated list of all face clusters, ordered by
    last seen time (most recent first).

    **Query Parameters:**
    - **page:** Page number (default: 1)
    - **page_size:** Items per page (default: 50, max: 1000)

    **Returns:**
    - List of clusters with metadata
    - Total count
    - Pagination info
    """
    try:
        # Build query ordered by most recently updated (uses idx_cluster_updated index)
        query = db.query(FaceCluster).order_by(FaceCluster.updated_at.desc())

        # Apply pagination
        clusters, total, total_pages = paginate(query, page=page, page_size=page_size)

        # Calculate skip for backward compatibility
        skip = (page - 1) * page_size

        return ClusterListResponse(
            clusters=clusters,
            total=total,
            skip=skip,
            limit=page_size
        )

    except Exception as e:
        logger.error(f"Error fetching clusters: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch clusters: {str(e)}"
        )


@router.get("/{cluster_id}", response_model=ClusterResponse)
def get_cluster(
    cluster_id: int,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Get a specific cluster by ID
    
    Returns detailed information about a single face cluster.
    
    **Path Parameters:**
    - **cluster_id:** Unique identifier for the cluster
    
    **Returns:**
    - Cluster metadata
    - Face count
    - Representative snapshot
    - Identification status
    """
    service = FaceClusteringService()
    cluster = service.get_cluster_by_id(db, cluster_id)
    
    if not cluster:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Cluster {cluster_id} not found"
        )
    
    return cluster


@router.get("/{cluster_id}/faces", response_model=ClusterFacesResponse)
def get_cluster_faces(
    cluster_id: int,
    skip: int = 0,
    limit: int = 50,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Get all faces in a specific cluster
    
    Returns a paginated list of all face detections that belong
    to the specified cluster.
    
    **Path Parameters:**
    - **cluster_id:** Unique identifier for the cluster
    
    **Query Parameters:**
    - **skip:** Number of records to skip
    - **limit:** Maximum number of records to return
    
    **Returns:**
    - List of face detections with snapshots
    - Total count
    - Pagination info
    """
    service = FaceClusteringService()
    
    # Verify cluster exists
    cluster = service.get_cluster_by_id(db, cluster_id)
    if not cluster:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Cluster {cluster_id} not found"
        )
    
    faces = service.get_cluster_faces(db, cluster_id, skip=skip, limit=limit)
    
    return ClusterFacesResponse(
        cluster_id=cluster_id,
        faces=faces,
        total=cluster.face_count,
        skip=skip,
        limit=limit
    )


@router.post("/{cluster_id}/assign-name", response_model=AssignNameResponse)
def assign_name_to_cluster(
    cluster_id: int,
    request: AssignNameRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Assign a name to a cluster
    
    Identifies a cluster by assigning a person name to it.
    All faces in the cluster will be updated with this name.
    Face recognition training will run in the background.
    
    **Path Parameters:**
    - **cluster_id:** Unique identifier for the cluster
    
    **Request Body:**
    - **person_name:** Name to assign to the cluster
    
    **Process:**
    1. Update cluster label
    2. Mark cluster as identified
    3. Update all face detections in cluster with new name
    4. Copy face images to person folder
    5. Trigger background training (non-blocking)
    
    **Returns:**
    - Success status
    - Number of faces updated
    - Confirmation message
    """
    try:
        service = FaceClusteringService()
        result = service.assign_name_to_cluster(db, cluster_id, request.person_name, auto_train=False)
        
        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=result["message"]
            )
        
        try:
            from backend.core.person_reassignment import prune_orphaned_placeholders
            prune_orphaned_placeholders(db, dry_run=False)
        except Exception as exc:
            logger.warning(f"Placeholder prune after cluster rename failed: {exc}")

        # Schedule targeted per-person background training if images were copied
        if result.get("training_required"):
            target_person = result.get("person_name") or request.person_name

            def train_in_background(person_to_train: str):
                try:
                    from backend.core.face_recognition import get_face_manager
                    face_manager = get_face_manager()
                    face_manager.train_person(person_to_train)
                    logger.info(f"Background training completed for '{person_to_train}' after assigning name to cluster {cluster_id}")
                except Exception as e:
                    logger.error(f"Background training failed: {e}")
            
            background_tasks.add_task(train_in_background, target_person)
            logger.info(f"Scheduled background training for '{target_person}' (cluster {cluster_id})")
        
        return AssignNameResponse(**result)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error assigning name to cluster: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to assign name: {str(e)}"
        )


@router.post("/merge", response_model=MergeClustersResponse)
def merge_clusters(
    request: MergeClustersRequest,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Merge multiple clusters into one
    
    Combines multiple face clusters into a single cluster.
    Useful when the same person appears in multiple clusters.
    
    **Request Body:**
    - **cluster_ids:** List of cluster IDs to merge (minimum 2)
    - **new_name:** Optional name for the merged cluster
    
    **Process:**
    1. Validate all clusters exist
    2. Compute new centroid from all faces
    3. Move all faces to target cluster
    4. Update cluster statistics
    5. Delete source clusters
    
    **Returns:**
    - Target cluster ID
    - Number of faces moved
    - Success status
    """
    try:
        service = FaceClusteringService()
        result = service.merge_clusters(db, request.cluster_ids, request.new_name)
        
        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=result["message"]
            )
        
        return MergeClustersResponse(**result)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error merging clusters: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to merge clusters: {str(e)}"
        )


@router.delete("/{cluster_id}", response_model=DeleteClusterResponse)
def delete_cluster(
    cluster_id: int,
    request: DeleteClusterRequest = DeleteClusterRequest(),
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Delete a cluster
    
    Removes a face cluster from the system.
    
    **Path Parameters:**
    - **cluster_id:** Unique identifier for the cluster
    
    **Request Body:**
    - **reassign_unknown:** If true, faces are reassigned to "Unknown"
    
    **Process:**
    1. Find cluster
    2. Reassign faces to "Unknown" (if requested)
    3. Delete cluster record
    
    **Returns:**
    - Success status
    - Number of faces affected
    """
    try:
        service = FaceClusteringService()
        result = service.delete_cluster(
            db,
            cluster_id,
            request.reassign_unknown,
            delete_faces=request.delete_faces
        )

        if not result["success"]:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=result["message"]
            )

        return DeleteClusterResponse(**result)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting cluster: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete cluster: {str(e)}"
        )


@router.get("/statistics/summary", response_model=ClusterStatistics)
def get_clustering_statistics(
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Get clustering statistics

    Returns comprehensive statistics about face clustering.

    **Returns:**
    - Total clusters
    - Identified vs unidentified clusters
    - Total unknown faces
    - Clustered vs unclustered faces
    - Clustering rate (percentage)

    **Use Case:**
    Monitor the effectiveness of face clustering and track
    how many unknown faces have been organized into clusters.
    """
    try:
        stats = FaceClusteringService().get_statistics(db)
        return ClusterStatistics(**stats)

    except Exception as e:
        logger.error(f"Error fetching statistics: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch statistics: {str(e)}"
        )


# Import FaceCluster model for count query
from backend.database.models import FaceCluster
from backend.core.clustering_scheduler import get_clustering_scheduler


@router.get("/scheduler/status")
def get_scheduler_status(current_user = Depends(get_current_active_user)):
    """
    Get clustering scheduler status and statistics

    Returns information about the automated clustering scheduler,
    including whether it's running, last run time, and statistics.
    """
    try:
        scheduler = get_clustering_scheduler()
        return scheduler.get_statistics()
    except Exception as e:
        logger.error(f"Error fetching scheduler status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch scheduler status: {str(e)}"
        )


@router.post("/scheduler/trigger")
async def trigger_manual_clustering(current_user = Depends(get_current_active_user)):
    """
    Manually trigger clustering (bypasses interval check)

    Immediately runs the clustering algorithm on all unclustered
    unknown faces, regardless of the scheduler's interval setting.
    """
    try:
        scheduler = get_clustering_scheduler()
        result = await scheduler.trigger_manual_clustering()
        return result
    except ClusteringBusy as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except Exception as e:
        logger.error(f"Error triggering manual clustering: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to trigger clustering: {str(e)}"
        )


@router.post("/scheduler/settings")
def update_scheduler_settings(
    auto_enabled: Optional[bool] = None,
    interval_minutes: Optional[int] = Query(None, ge=5, le=1440),
    min_faces_threshold: Optional[int] = Query(None, ge=2, le=1000),
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Update clustering scheduler settings

    Allows configuration of automatic clustering behavior including:
    - Enable/disable auto-clustering
    - Set interval between runs
    - Set how many new faces start a run

    The settings are kept across restarts.
    """
    try:
        scheduler = get_clustering_scheduler()
        scheduler.update_settings(
            auto_cluster_enabled=auto_enabled,
            interval_minutes=interval_minutes,
            min_faces_threshold=min_faces_threshold,
        )
        scheduler.save_settings(db)
        return {"success": True, "settings": scheduler.get_statistics()}
    except Exception as e:
        logger.error(f"Error updating scheduler settings: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update settings: {str(e)}"
        )


@router.get("/trainable")
def get_trainable_clusters(
    min_faces: int = Query(5, ge=2, description="Minimum faces to be trainable"),
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Get clusters that have reached the threshold for training

    Returns clusters that have enough face samples to train a new
    face recognition model. The frontend can use this to offer
    the user the option to train the model.

    **Query Parameters:**
    - **min_faces:** Minimum faces in cluster to be trainable (default: 5)

    **Returns:**
    - List of trainable clusters with their face counts
    - Training offer message if any are ready
    - Recommended action
    """
    try:
        # Clusters that still need a name.
        #
        # A stored is_identified flag is not sufficient on its own. Older runs
        # set it on any cluster whose faces no longer read the literal
        # "Unknown", which includes clusters auto-named unknown1 — so a cluster
        # nobody had ever named was marked identified and disappeared from this
        # list, the one place a user goes to name it. Seen on a live install:
        # cluster 5, label unknown1, seven faces, is_identified = 1.
        #
        # Clustering no longer sets the flag that way. Matching on the label as
        # well repairs installs that already carry the bad value, without
        # rewriting anybody's data to do it — the same reason main.py declines
        # to repair encodings on boot.
        # The LIKE is a coarse pre-filter so the database still does the work;
        # the exact test runs in Python because SQLite has no REGEXP by default
        # and "unknown%" alone would also match a genuine name such as
        # "Unknown Person".
        from sqlalchemy import or_
        from backend.core.face_clustering import _is_unnamed

        candidates = db.query(FaceCluster).filter(
            FaceCluster.face_count >= min_faces,
            or_(
                FaceCluster.is_identified == False,
                FaceCluster.label.ilike("unknown%"),
            ),
        ).order_by(FaceCluster.face_count.desc()).all()

        trainable = [
            c for c in candidates
            if not c.is_identified or _is_unnamed(c.label)
        ]

        # Get clusters that have been labeled but not yet trained
        # (labeled means they have a name, but is_identified indicates if training was done)
        labeled_clusters = db.query(FaceCluster).filter(
            FaceCluster.face_count >= min_faces,
            FaceCluster.label.isnot(None),
            FaceCluster.is_identified == False
        ).order_by(FaceCluster.face_count.desc()).all()

        clusters_data = []
        labeled_set = {c.id for c in labeled_clusters}

        for cluster in trainable:
            if cluster.id not in labeled_set:
                clusters_data.append({
                    "cluster_id": cluster.id,
                    "face_count": cluster.face_count,
                    "representative_image": cluster.representative_snapshot_path,
                    "first_seen": cluster.created_at.isoformat() if cluster.created_at else None,
                    "last_seen": cluster.updated_at.isoformat() if cluster.updated_at else None,
                    "status": "awaiting_name"
                })

        for cluster in labeled_clusters:
            clusters_data.append({
                "cluster_id": cluster.id,
                "face_count": cluster.face_count,
                "assigned_name": cluster.label,
                "representative_image": cluster.representative_snapshot_path,
                "first_seen": cluster.created_at.isoformat() if cluster.created_at else None,
                "last_seen": cluster.updated_at.isoformat() if cluster.updated_at else None,
                "status": "ready_to_export"
            })

        # Determine offer message
        offer_message = None
        recommended_action = None
        unlabeled_count = len([c for c in trainable if c.id not in labeled_set])

        if len(labeled_clusters) > 0:
            offer_message = f"{len(labeled_clusters)} cluster(s) are ready to be exported and trained"
            recommended_action = "export_and_train"
        elif unlabeled_count > 0:
            offer_message = f"{unlabeled_count} cluster(s) have enough faces for training"
            recommended_action = "assign_names"

        return {
            "trainable_clusters": clusters_data,
            "total_trainable": len(clusters_data),
            "awaiting_names": unlabeled_count,
            "ready_to_export": len(labeled_clusters),
            "offer_message": offer_message,
            "recommended_action": recommended_action,
            "threshold": min_faces
        }

    except Exception as e:
        logger.error(f"Error fetching trainable clusters: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch trainable clusters: {str(e)}"
        )


@router.delete("/cleanup-empty")
def cleanup_empty_clusters(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_active_user)
):
    """
    Remove all clusters with 0 faces.

    Clusters can end up with 0 faces when all their faces are
    reassigned or rejected through the review workflow.

    **Returns:**
    - Number of clusters deleted
    - List of deleted cluster IDs
    """
    try:
        # Find all clusters with 0 faces
        empty_clusters = db.query(FaceCluster).filter(
            FaceCluster.face_count <= 0
        ).all()

        deleted_ids = []
        for cluster in empty_clusters:
            deleted_ids.append(cluster.id)
            logger.info(f"Deleting empty cluster {cluster.id} ({cluster.label or 'unlabeled'})")
            db.delete(cluster)

        db.commit()

        return {
            "success": True,
            "message": f"Deleted {len(deleted_ids)} empty cluster(s)",
            "deleted_count": len(deleted_ids),
            "deleted_ids": deleted_ids
        }

    except Exception as e:
        logger.error(f"Error cleaning up empty clusters: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to cleanup empty clusters: {str(e)}"
        )


@router.post("/export-and-train/{cluster_id}")
async def export_cluster_and_train(
    cluster_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Export a cluster's faces and trigger model retraining

    This endpoint:
    1. Exports all face images from the cluster to a person folder
    2. Triggers face recognition model retraining
    3. Optionally runs retroactive search to update past events

    **Path Parameters:**
    - **cluster_id:** ID of the cluster to export

    **Returns:**
    - Export status
    - Training status
    - Number of faces exported
    """
    try:
        cluster = db.query(FaceCluster).filter(FaceCluster.id == cluster_id).first()

        if not cluster:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Cluster {cluster_id} not found"
            )

        if not cluster.label:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cluster must have an assigned name (label) before exporting"
            )

        # Export cluster faces using the internal method
        service = FaceClusteringService()
        from backend.core.face_recognition import get_face_manager
        face_manager = get_face_manager()

        # Export faces to person folder
        export_result = service._export_cluster_faces(
            db=db,
            cluster_id=cluster_id,
            person_name=cluster.label
        )

        if not export_result.get("success", False):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=export_result.get("message", "Export failed")
            )

        exported_count = export_result.get("images_copied", 0)

        # Mark cluster as identified
        cluster.is_identified = True
        db.commit()

        trained = await asyncio.to_thread(
            face_manager.train_changed_people, [export_result["person_name"]])
        retrained = bool(trained["people_trained"])

        # Trigger retroactive search in background
        from backend.core.scheduled_tasks import get_scheduled_tasks_manager, TaskType
        tasks_manager = get_scheduled_tasks_manager()

        background_tasks.add_task(
            tasks_manager.trigger_task,
            TaskType.RETROACTIVE_SEARCH
        )

        return {
            "success": True,
            "cluster_id": cluster_id,
            "person_name": cluster.label,
            "faces_exported": exported_count,
            "model_retrained": retrained,
            "retroactive_search_scheduled": True,
            "message": f"Exported {exported_count} faces for '{cluster.label}'. {'Model retrained.' if retrained else 'No new faces to learn from.'} Retroactive search scheduled."
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error exporting cluster and training: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to export and train: {str(e)}"
        )


# =====================================================
# Face Review Workflow Endpoints (v3.11.5)
# =====================================================

@router.post("/{cluster_id}/faces/{face_id}/review", response_model=FaceReviewResponse)
def review_face(
    cluster_id: int,
    face_id: int,
    request: FaceReviewAction,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Review a single face's association with a cluster

    Allows users to confirm or reject a face's association with a cluster.
    Rejected faces can be reassigned to a different person or moved to a new unknown cluster.

    **Path Parameters:**
    - **cluster_id:** Current cluster ID containing the face
    - **face_id:** Face detection event ID to review

    **Request Body:**
    - **action:** 'confirm' or 'reject'
    - **reassign_to:** (for rejections) Person name to reassign to, or None for new unknown cluster

    **Workflow:**
    - Confirm: Records that the face belongs here, so starting clustering over keeps it
    - Reject: Moves face to different cluster or creates new unknown cluster
    """
    try:
        # Get the face detection event
        face = db.query(FaceDetectionEvent).filter(FaceDetectionEvent.id == face_id).first()
        if not face:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Face {face_id} not found"
            )

        if face.cluster_id != cluster_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Face {face_id} is not in cluster {cluster_id}"
            )

        if request.action == "confirm":
            _confirm(db, cluster_id, [face_id])
            logger.info(f"Face {face_id} confirmed in cluster {cluster_id}")
            return FaceReviewResponse(
                success=True,
                message="Face confirmed",
                face_id=face_id,
                action="confirm"
            )

        elif request.action == "reject":
            person, new_cluster_id, deleted, warning = _move_out(
                db, cluster_id, [face], request.reassign_to, "manual_rejection")
            message = (f"Face moved to {person}" if person
                       else "Face moved to a new unknown group")
            if warning:
                message = f"{message}. {warning}"
            return FaceReviewResponse(
                success=True,
                message=message,
                face_id=face_id,
                action="reject",
                new_cluster_id=new_cluster_id,
                new_person_name=person,
                cluster_deleted=deleted,
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error reviewing face {face_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to review face: {str(e)}"
        )


@router.post("/{cluster_id}/faces/bulk-review", response_model=BulkFaceReviewResponse)
def bulk_review_faces(
    cluster_id: int,
    request: BulkFaceReviewRequest,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_active_user)
):
    """
    Bulk review multiple faces in a cluster

    Allows confirming or rejecting multiple faces at once.

    **Path Parameters:**
    - **cluster_id:** Cluster ID containing the faces

    **Request Body:**
    - **face_ids:** List of face IDs to review
    - **action:** 'confirm' or 'reject'
    - **reassign_to:** (for rejections) Person name to reassign all to
    """
    try:
        cluster = db.query(FaceCluster).filter(FaceCluster.id == cluster_id).first()
        if not cluster:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Cluster {cluster_id} not found"
            )

        errors = []

        # Get all faces to process
        faces = db.query(FaceDetectionEvent).filter(
            FaceDetectionEvent.id.in_(request.face_ids),
            FaceDetectionEvent.cluster_id == cluster_id
        ).all()

        if len(faces) != len(request.face_ids):
            found_ids = {f.id for f in faces}
            missing = [fid for fid in request.face_ids if fid not in found_ids]
            errors.append(f"Some faces not found in cluster: {missing}")

        if not faces:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="None of the selected faces are still in this cluster"
            )

        count = len(faces)
        noun = "face" if count == 1 else "faces"

        if request.action == "confirm":
            confirmed = _confirm(db, cluster_id, [face.id for face in faces])
            count = len(confirmed)
            noun = "face" if count == 1 else "faces"
            logger.info(f"Bulk confirmed {count} faces in cluster {cluster_id}")
            return BulkFaceReviewResponse(
                success=True,
                message=f"Confirmed {count} {noun}",
                faces_confirmed=count,
                confirmed_face_ids=confirmed,
                errors=errors
            )

        person, new_cluster_id, deleted, warning = _move_out(
            db, cluster_id, faces, request.reassign_to, "manual_bulk_rejection")
        return BulkFaceReviewResponse(
            success=True,
            message=(f"Moved {count} {noun} to {person or 'a new unknown group'}"
                     + (f". {warning}" if warning else "")),
            faces_rejected=0 if person else count,
            faces_reassigned=count if person else 0,
            new_cluster_id=new_cluster_id,
            new_person_name=person,
            cluster_deleted=deleted,
            errors=errors
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error bulk reviewing faces in cluster {cluster_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to bulk review faces: {str(e)}"
        )
