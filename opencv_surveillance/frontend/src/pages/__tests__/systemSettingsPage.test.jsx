// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import apiClient from '../../api/apiClient';
import { ConfirmProvider } from '../../context/ConfirmContext';
import SystemSettingsPage from '../SystemSettingsPage';

vi.mock('../../api/apiClient', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));

const classes = document.documentElement.classList;
const show = () => render(<ConfirmProvider><MemoryRouter><SystemSettingsPage embedded /></MemoryRouter></ConfirmProvider>);
const answer = (url) => Promise.resolve({ data: url === '/settings' ? { reduce_motion: false } : {} });

beforeEach(() => { apiClient.get.mockImplementation(answer); });
afterEach(() => { cleanup(); classes.remove(...classes); vi.clearAllMocks(); });

it('offers a retry, not a form of defaults, when loading fails', async () => {
  apiClient.get.mockRejectedValue(new Error('offline'));
  show();
  const retry = await screen.findByRole('button', { name: 'Try Again' });
  expect(screen.queryByRole('button', { name: /Save Settings/ })).toBeNull();
  apiClient.get.mockImplementation(answer);
  fireEvent.click(retry);
  expect(await screen.findByLabelText(/Reduce Motion/)).toBeInTheDocument();
});

it('keeps the other tabs in reach when loading fails', async () => {
  apiClient.get.mockRejectedValue(new Error('offline'));
  render(<ConfirmProvider><MemoryRouter><SystemSettingsPage /></MemoryRouter></ConfirmProvider>);
  await screen.findByRole('button', { name: 'Try Again' });
  fireEvent.click(screen.getByRole('button', { name: /2FA/ }));
  expect(screen.queryByRole('button', { name: 'Try Again' })).toBeNull();
});

it('applies a save that finishes after leaving the page', async () => {
  let finish;
  apiClient.patch.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  const { unmount } = show();
  fireEvent.click(await screen.findByLabelText(/Reduce Motion/));
  fireEvent.click(screen.getByRole('button', { name: /Save Settings/ }));
  unmount();
  expect(classes.contains('reduce-motion')).toBe(false);
  await act(async () => finish({}));
  expect(classes.contains('reduce-motion')).toBe(true);
});
