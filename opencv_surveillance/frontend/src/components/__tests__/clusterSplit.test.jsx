// Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
//
// Splitting a mixed cluster: the page behind the window has to follow, and no
// face may be skipped because others were moved out before it.

import { it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import apiClient from '../../api/apiClient';
import clusteringService from '../../services/clusteringService';
import FaceClusteringPage from '../../pages/FaceClusteringPage';

vi.mock('../../api/apiClient', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../../services/clusteringService', () => ({
  default: {
    getClusters: vi.fn(), getStatistics: vi.fn(), getSchedulerStatus: vi.fn(),
    getCluster: vi.fn(), getClusterFaces: vi.fn(), bulkReviewFaces: vi.fn(),
  },
}));

const cluster = { id: 1, label: 'unknown1', is_identified: false, face_count: 15 };
const faces = Array.from({ length: 15 }, (_, i) => ({
  id: i + 1, camera_id: 'cam', confidence: 0.5, detected_at: '2026-01-01T00:00:00Z',
}));
const moved = (over = {}) => ({
  message: 'Moved 12 faces to Ana', new_person_name: 'Ana', faces_reassigned: 12, cluster_deleted: false, ...over,
});

beforeEach(() => {
  let held = faces;
  apiClient.get.mockResolvedValue({ data: { data: [] } });
  clusteringService.getClusters.mockResolvedValue({ clusters: [cluster] });
  clusteringService.getStatistics.mockResolvedValue({ total_clusters: 1 });
  clusteringService.getSchedulerStatus.mockResolvedValue({});
  clusteringService.getCluster.mockResolvedValue(cluster);
  clusteringService.getClusterFaces.mockImplementation(async (_, skip, limit) => (
    { faces: held.slice(skip, skip + limit) }));
  clusteringService.bulkReviewFaces.mockImplementation(async (_, ids) => {
    held = held.filter(f => !ids.includes(f.id));
    return moved({ cluster_deleted: held.length === 0 });
  });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const openAndMoveShownFaces = async () => {
  render(<FaceClusteringPage />);
  fireEvent.click(await screen.findByRole('button', { name: /View/ }));
  fireEvent.click(await screen.findByRole('button', { name: /Review Faces/ }));
  fireEvent.click(screen.getByLabelText(/Select All/));
  fireEvent.click(screen.getByText(/Reject Selected/));
  fireEvent.click(screen.getByLabelText('Create New'));
  fireEvent.change(screen.getByPlaceholderText('Enter new person name'), { target: { value: 'Ana' } });
  fireEvent.click(screen.getByText('Confirm Rejection'));
  await screen.findByText(/Moved 12 faces to Ana/);
};

it('refreshes the clusters and the people to choose from', async () => {
  await openAndMoveShownFaces();

  await waitFor(() => expect(clusteringService.getClusters).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(apiClient.get).toHaveBeenCalledTimes(2));
});

it('loads the faces that follow the ones moved, skipping none', async () => {
  await openAndMoveShownFaces();
  fireEvent.click(screen.getByText('Load More Faces'));

  for (const id of [13, 14, 15]) {
    expect(await screen.findByAltText(`Face detection ${id}`)).toBeInTheDocument();
  }
});

it('offers no more faces once the cluster is gone', async () => {
  clusteringService.bulkReviewFaces.mockResolvedValue(moved({ cluster_deleted: true }));
  await openAndMoveShownFaces();

  expect(screen.queryByText('Load More Faces')).toBeNull();
  expect(screen.getByText('Every face in this cluster has been sorted.')).toBeInTheDocument();
});

it('marks only the faces the server confirmed', async () => {
  clusteringService.bulkReviewFaces.mockResolvedValue({ faces_confirmed: 1, confirmed_face_ids: [1] });
  render(<FaceClusteringPage />);
  fireEvent.click(await screen.findByRole('button', { name: /View/ }));
  fireEvent.click(await screen.findByRole('button', { name: /Review Faces/ }));
  fireEvent.click(screen.getByAltText('Face detection 1'));
  fireEvent.click(screen.getByAltText('Face detection 2'));
  fireEvent.click(screen.getByRole('button', { name: /Confirm Selected/ }));

  expect(await screen.findAllByText('✓ Confirmed')).toHaveLength(1);
});
