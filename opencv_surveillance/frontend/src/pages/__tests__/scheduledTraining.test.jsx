// Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security

import { it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import React from 'react';
import apiClient from '../../api/apiClient';
import ScheduledTasksPage from '../ScheduledTasksPage';

vi.mock('../../api/apiClient', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

beforeEach(() => {
  apiClient.get.mockImplementation(async (url) => ({
    data: { '/scheduled-tasks/tasks': [], '/scheduled-tasks/task-types': { task_types: [] } }[url] ?? {},
  }));
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const train = async () => {
  render(<ScheduledTasksPage />);
  fireEvent.click(await screen.findByRole('button', { name: /Train Model/ }));
};

it('shows what training did, however long it took', async () => {
  apiClient.post.mockResolvedValue({ data: { message: 'Learned 2 new photos of Ana.' } });
  await train();

  expect(await screen.findByText('Learned 2 new photos of Ana.')).toBeInTheDocument();
  expect(apiClient.post).toHaveBeenCalledWith('/scheduled-tasks/train-and-search', null, { timeout: 0 });
});

it('says so when nothing could be trained', async () => {
  apiClient.post.mockRejectedValue({ response: { data: { detail: 'Face recognition is not installed' } } });
  await train();

  expect(await screen.findByText(/Face recognition is not installed/)).toBeInTheDocument();
});
