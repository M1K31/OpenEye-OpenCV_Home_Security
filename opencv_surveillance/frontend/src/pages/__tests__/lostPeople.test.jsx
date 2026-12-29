// Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security

import { it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import apiClient from '../../api/apiClient';
import { ConfirmProvider } from '../../context/ConfirmContext';
import FaceManagementPage from '../FaceManagementPage';

vi.mock('../../api/apiClient', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../FaceClusteringPage', () => ({ default: () => <p>clusters</p> }));

let lost;
let people;

beforeEach(() => {
  lost = [{ name: 'Ana', detections: 3, photos: 3 }, { name: 'Ben', detections: 1, photos: 0 }];
  people = [];
  apiClient.get.mockImplementation(async (url) => {
    if (url === '/faces/lost-people') return { data: { people: lost } };
    if (url === '/faces/people') return { data: { data: people } };
    throw new Error('not needed here');
  });
  apiClient.post.mockImplementation(async (_, { names }) => {
    lost = lost.filter(p => !names.includes(p.name));
    people = names.map(name => ({ name, photo_count: 3 }));
    return { data: { restored: names } };
  });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const show = (address = '/faces') => render(
  <MemoryRouter initialEntries={[address]}><ConfirmProvider><FaceManagementPage /></ConfirmProvider></MemoryRouter>);

it('restores only the people left ticked', async () => {
  show();
  fireEvent.click(await screen.findByLabelText(/Ben/));
  fireEvent.click(screen.getByRole('button', { name: 'Restore 1 person' }));

  await screen.findByRole('heading', { name: 'Ana' });
  expect(apiClient.post).toHaveBeenCalledWith('/faces/lost-people/restore', { names: ['Ana'] });
  expect(screen.queryByLabelText(/Ana/)).toBeNull();
});

it('says nothing when nobody is missing', async () => {
  lost = [];
  show();
  await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('/faces/lost-people'));
  expect(screen.queryByText(/missing from this list/)).toBeNull();
});

it('shows a failed restore', async () => {
  apiClient.post.mockRejectedValue({ response: { data: { detail: 'No access' } } });
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Restore 2 people' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('No access');
});

it('shows people created on another tab when coming back', async () => {
  lost = [];
  show();
  fireEvent.click(await screen.findByRole('button', { name: /Face Clustering/ }));
  await screen.findByText('clusters');
  people = [{ name: 'Cam', photo_count: 2 }];
  fireEvent.click(screen.getByRole('button', { name: /Profiles/ }));

  expect(await screen.findByRole('heading', { name: 'Cam' })).toBeInTheDocument();
});

it('drops somebody already restored elsewhere, and keeps who was unticked', async () => {
  lost = [...lost, { name: 'Cam', detections: 1, photos: 1 }];
  show();
  fireEvent.click(await screen.findByLabelText(/Ben/));
  apiClient.post.mockImplementation(async () => {
    lost = lost.filter(p => p.name !== 'Ana');
    throw { response: { data: { detail: 'Ana is not missing' } } };
  });
  fireEvent.click(screen.getByRole('button', { name: 'Restore 2 people' }));

  expect(await screen.findByRole('button', { name: 'Restore 1 person' })).toBeInTheDocument();
  expect(screen.getByRole('alert')).toHaveTextContent('Ana is not missing');
  expect(screen.getByLabelText(/Ben/)).not.toBeChecked();
});

it('lists people at an address naming a tab that does not exist', async () => {
  lost = [];
  people = [{ name: 'Cam', photo_count: 2 }];
  show('/faces?tab=people');
  expect(await screen.findByRole('heading', { name: 'Cam' })).toBeInTheDocument();
});
