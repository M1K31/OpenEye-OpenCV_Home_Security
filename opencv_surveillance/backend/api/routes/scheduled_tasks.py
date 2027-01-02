# Copyright (c) 2025 Mikel Smart
# This file is part of OpenEye-OpenCV_Home_Security
"""
Scheduled Tasks API Routes
Manages scheduled events like model retraining, retroactive face search, and cleanup
"""

from fastapi import APIRouter, HTTPException, Depends
from typing import Optional, List, Dict, Any
from pydantic import BaseModel
from sqlalchemy.orm import Session
from datetime import time

from backend.core.scheduled_tasks import (
    get_scheduled_tasks_manager,
    TaskType,
    TaskStatus
)
from backend.core.auth import get_current_active_user
from backend.database.models import User
from backend.database.session import get_db

router = APIRouter()


class TaskConfigUpdate(BaseModel):
    """Model for updating task configuration"""
    enabled: Optional[bool] = None
    schedule_time: Optional[str] = None  # HH:MM format
    interval_hours: Optional[int] = None
    config: Optional[Dict[str, Any]] = None


class TaskResponse(BaseModel):
    """Response model for task info"""
    task_type: str
    enabled: bool
    schedule_time: Optional[str]
    interval_hours: Optional[int]
    last_run: Optional[str]
    config: Dict[str, Any]
    status: str
    last_result: Optional[Dict[str, Any]]


class RetroactiveSearchRequest(BaseModel):
    """Request model for manual retroactive search"""
    person_name: Optional[str] = None  # Search for specific person
    hours_back: int = 168  # Default 1 week
    max_events: int = 5000
    tolerance: float = 0.5  # Confidence threshold (0.3=strict, 0.6=normal, 0.8=lenient)


@router.get("/tasks", response_model=List[TaskResponse])
async def list_scheduled_tasks(
    current_user: User = Depends(get_current_active_user)
):
    """
    List all scheduled tasks and their configuration
    """
    manager = get_scheduled_tasks_manager()
    return manager.get_all_tasks()


@router.get("/tasks/{task_type}", response_model=TaskResponse)
async def get_scheduled_task(
    task_type: str,
    current_user: User = Depends(get_current_active_user)
):
    """
    Get info for a specific scheduled task
    """
    try:
        task_type_enum = TaskType(task_type)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid task type: {task_type}")

    manager = get_scheduled_tasks_manager()
    task = manager.get_task(task_type_enum)

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    return task


@router.put("/tasks/{task_type}")
async def update_scheduled_task(
    task_type: str,
    update: TaskConfigUpdate,
    current_user: User = Depends(get_current_active_user)
):
    """
    Update scheduled task configuration
    """
    try:
        task_type_enum = TaskType(task_type)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid task type: {task_type}")

    manager = get_scheduled_tasks_manager()

    success = manager.update_task(
        task_type=task_type_enum,
        enabled=update.enabled,
        schedule_time=update.schedule_time,
        interval_hours=update.interval_hours,
        config=update.config
    )

    if not success:
        raise HTTPException(status_code=400, detail="Failed to update task")
    await manager.save_settings()

    return {"message": "Task updated successfully", "task": manager.get_task(task_type_enum)}


@router.post("/tasks/{task_type}/run")
async def trigger_scheduled_task(
    task_type: str,
    current_user: User = Depends(get_current_active_user)
):
    """
    Manually trigger a scheduled task
    """
    try:
        task_type_enum = TaskType(task_type)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid task type: {task_type}")

    result = await _run_now(task_type_enum)

    return {
        "message": f"Task {task_type} executed",
        "result": result
    }


@router.post("/retroactive-search")
async def manual_retroactive_search(
    request: RetroactiveSearchRequest,
    current_user: User = Depends(get_current_active_user)
):
    """
    Manually run retroactive face search

    This searches past face detection events and updates identifications
    based on the current trained model.

    Parameters:
    - person_name: Optional - search for a specific person only
    - hours_back: How many hours back to search
    - max_events: Maximum number of events to process
    - tolerance: Confidence threshold (0.3=strict, 0.6=normal)
    """
    manager = get_scheduled_tasks_manager()

    # Run directly rather than through the scheduled task, whose own settings
    # a one-off search must not change.
    result = await manager.search_past_faces(request.model_dump())

    return {
        "message": "Retroactive search completed",
        "result": result
    }


class PersonSearchRequest(BaseModel):
    """Request model for person-specific retroactive search"""
    tolerance: float = 0.4  # Default to strict matching
    hours_back: int = 168  # Default 1 week
    max_events: int = 5000


@router.post("/search-person/{person_name}")
def search_for_person(
    person_name: str,
    request: PersonSearchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """
    Search past events for a specific person

    This searches through past "Unknown" face detection events to find
    faces that match the specified person. Uses the person's trained
    face encodings to identify matches.

    The tolerance setting controls matching strictness:
    - 0.3 = Very strict (fewer false positives, may miss some matches)
    - 0.4 = Strict (recommended for manual searches)
    - 0.5 = Moderate
    - 0.6 = Normal (system default)

    **This does NOT affect automatic face recognition settings.**

    Parameters:
    - person_name: The person to search for (must be trained)
    - tolerance: Matching threshold (lower = stricter)
    - hours_back: How many hours back to search
    - max_events: Maximum events to process
    """
    from backend.core.face_clustering import ClusteringBusy
    from backend.core.face_recognition import get_face_manager
    from backend.core.retroactive_search import name_past_faces

    # Validate tolerance range
    if not 0.1 <= request.tolerance <= 0.9:
        raise HTTPException(
            status_code=400,
            detail="Tolerance must be between 0.1 and 0.9"
        )

    face_manager = get_face_manager()
    trained = face_manager.saved_faces()[1].count(person_name)
    if not trained:
        raise HTTPException(
            status_code=404,
            detail=f"Person '{person_name}' not found or has no trained face encodings. Please add photos and train first."
        )

    try:
        found = name_past_faces(
            db, face_manager, person_name=person_name, tolerance=request.tolerance,
            hours_back=request.hours_back, max_events=request.max_events)
    except ClusteringBusy as e:
        raise HTTPException(status_code=409, detail=str(e))

    return {
        "success": True,
        "message": f"Found {found['events_updated']} matches for {person_name}",
        "result": {
            **found,
            "person_name": person_name,
            "tolerance": request.tolerance,
            "matches_found": found["events_updated"],
            "person_encodings_count": trained,
        },
    }


@router.post("/train-and-search")
async def train_and_retroactive_search(
    current_user: User = Depends(get_current_active_user)
):
    """
    Train the face recognition model on photos added or removed since it was
    last trained, then run retroactive search to update past events

    This is the recommended way to update identifications after:
    - Adding new person folders with face images
    - Identifying clusters of unknown faces
    - Importing face data
    """
    result = await _run_now(TaskType.MODEL_RETRAIN)

    return {"message": _describe_training(result), "result": result}


async def _run_now(task_type: TaskType) -> Dict[str, Any]:
    result = await get_scheduled_tasks_manager().trigger_task(task_type)
    if "error" in result:
        raise HTTPException(status_code=500, detail=result["error"])
    return result


def _describe_training(result: Dict[str, Any]) -> str:
    def photos(count: int) -> str:
        return f"{count} photo{'' if count == 1 else 's'}"

    people = ", ".join(result["people_trained"])
    learned, failed = result["photos_learned"], result["photos_failed"]
    if learned:
        said = [f"Learned {photos(learned).replace(' ', ' new ', 1)} of {people}."]
    elif people:
        said = [f"Updated {people} after photos were removed."]
    else:
        said = ["No new photos to learn from."]
    if failed:
        said.append(f"{photos(failed)} could not be used.")
    if result["retroactive_search_done"]:
        named = result["events_updated"]
        said.append(f"Named {named} past face{'' if named == 1 else 's'}." if named
                    else "No past faces matched.")
    return " ".join(said)


@router.get("/statistics")
async def get_scheduler_statistics(
    current_user: User = Depends(get_current_active_user)
):
    """
    Get scheduler statistics
    """
    manager = get_scheduled_tasks_manager()
    return manager.get_statistics()


@router.get("/task-types")
async def list_task_types(
    current_user: User = Depends(get_current_active_user)
):
    """
    List available task types with descriptions
    """
    return {
        "task_types": [
            {
                "type": TaskType.MODEL_RETRAIN.value,
                "name": "Model Retraining",
                "description": "Learn from face photos added or removed since the last run, then look for those people in past events"
            },
            {
                "type": TaskType.RETROACTIVE_SEARCH.value,
                "name": "Retroactive Face Search",
                "description": "Search past events and update face identifications"
            },
            {
                "type": TaskType.CLUSTER_CLEANUP.value,
                "name": "Cluster Cleanup",
                "description": "Remove empty or old face clusters"
            },
            {
                "type": TaskType.DATABASE_CLEANUP.value,
                "name": "Database Cleanup",
                "description": "Clean up old motion and face detection events"
            },
            {
                "type": TaskType.SNAPSHOT_CLEANUP.value,
                "name": "Snapshot Cleanup",
                "description": "Delete old snapshot files to free disk space"
            }
        ]
    }
