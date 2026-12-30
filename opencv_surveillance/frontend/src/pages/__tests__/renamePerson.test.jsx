// Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security

import { it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import apiClient from '../../api/apiClient';
import { ConfirmProvider } from '../../context/ConfirmContext';
import FaceManagementPage from '../FaceManagementPage';

vi.mock('../../api/apiClient', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));

let people;

beforeEach(() => {
  people = [{ name: 'Ana', photo_count: 3 }];
  apiClient.get.mockImplementation(async (url) => {
    if (url === '/faces/lost-people') return { data: { people: [] } };
    if (url === '/faces/people') return { data: { data: people } };
    throw new Error('not needed here');
  });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const renameTo = async (name) => {
  render(<MemoryRouter><ConfirmProvider><FaceManagementPage /></ConfirmProvider></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: 'Rename' }));
  fireEvent.change(screen.getByLabelText('New name for Ana'), { target: { value: name } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
};

it('renames a person and shows the new name', async () => {
  apiClient.put.mockImplementation(async (_, { name }) => {
    people = [{ name, photo_count: 3 }];
    return { data: people[0] };
  });
  await renameTo('Anna');

  expect(await screen.findByRole('heading', { name: 'Anna' })).toBeInTheDocument();
  expect(apiClient.put).toHaveBeenCalledWith('/faces/people/Ana', { name: 'Anna' });
});

it('says why a name was refused and keeps what was typed', async () => {
  apiClient.put.mockRejectedValue({ response: { data: { detail: "Person 'Ben' already exists" } } });
  await renameTo('Ben');

  expect(await screen.findByText(/Person 'Ben' already exists/)).toBeInTheDocument();
  expect(screen.getByLabelText('New name for Ana')).toHaveValue('Ben');
});
