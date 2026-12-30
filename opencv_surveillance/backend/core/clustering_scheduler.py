# Copyright (c) 2025 Mikel Smart
# This file is part of OpenEye-OpenCV_Home_Security
"""
Automated Face Clustering Scheduler
Runs background clustering tasks automatically
"""

import logging
import asyncio
import os
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func

from backend.core.face_clustering import (
    ClusteringBusy, FaceClusteringService, clustering_run)
from backend.core.timeutil import utcnow
from backend.database import crud
from backend.database.models import FaceDetectionEvent, Person
from backend.database.utils import get_db_context

logger = logging.getLogger(__name__)

# The stored name of each setting the user can change, and its type.
STORED_SETTINGS = {
    "auto_cluster_enabled": ("clustering_auto_enabled", "boolean"),
    "interval_minutes": ("clustering_interval_minutes", "int"),
    "min_faces_threshold": ("clustering_min_new_faces", "int"),
}

# Too few new faces for a run are grouped anyway once one has waited this long.
LONGEST_WAIT = timedelta(days=1)


class ClusteringScheduler:
    """
    Manages automated face clustering tasks
    """

    def __init__(
        self,
        auto_cluster_enabled: bool = True,
        auto_cluster_interval_minutes: int = 60,
        min_faces_threshold: int = 10,
        eps: float = 0.5,
        min_samples: int = 2,
        auto_export_enabled: bool = True,
        auto_export_threshold: int = 5,
        auto_train_enabled: bool = True,
        auto_name_enabled: bool = True,
        cluster_known_faces: bool = True,
    ):
        """
        Initialize clustering scheduler

        Args:
            auto_cluster_enabled: Enable automatic clustering
            auto_cluster_interval_minutes: Minutes between clustering runs
            min_faces_threshold: New faces needed since the last run to trigger clustering
            eps: DBSCAN epsilon parameter
            min_samples: DBSCAN min_samples parameter
            auto_export_enabled: Automatically export clusters that hit threshold
            auto_export_threshold: Minimum faces in cluster to trigger auto-export
            auto_train_enabled: Automatically train model after export
            auto_name_enabled: Automatically assign names (unknown1, unknown2, etc.) to unknown clusters
            cluster_known_faces: Whether to cluster known faces (for profile updates)
        """
        self.auto_cluster_enabled = auto_cluster_enabled
        self.interval_minutes = auto_cluster_interval_minutes
        self.min_faces_threshold = min_faces_threshold
        self.eps = eps
        self.min_samples = min_samples
        self.auto_export_enabled = auto_export_enabled
        self.auto_export_threshold = auto_export_threshold
        self.auto_train_enabled = auto_train_enabled
        self.auto_name_enabled = auto_name_enabled
        self.cluster_known_faces = cluster_known_faces

        # Scheduling mode (resource priority): "interval" runs every
        # interval_minutes; "window" defers heavy cluster+train work to a
        # low-traffic hour window (once/day) — e.g. overnight. Env-configurable.
        # Manual "cluster now" from the UI always works regardless of mode.
        self.schedule_mode = os.getenv(
            "OPENEYE_CLUSTER_SCHEDULE_MODE", "interval"
        ).strip().lower()
        try:
            self.window_start_hour = int(os.getenv("OPENEYE_CLUSTER_WINDOW_START_HOUR", "2")) % 24
            self.window_end_hour = int(os.getenv("OPENEYE_CLUSTER_WINDOW_END_HOUR", "4")) % 24
        except ValueError:
            self.window_start_hour, self.window_end_hour = 2, 4

        self.last_run_time: Optional[datetime] = None
        self._last_check: Optional[datetime] = None
        # Faces the last run looked at and could not match to anybody.
        self._left_over: set = set()
        # The newest photo of a confirmed person their profile already includes.
        self._refreshed_to: Optional[int] = None
        self.is_running = False
        self.task: Optional[asyncio.Task] = None

        self.statistics = {
            "total_runs": 0,
            "successful_runs": 0,
            "failed_runs": 0,
            "total_clusters_created": 0,
            "total_faces_clustered": 0,
            "last_run_time": None,
            "last_run_success": None,
        }

    async def start(self):
        """Start the clustering scheduler"""
        if self.is_running:
            logger.warning("Clustering scheduler is already running")
            return

        self._load_settings()
        self.is_running = True
        self.task = asyncio.create_task(self._run_scheduler())
        logger.info(
            f"Clustering scheduler started (interval: {self.interval_minutes}min, "
            f"threshold: {self.min_faces_threshold} faces)"
        )

    async def stop(self):
        """Stop the clustering scheduler"""
        self.is_running = False
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        logger.info("Clustering scheduler stopped")

    async def _run_scheduler(self):
        """Main scheduler loop"""
        while self.is_running:
            try:
                await self.check()
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Error in clustering scheduler")
            await asyncio.sleep(60)

    async def check(self, now: Optional[datetime] = None) -> None:
        """If a check is due, group new faces when there are enough of them."""
        now = now or datetime.now()
        if self._is_due(now):
            self._last_check = now
            # Grouping and training take seconds to minutes. On the event loop
            # that would stall every request and live view.
            await asyncio.to_thread(self._check_faces, now)

    def _in_window(self, now: datetime) -> bool:
        """True if `now` is inside the configured low-traffic window."""
        h = now.hour
        s, e = self.window_start_hour, self.window_end_hour
        if s <= e:
            return s <= h < e
        return h >= s or h < e  # window crosses midnight (e.g. 22 -> 2)

    def _current_window_start(self, now: datetime) -> datetime:
        """Datetime at which the current/most-recent window opened."""
        start = now.replace(hour=self.window_start_hour, minute=0, second=0, microsecond=0)
        if now.hour < self.window_start_hour:
            start -= timedelta(days=1)  # past midnight → window opened yesterday
        return start

    def _is_due(self, now: datetime) -> bool:
        if not self.auto_cluster_enabled:
            return False
        if self.schedule_mode == "window":
            # Inside the low-traffic window, at most one run per window.
            if not self._in_window(now):
                return False
            if self.last_run_time and self.last_run_time >= self._current_window_start(now):
                return False
            gap = timedelta(minutes=10)
        else:
            gap = timedelta(minutes=self.interval_minutes)
        return self._last_check is None or now - self._last_check >= gap

    def _check_faces(self, now: datetime) -> None:
        with get_db_context() as db:
            service = self._service()
            try:
                if self._enough_new_faces(service.faces_waiting(db)):
                    logger.info("Auto-clustering triggered")
                    self.cluster(db, service, now)
                elif self._newest_known_photo(db) != self._refreshed_to:
                    with clustering_run():
                        newest = self._newest_known_photo(db)
                        if service.refresh_people(db):
                            self._refreshed_to = newest
            except ClusteringBusy:
                logger.info("Skipped a scheduled check: faces are already being grouped")
            except Exception:
                db.rollback()
                logger.exception("Auto-clustering failed")

    def _enough_new_faces(self, waiting: dict) -> bool:
        """
        Faces the last run already failed to match do not count: comparing the
        same ones again would give the same answer.
        """
        new = [seen for face_id, seen in waiting.items() if face_id not in self._left_over]
        logger.debug("%s faces waiting for a cluster, %s of them new", len(waiting), len(new))
        return (len(new) >= self.min_faces_threshold
                or any(seen <= utcnow() - LONGEST_WAIT for seen in new))

    @staticmethod
    def _newest_known_photo(db) -> Optional[int]:
        return db.query(func.max(FaceDetectionEvent.id)).filter(
            FaceDetectionEvent.snapshot_path.isnot(None),
            FaceDetectionEvent.person_name.in_(db.query(Person.name)),
        ).scalar()

    def _service(self) -> FaceClusteringService:
        return FaceClusteringService(
            eps=self.eps,
            min_samples=self.min_samples,
            auto_export_enabled=self.auto_export_enabled,
            auto_export_threshold=self.auto_export_threshold,
            auto_train_enabled=self.auto_train_enabled,
            auto_name_enabled=self.auto_name_enabled,
            cluster_known_faces=self.cluster_known_faces,
        )

    def cluster(self, db, service: FaceClusteringService, now: Optional[datetime] = None,
                recalculate: bool = False) -> dict:
        """One clustering run, scheduled or asked for, counted in the statistics."""
        now = now or datetime.now()
        newest = self._newest_known_photo(db)
        try:
            result = service.cluster_unknown_faces(db, recalculate=recalculate)
        except ClusteringBusy:
            raise
        except Exception:
            self.statistics["total_runs"] += 1
            self.statistics["failed_runs"] += 1
            self.statistics["last_run_success"] = False
            raise

        self.last_run_time = self._last_check = now
        # A stricter run than the schedule's may leave faces the schedule can match.
        if service.eps >= self.eps and service.min_samples <= self.min_samples:
            self._left_over |= service.examined
        self._left_over &= set(self._service().faces_waiting(db))
        if result.get("people_refreshed"):
            self._refreshed_to = newest
        self.statistics["total_runs"] += 1
        self.statistics["successful_runs"] += 1
        self.statistics["total_clusters_created"] += result.get("clusters_created", 0)
        self.statistics["total_faces_clustered"] += result.get("faces_clustered", 0)
        self.statistics["last_run_time"] = now.isoformat()
        self.statistics["last_run_success"] = True
        logger.info("Clustering complete: %s clusters, %s faces clustered",
                    result.get("clusters_created", 0), result.get("faces_clustered", 0))
        return result

    async def trigger_manual_clustering(self) -> dict:
        """
        Group faces now, whatever the schedule says.

        Returns:
            Clustering results

        Raises:
            ClusteringBusy: another run has not finished
        """
        def run():
            with get_db_context() as db:
                try:
                    return self.cluster(db, self._service())
                except ClusteringBusy as e:
                    busy = e  # raised below: it is an answer, not a database error
            raise busy

        return await asyncio.to_thread(run)

    def _load_settings(self) -> None:
        """Apply the schedule the user saved."""
        with get_db_context() as db:
            stored = crud.get_typed_system_settings(db)
        for name, (key, _) in STORED_SETTINGS.items():
            value = stored.get(key)
            if value is None:
                continue
            if type(value) is not type(getattr(self, name)):
                logger.error("Ignoring the stored %s: %r is not usable", key, value)
                continue
            self.update_settings(**{name: value})

    def save_settings(self, db) -> None:
        """Keep the schedule for the next start."""
        for name, (key, kind) in STORED_SETTINGS.items():
            crud.set_system_setting(db, key, str(getattr(self, name)), kind)

    def get_statistics(self) -> dict:
        """Get scheduler statistics"""
        return {
            **self.statistics,
            "auto_cluster_enabled": self.auto_cluster_enabled,
            "interval_minutes": self.interval_minutes,
            "min_faces_threshold": self.min_faces_threshold,
            "is_running": self.is_running,
        }

    def update_settings(
        self,
        auto_cluster_enabled: Optional[bool] = None,
        interval_minutes: Optional[int] = None,
        min_faces_threshold: Optional[int] = None,
        eps: Optional[float] = None,
        min_samples: Optional[int] = None,
        auto_export_enabled: Optional[bool] = None,
        auto_export_threshold: Optional[int] = None,
        auto_train_enabled: Optional[bool] = None,
        auto_name_enabled: Optional[bool] = None,
        cluster_known_faces: Optional[bool] = None,
    ):
        """Update scheduler settings"""
        if auto_cluster_enabled is not None:
            self.auto_cluster_enabled = auto_cluster_enabled
        if interval_minutes is not None:
            self.interval_minutes = max(5, interval_minutes)  # Minimum 5 minutes
        if min_faces_threshold is not None:
            self.min_faces_threshold = max(2, min_faces_threshold)
        if eps is not None:
            self.eps = max(0.3, min(0.7, eps))
        if min_samples is not None:
            self.min_samples = max(2, min_samples)
        if auto_export_enabled is not None:
            self.auto_export_enabled = auto_export_enabled
        if auto_export_threshold is not None:
            self.auto_export_threshold = max(2, auto_export_threshold)
        if auto_train_enabled is not None:
            self.auto_train_enabled = auto_train_enabled
        if auto_name_enabled is not None:
            self.auto_name_enabled = auto_name_enabled
        if cluster_known_faces is not None:
            self.cluster_known_faces = cluster_known_faces

        logger.info("Clustering scheduler settings updated")


# Global instance
_scheduler: Optional[ClusteringScheduler] = None


def get_clustering_scheduler() -> ClusteringScheduler:
    """Get or create the global clustering scheduler instance"""
    global _scheduler
    if _scheduler is None:
        _scheduler = ClusteringScheduler()
    return _scheduler
