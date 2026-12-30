// Copyright (c) 2025 Mikel Smart
// This file is part of OpenEye-OpenCV_Home_Security

import React, { useState, useEffect } from 'react';
import clusteringService from '../services/clusteringService';
import ClusterCard from '../components/ClusterCard';
import ClusterDetailModal from '../components/ClusterDetailModal';
import AssignNameModal from '../components/AssignNameModal';
import MergeClustersModal from '../components/MergeClustersModal';
import DeleteClusterModal from '../components/DeleteClusterModal';
import { Button, TextField, Switch } from '../components/universal';
import './FaceClusteringPage.css';
import { logger } from '../utils/logger';
import { describeApiError } from '../utils/apiError';

/**
 * Face Clustering Page
 * AI-powered face grouping interface for managing unknown faces
 */
const FaceClusteringPage = () => {
  // State management
  const [clusters, setClusters] = useState([]);
  const [statistics, setStatistics] = useState(null);
  const [loading, setLoading] = useState(true);
  const [clustering, setClustering] = useState(false);
  const [error, setError] = useState(null);
  const [selectedClusters, setSelectedClusters] = useState([]);
  
  // Modal states
  const [detailModalOpen, setDetailModalOpen] = useState(false);
  const [assignNameModalOpen, setAssignNameModalOpen] = useState(false);
  const [mergeModalOpen, setMergeModalOpen] = useState(false);
  const [deleteModalOpen, setDeleteModalOpen] = useState(false);
  const [selectedClusterId, setSelectedClusterId] = useState(null);
  const [clusterToDelete, setClusterToDelete] = useState(null);
  
  // Pagination
  const [page, setPage] = useState(0);
  const [hasMore, setHasMore] = useState(true);
  const ITEMS_PER_PAGE = 20;
  
  // Clustering parameters
  const [clusteringParams, setClusteringParams] = useState({
    eps: 0.5,
    min_samples: 2,
    recalculate: false,
  });

  // Scheduler settings
  const [schedulerSettings, setSchedulerSettings] = useState({
    auto_cluster_enabled: true,
    interval_minutes: 60,
    min_faces_threshold: 10,
    is_running: false
  });
  // True until the stored settings are known, so that saving cannot replace them unseen.
  const [schedulerLoading, setSchedulerLoading] = useState(true);
  const [schedule, setSchedule] = useState({ interval_minutes: 60, min_faces_threshold: 10 });
  const [scheduleError, setScheduleError] = useState(null);

  // Load clusters and statistics
  useEffect(() => {
    loadData();
    loadSchedulerSettings();
  }, []);

  // Load scheduler settings
  const loadSchedulerSettings = async () => {
    try {
      const status = await clusteringService.getSchedulerStatus();
      setSchedulerSettings({
        auto_cluster_enabled: status.auto_cluster_enabled ?? true,
        interval_minutes: status.interval_minutes ?? 60,
        min_faces_threshold: status.min_faces_threshold ?? 10,
        is_running: status.is_running ?? false
      });
      setSchedule({
        interval_minutes: status.interval_minutes ?? 60,
        min_faces_threshold: status.min_faces_threshold ?? 10
      });
      setSchedulerLoading(false);
    } catch (err) {
      logger.error('Failed to load scheduler settings:', err);
      setScheduleError(`The schedule could not be loaded. Reload the page to try again. (${describeApiError(err)})`);
    }
  };

  // Toggle auto-clustering
  const handleToggleAutoClustering = async (enabled) => {
    try {
      setSchedulerLoading(true);
      await clusteringService.updateSchedulerSettings({ auto_enabled: enabled });
      setSchedulerSettings(prev => ({ ...prev, auto_cluster_enabled: enabled }));
    } catch (err) {
      logger.error('Failed to update scheduler settings:', err);
      alert('Failed to update auto-clustering setting');
    } finally {
      setSchedulerLoading(false);
    }
  };

  const handleSaveSchedule = async () => {
    try {
      setSchedulerLoading(true);
      setScheduleError(null);
      const { settings } = await clusteringService.updateSchedulerSettings({
        interval_minutes: Number(schedule.interval_minutes),
        min_faces_threshold: Number(schedule.min_faces_threshold)
      });
      setSchedulerSettings(prev => ({
        ...prev,
        interval_minutes: settings.interval_minutes,
        min_faces_threshold: settings.min_faces_threshold
      }));
    } catch (err) {
      logger.error('Failed to save the clustering schedule:', err);
      setScheduleError(`Not saved: ${describeApiError(err)}`);
    } finally {
      setSchedulerLoading(false);
    }
  };

  const loadData = async () => {
    // Ensure loading is ALWAYS set to false, even if state updates fail
    let timeoutId;
    try {
      setLoading(true);
      setError(null);

      // Safety timeout - force loading to false after 30 seconds
      timeoutId = setTimeout(() => {
        logger.warn('Loading timeout - forcing loading state to false');
        setLoading(false);
      }, 30000);

      // Load clusters and statistics with individual error handling
      const [clustersResult, statsResult] = await Promise.allSettled([
        clusteringService.getClusters(1, ITEMS_PER_PAGE),  // page=1 (1-indexed)
        clusteringService.getStatistics(),
      ]);

      // Handle clusters result
      if (clustersResult.status === 'fulfilled') {
        const clusterData = clustersResult.value?.clusters || [];
        logger.log('[FaceClusteringPage] Loaded clusters:', clusterData.length);
        setClusters(clusterData);
        setHasMore(clusterData.length >= ITEMS_PER_PAGE);
      } else {
        logger.error('Failed to load clusters:', clustersResult.reason);
        setClusters([]);
        setHasMore(false);
      }

      // Handle statistics result
      if (statsResult.status === 'fulfilled' && statsResult.value) {
        // Ensure all required fields have default values
        setStatistics({
          total_clusters: statsResult.value.total_clusters || 0,
          identified_clusters: statsResult.value.identified_clusters || 0,
          unidentified_clusters: statsResult.value.unidentified_clusters || 0,
          total_clustered_faces: statsResult.value.clustered_faces || 0,
          total_unknown_faces: statsResult.value.total_unknown_faces || 0,
          clustering_rate: statsResult.value.clustering_rate || 0.0,
          unclustered_faces: statsResult.value.unclustered_faces || 0
        });
      } else {
        logger.error('Failed to load statistics:', statsResult.reason);
        // Set default statistics if API fails
        setStatistics({
          total_clusters: 0,
          identified_clusters: 0,
          unidentified_clusters: 0,
          total_clustered_faces: 0,
          total_unknown_faces: 0,
          clustering_rate: 0.0,
          unclustered_faces: 0
        });
      }

      setPage(0);
    } catch (err) {
      logger.error('Error loading data:', err);
      setError('Failed to load clusters. Please try again.');
      setClusters([]);
      setStatistics({
        total_clusters: 0,
        identified_clusters: 0,
        unidentified_clusters: 0,
        total_clustered_faces: 0,
        total_unknown_faces: 0,
        clustering_rate: 0.0,
        unclustered_faces: 0
      });
    } finally {
      // Clear safety timeout
      if (timeoutId) clearTimeout(timeoutId);
      // ALWAYS set loading to false
      setLoading(false);
    }
  };

  // Load more clusters (infinite scroll)
  const loadMore = async () => {
    if (!hasMore || loading) return;
    
    try {
      setLoading(true);
      const nextPage = page + 1;  // page is 0-indexed internally, but API is 1-indexed
      const data = await clusteringService.getClusters(nextPage + 1, ITEMS_PER_PAGE);
      
      setClusters(prev => [...prev, ...(data.clusters || [])]);
      setHasMore((data.clusters?.length || 0) >= ITEMS_PER_PAGE);
      setPage(nextPage);
    } catch (err) {
      logger.error('Error loading more clusters:', err);
    } finally {
      setLoading(false);
    }
  };

  // Trigger clustering algorithm
  const handleCluster = async () => {
    try {
      setClustering(true);
      setError(null);
      
      const result = await clusteringService.clusterFaces(clusteringParams);
      
      // Show success message
      const message = result.clusters_created > 0
        ? `✅ Created ${result.clusters_created} clusters from ${result.faces_clustered} faces`
        : `ℹ️ No new clusters created. ${result.total_unknown_faces} unknown faces found.`;
      
      alert(message);
      
      // Reload data
      await loadData();
    } catch (err) {
      logger.error('Error clustering faces:', err);
      setError(describeApiError(err, 'Failed to cluster faces. Please try again.'));
    } finally {
      setClustering(false);
    }
  };

  // Handle cluster selection for merging
  const toggleClusterSelection = (clusterId) => {
    setSelectedClusters(prev => {
      if (prev.includes(clusterId)) {
        return prev.filter(id => id !== clusterId);
      } else {
        return [...prev, clusterId];
      }
    });
  };

  // Open cluster detail modal
  const handleViewCluster = (clusterId) => {
    setSelectedClusterId(clusterId);
    setDetailModalOpen(true);
  };

  // Open assign name modal
  const handleAssignName = (clusterId) => {
    setSelectedClusterId(clusterId);
    setAssignNameModalOpen(true);
  };

  // Handle name assignment success
  const handleNameAssigned = async () => {
    setAssignNameModalOpen(false);
    await loadData();
  };

  // Open merge modal
  const handleMerge = () => {
    if (selectedClusters.length < 2) {
      alert('Please select at least 2 clusters to merge');
      return;
    }
    setMergeModalOpen(true);
  };

  // Handle merge success
  const handleMergeSuccess = async () => {
    setMergeModalOpen(false);
    setSelectedClusters([]);
    await loadData();
  };

  // Handle cluster deletion - open modal
  const handleDelete = (clusterId) => {
    const cluster = clusters.find(c => c.id === clusterId);
    setClusterToDelete(cluster);
    setDeleteModalOpen(true);
  };

  // Handle delete confirmation from modal
  const handleDeleteConfirm = async (deleteFaces) => {
    setDeleteModalOpen(false);

    if (!clusterToDelete) return;

    try {
      // Optimistic update - remove from UI immediately
      const clusterId = clusterToDelete.id;
      setClusters(prev => prev.filter(c => c.id !== clusterId));

      // Update statistics optimistically
      setStatistics(prev => ({
        ...prev,
        total_clusters: Math.max(0, prev.total_clusters - 1),
        identified_clusters: clusterToDelete.is_identified
          ? Math.max(0, prev.identified_clusters - 1)
          : prev.identified_clusters,
        unidentified_clusters: !clusterToDelete.is_identified
          ? Math.max(0, prev.unidentified_clusters - 1)
          : prev.unidentified_clusters,
        total_clustered_faces: Math.max(0, prev.total_clustered_faces - (clusterToDelete.face_count || 0)),
        unclustered_faces: deleteFaces
          ? prev.unclustered_faces  // Faces permanently deleted - no change to unclustered count
          : prev.unclustered_faces + (clusterToDelete.face_count || 0)  // Faces reset to Unknown
      }));

      // Perform actual deletion in background
      await clusteringService.deleteCluster(clusterId, true, deleteFaces);

      // Silently refresh statistics in background (no loading spinner)
      clusteringService.getStatistics()
        .then(stats => {
          setStatistics({
            total_clusters: stats.total_clusters || 0,
            identified_clusters: stats.identified_clusters || 0,
            unidentified_clusters: stats.unidentified_clusters || 0,
            total_clustered_faces: stats.clustered_faces || 0,
            total_unknown_faces: stats.total_unknown_faces || 0,
            clustering_rate: stats.clustering_rate || 0.0,
            unclustered_faces: stats.unclustered_faces || 0
          });
        })
        .catch(err => logger.error('Failed to refresh statistics:', err));

    } catch (err) {
      logger.error('Error deleting cluster:', err);
      alert('Failed to delete cluster. Please try again.');
      // Reload data on error to restore correct state
      await loadData();
    } finally {
      setClusterToDelete(null);
    }
  };

  return (
    <div className="face-clustering-page">
      {/* Header */}
      <div className="page-header">
        <div className="header-content">
          <h1>Face Clustering</h1>
          <p>AI-powered grouping of unknown faces</p>
        </div>
        
        <div className="header-actions">
          <Button
            variant="primary"
            size="medium"
            onClick={handleCluster}
            disabled={clustering || loading}
            loading={clustering}
            icon="🤖"
          >
            {clustering ? 'Clustering...' : 'Run Clustering'}
          </Button>

          {selectedClusters.length > 0 && (
            <Button
              variant="secondary"
              size="medium"
              onClick={handleMerge}
              disabled={selectedClusters.length < 2}
              icon="🔗"
            >
              Merge Selected ({selectedClusters.length})
            </Button>
          )}

          <Button
            variant="secondary"
            size="medium"
            onClick={loadData}
            disabled={loading}
            icon="🔄"
          >
            Refresh
          </Button>
        </div>
      </div>

      {/* Statistics Dashboard */}
      {statistics && (
        <div className="statistics-dashboard">
          <div className="stat-card">
            <div className="stat-value">{statistics.total_clusters || 0}</div>
            <div className="stat-label">Total Clusters</div>
          </div>

          <div className="stat-card">
            <div className="stat-value">{statistics.identified_clusters || 0}</div>
            <div className="stat-label">Identified</div>
          </div>

          <div className="stat-card">
            <div className="stat-value">{statistics.unidentified_clusters || 0}</div>
            <div className="stat-label">Unidentified</div>
          </div>

          <div className="stat-card">
            <div className="stat-value">{statistics.total_clustered_faces || statistics.clustered_faces || 0}</div>
            <div className="stat-label">Clustered Faces</div>
          </div>

          <div className="stat-card">
            <div className="stat-value">{(statistics.clustering_rate || 0).toFixed(1)}%</div>
            <div className="stat-label">Clustering Rate</div>
          </div>
        </div>
      )}

      {/* Auto-Clustering Toggle */}
      <div className="clustering-toggle-section">
        <div className="toggle-row">
          <div className="toggle-info">
            <h3>Auto-Clustering</h3>
            <p>
              Checks every {schedulerSettings.interval_minutes} minutes and groups similar faces
              once {schedulerSettings.min_faces_threshold} new ones are waiting, or one has waited a day
            </p>
          </div>
          <Switch
            checked={schedulerSettings.auto_cluster_enabled}
            onChange={handleToggleAutoClustering}
            disabled={schedulerLoading}
            label={schedulerSettings.auto_cluster_enabled ? 'Enabled' : 'Disabled'}
          />
        </div>
        <div className="params-grid schedule-inputs">
          <TextField
            type="number"
            label="Minutes between checks"
            helperText="5 to 1440. Longer uses less of the computer"
            value={schedule.interval_minutes}
            onChange={(e) => setSchedule(prev => ({ ...prev, interval_minutes: e.target.value }))}
            disabled={schedulerLoading}
            fullWidth
          />
          <TextField
            type="number"
            label="New faces needed"
            helperText="2 to 1000"
            value={schedule.min_faces_threshold}
            onChange={(e) => setSchedule(prev => ({ ...prev, min_faces_threshold: e.target.value }))}
            disabled={schedulerLoading}
            fullWidth
          />
          <Button variant="secondary" onClick={handleSaveSchedule} disabled={schedulerLoading}>
            Save schedule
          </Button>
        </div>
        {scheduleError && <p className="schedule-error" role="alert">{scheduleError}</p>}
        {schedulerSettings.is_running && (
          <div className="scheduler-status">
            <span className="status-indicator active"></span>
            Scheduler is running
          </div>
        )}
      </div>

      {/* Clustering Parameters */}
      <div className="clustering-params">
        <h3>Manual Clustering Parameters</h3>
        <div className="params-grid">
          <div className="param-input">
            <TextField
              type="number"
              label="Distance Threshold (eps) ⓘ"
              helperText="Lower = stricter clustering (0.4-0.6 range)"
              value={clusteringParams.eps}
              onChange={(e) => setClusteringParams(prev => ({
                ...prev,
                eps: parseFloat(e.target.value)
              }))}
              fullWidth
            />
          </div>

          <div className="param-input">
            <TextField
              type="number"
              label="Min Faces per Cluster ⓘ"
              helperText="Minimum faces needed to form a cluster"
              value={clusteringParams.min_samples}
              onChange={(e) => setClusteringParams(prev => ({
                ...prev,
                min_samples: parseInt(e.target.value)
              }))}
              fullWidth
            />
          </div>

          <div className="param-input">
            <Switch
              checked={clusteringParams.recalculate}
              onChange={(checked) => setClusteringParams(prev => ({
                ...prev,
                recalculate: checked
              }))}
              label="Recalculate existing clusters"
            />
          </div>
        </div>
      </div>

      {/* Error Display */}
      {error && (
        <div className="error-message">
          <span>⚠️ {error}</span>
          <Button
            variant="tertiary"
            size="small"
            onClick={() => setError(null)}
          >
            ✕
          </Button>
        </div>
      )}

      {/* Clusters Grid */}
      {loading && clusters.length === 0 ? (
        <div className="loading-message">
          <p>Loading clusters...</p>
        </div>
      ) : clusters.length === 0 ? (
        <div className="empty-state">
          <div className="empty-icon">📦</div>
          <h3>No Clusters Yet</h3>
          <p>Click "Run Clustering" to group similar unknown faces</p>
          {statistics && statistics.total_unknown_faces > 0 && (
            <p className="hint">
              Found {statistics.total_unknown_faces} unknown faces ready for clustering
            </p>
          )}
        </div>
      ) : (
        <>
          <div className="clusters-grid">
            {clusters.map(cluster => (
              <ClusterCard
                key={cluster.id}
                cluster={cluster}
                selected={selectedClusters.includes(cluster.id)}
                onSelect={toggleClusterSelection}
                onView={handleViewCluster}
                onAssignName={handleAssignName}
                onDelete={handleDelete}
              />
            ))}
          </div>
          
          {hasMore && (
            <div className="load-more">
              <Button
                variant="secondary"
                size="medium"
                onClick={loadMore}
                disabled={loading}
                loading={loading}
              >
                Load More Clusters
              </Button>
            </div>
          )}
        </>
      )}

      {/* Modals */}
      {detailModalOpen && (
        <ClusterDetailModal
          clusterId={selectedClusterId}
          onClose={() => setDetailModalOpen(false)}
          onClusterUpdated={loadData}
          onAssignName={() => {
            setDetailModalOpen(false);
            handleAssignName(selectedClusterId);
          }}
        />
      )}

      {assignNameModalOpen && (
        <AssignNameModal
          clusterId={selectedClusterId}
          onClose={() => setAssignNameModalOpen(false)}
          onSuccess={handleNameAssigned}
        />
      )}

      {mergeModalOpen && (
        <MergeClustersModal
          clusterIds={selectedClusters}
          onClose={() => setMergeModalOpen(false)}
          onSuccess={handleMergeSuccess}
        />
      )}

      {deleteModalOpen && clusterToDelete && (
        <DeleteClusterModal
          cluster={clusterToDelete}
          onConfirm={handleDeleteConfirm}
          onCancel={() => {
            setDeleteModalOpen(false);
            setClusterToDelete(null);
          }}
        />
      )}
    </div>
  );
};

export default FaceClusteringPage;
