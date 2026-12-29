// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import React from 'react';
import notificationService from '../../services/notificationService';
import { ConfirmProvider } from '../../context/ConfirmContext';
import NotificationSettingsPage from '../NotificationSettingsPage';

const list = (name) => ({ providers: [{
  id: 1, provider_type: 'discord', provider_name: name, enabled: true, config_summary: {} }] });
const template = {
  provider_type: 'discord', display_name: 'Discord', description: '', icon: '', config_fields: [] };

let answers; // one resolver for each request for the provider list

beforeEach(async () => {
  answers = [];
  vi.spyOn(notificationService, 'listProviders')
    .mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }));
  vi.spyOn(notificationService, 'getTemplates').mockResolvedValue({ templates: [template] });
  vi.spyOn(notificationService, 'updateProvider').mockResolvedValue({});
  render(<ConfirmProvider><NotificationSettingsPage /></ConfirmProvider>);
  await act(async () => answers[0](list('Original')));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const button = (name) => screen.getByRole('button', { name });

it('keeps the list up after a save, but locks it until the new values arrive', async () => {
  fireEvent.click(button('Edit'));
  fireEvent.submit(document.querySelector('form'));
  await waitFor(() => expect(answers).toHaveLength(2));

  expect(screen.getByText('Original')).toBeInTheDocument();
  for (const name of ['Edit', 'Delete']) expect(button(name)).toBeDisabled();
  expect(screen.getByRole('switch')).toBeDisabled();

  await act(async () => answers[1](list('Renamed')));
  expect(screen.getByText('Renamed')).toBeInTheDocument();
  expect(button('Edit')).toBeEnabled();
});

it('ignores a reload that finishes after a newer one', async () => {
  // Adding a provider stays possible during a reload, so two can overlap.
  vi.spyOn(notificationService, 'createProvider').mockResolvedValue({});
  for (const count of [2, 3]) {
    fireEvent.click(button(/Discord/));
    fireEvent.submit(document.querySelector('form'));
    await waitFor(() => expect(answers).toHaveLength(count));
  }
  await act(async () => answers[2](list('Newest')));
  await act(async () => answers[1](list('Older')));
  expect(screen.getByText('Newest')).toBeInTheDocument();
  expect(screen.queryByText('Older')).toBeNull();
});
