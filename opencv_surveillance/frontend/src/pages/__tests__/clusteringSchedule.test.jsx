// Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security

import { it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import apiClient from '../../api/apiClient';
import { ConfirmProvider } from '../../context/ConfirmContext';
import FaceClusteringPage from '../FaceClusteringPage';
import FaceManagementPage from '../FaceManagementPage';

vi.mock('../../api/apiClient', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));

const show = (page) => render(<MemoryRouter><ConfirmProvider>{page}</ConfirmProvider></MemoryRouter>);

beforeEach(() => {
  apiClient.get.mockImplementation(async (url) => {
    if (url === '/clusters/scheduler/status') {
      return { data: { auto_cluster_enabled: true, interval_minutes: 60, min_faces_threshold: 10 } };
    }
    if (url === '/faces/lost-people') return { data: { people: [] } };
    if (url === '/faces/people') return { data: { data: [{ name: 'Ana', photo_count: 3 }] } };
    throw new Error('not needed here');
  });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const saveInterval = async (minutes) => {
  show(<FaceClusteringPage />);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Save schedule' })).toBeEnabled());
  fireEvent.change(await screen.findByLabelText('Minutes between checks'), { target: { value: minutes } });
  fireEvent.click(screen.getByRole('button', { name: 'Save schedule' }));
};

it('saves how often faces are grouped', async () => {
  apiClient.post.mockResolvedValue({ data: { settings: { interval_minutes: 180, min_faces_threshold: 10 } } });
  await saveInterval('180');

  expect(await screen.findByText(/every 180 minutes/)).toBeInTheDocument();
  expect(apiClient.post).toHaveBeenCalledWith('/clusters/scheduler/settings', null,
    { params: { interval_minutes: 180, min_faces_threshold: 10 } });
});

it('says so when the schedule was not saved', async () => {
  apiClient.post.mockRejectedValue({ response: { data: { detail: 'Not allowed' } } });
  await saveInterval('180');

  expect(await screen.findByText(/Not allowed/)).toBeInTheDocument();
  expect(screen.getByText(/every 60 minutes/)).toBeInTheDocument();
});

it('cannot be edited until the stored schedule is known', async () => {
  let answer;
  apiClient.get.mockImplementation((url) => (url === '/clusters/scheduler/status'
    ? new Promise((resolve) => { answer = resolve; })
    : Promise.reject(new Error('not needed here'))));
  show(<FaceClusteringPage />);
  expect(await screen.findByLabelText('Minutes between checks')).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Save schedule' })).toBeDisabled();

  answer({ data: { interval_minutes: 180, min_faces_threshold: 25 } });
  await waitFor(() => expect(screen.getByLabelText('Minutes between checks')).toBeEnabled());
  expect(screen.getByLabelText('Minutes between checks')).toHaveValue(180);
});

it('says so when the stored schedule could not be loaded', async () => {
  apiClient.get.mockRejectedValue({ response: { data: { detail: 'Database is locked' } } });
  show(<FaceClusteringPage />);

  expect(await screen.findByText(/schedule could not be loaded.*Database is locked/i)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Save schedule' })).toBeDisabled();
});

it('searches past events at the address the server answers', async () => {
  apiClient.post.mockResolvedValue({ data: { result: { matches_found: 0, events_searched: 0 } } });
  show(<FaceManagementPage />);
  fireEvent.click(await screen.findByRole('button', { name: 'Search' }));
  fireEvent.click(await screen.findByRole('button', { name: /Start Search/ }));

  expect(apiClient.post).toHaveBeenCalledWith('/scheduled-tasks/search-person/Ana', expect.anything());
});
