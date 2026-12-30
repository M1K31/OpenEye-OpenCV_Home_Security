// Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security

import { it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import apiClient from '../../api/apiClient';
import { ConfirmProvider } from '../../context/ConfirmContext';
import FaceManagementPage from '../FaceManagementPage';

vi.mock('../../api/apiClient', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../FaceClusteringPage', () => ({ default: () => <p>clusters</p> }));

const stored = {
  detection_method: 'hog', recognition_threshold: 0.6,
  unknown_photo_interval_seconds: 60, unknown_photos_per_day: 200,
};

beforeEach(() => {
  apiClient.get.mockImplementation(async (url) => {
    if (url === '/faces/settings') return { data: stored };
    if (url === '/faces/lost-people') return { data: { people: [] } };
    if (url === '/faces/people') return { data: { data: [] } };
    throw new Error('not needed here');
  });
  apiClient.put.mockImplementation(async (_, sent) => ({ data: { ...stored, ...sent, unknown_photos_per_day: 150 } }));
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const save = async (value) => {
  render(<MemoryRouter initialEntries={['/faces']}><ConfirmProvider><FaceManagementPage /></ConfirmProvider></MemoryRouter>);
  const limit = await screen.findByLabelText(/Most photos of an unknown person/);
  await waitFor(() => expect(limit).toHaveValue(200));
  fireEvent.change(limit, { target: { value } });
  fireEvent.click(screen.getByRole('button', { name: /(Update|Save).*Settings/i }));
  return limit;
};

it('does not claim to save an empty limit', async () => {
  await save('');
  expect(await screen.findByText(/Enter a number/)).toBeInTheDocument();
  expect(apiClient.put).not.toHaveBeenCalled();
  expect(screen.queryByText(/updated successfully/)).toBeNull();
});

it('keeps what is typed while a save is on its way', async () => {
  let answer;
  apiClient.put.mockReturnValue(new Promise(resolve => { answer = resolve; }));
  const limit = await save('151');
  const interval = screen.getByLabelText(/Seconds between photos/);
  fireEvent.change(interval, { target: { value: '90' } });
  answer({ data: { ...stored, unknown_photos_per_day: 150 } });
  await waitFor(() => expect(limit).toHaveValue(150));
  expect(interval).toHaveValue(90);
});

it('shows the limits that were stored', async () => {
  const limit = await save('151');
  await waitFor(() => expect(limit).toHaveValue(150));
});
