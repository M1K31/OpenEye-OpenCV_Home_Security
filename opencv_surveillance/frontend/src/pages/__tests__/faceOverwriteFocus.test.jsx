// Copyright (c) 2025 Mikel Smart
// This file is part of OpenEye-OpenCV_Home_Security

import { it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import apiClient from '../../api/apiClient';
import { ConfirmProvider } from '../../context/ConfirmContext';
import FaceManagementPage from '../FaceManagementPage';

vi.mock('../../api/apiClient', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));

afterEach(cleanup);

it('returns focus to the name field when an overwrite is cancelled', async () => {
  apiClient.get.mockImplementation(async (url) => {
    if (/statistics|settings/.test(url)) throw new Error('not needed here');
    return { data: [] };
  });
  apiClient.post.mockResolvedValue({ data: { name: 'Sam', photo_count: 3 } });
  render(<MemoryRouter><ConfirmProvider><FaceManagementPage /></ConfirmProvider></MemoryRouter>);

  const field = await screen.findByPlaceholderText("Person's name");
  fireEvent.change(field, { target: { value: 'Sam' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add Person' }));

  const overwrite = await screen.findByRole('button', { name: /Overwrite/ });
  overwrite.focus();
  fireEvent.click(overwrite);
  await screen.findByText('Replace existing photos?');
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(field).toHaveFocus();
});
