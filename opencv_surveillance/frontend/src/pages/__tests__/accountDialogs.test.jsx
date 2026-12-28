// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor, within } from '@testing-library/react';
import React from 'react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import apiClient from '../../api/apiClient';
import authService from '../../services/authService';
import { ConfirmProvider } from '../../context/ConfirmContext';
import { describeApiError } from '../../utils/apiError';
import PasswordResetModal from '../../components/PasswordResetModal';
import UserManagementPage from '../UserManagementPage';
import UserProfilePage from '../UserProfilePage';

vi.mock('../../api/apiClient', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
vi.mock('../ThemeSelectorPage', () => ({ default: () => null }));

const me = { id: 1, username: 'owner', role: 'admin', is_active: true };
const refused = (status, detail) => Object.assign(new Error('failed'), { response: { status, data: { detail } } });

beforeEach(() => {
  apiClient.get.mockImplementation(async (url) => {
    if (url === '/users/me') return { data: me };
    if (url === '/users/') return { data: { users: [me, { ...me, id: 2, username: 'second' }] } };
    return { data: {} };
  });
  apiClient.put.mockResolvedValue({ data: {} });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const Where = () => <output>{useLocation().pathname + useLocation().search}</output>;
const show = (page) => render(<MemoryRouter><ConfirmProvider>{page}<Where /></ConfirmProvider></MemoryRouter>);
const type = (label, value) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

async function openSecurity() {
  show(<UserProfilePage />);
  fireEvent.click(await screen.findByRole('button', { name: 'Security' }));
}

describe('profile security', () => {
  it('changes the password, then sends the user to sign in', async () => {
    const signOut = vi.spyOn(authService, 'handleAuthFailure').mockImplementation(() => {});
    apiClient.post.mockResolvedValue({ data: {} });
    await openSecurity();
    fireEvent.click(screen.getByRole('button', { name: 'Change Password' }));
    const dialog = await screen.findByRole('dialog');
    type('Current password', 'Old1!pass');
    type('New password', 'New1!pass');
    type('Confirm new password', 'New1!pass');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change Password' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Sign In' }));
    expect(apiClient.post).toHaveBeenCalledWith('/users/1/password', {
      current_password: 'Old1!pass', new_password: 'New1!pass',
    });
    expect(signOut).toHaveBeenCalled();
  });

  it('opens two-factor settings on a page that exists', async () => {
    await openSecurity();
    fireEvent.click(screen.getByRole('button', { name: 'Enable 2FA' }));
    expect(screen.getByText('/system?tab=2fa')).toBeInTheDocument();
  });

  it('keeps the page on screen while a save reloads it', async () => {
    show(<UserProfilePage />);
    const save = await screen.findByRole('button', { name: 'Save Profile' });
    apiClient.get.mockImplementation(() => new Promise(() => {}));
    fireEvent.click(save);
    await waitFor(() => expect(apiClient.get).toHaveBeenLastCalledWith('/users/me'));
    expect(screen.queryByText('Loading profile...')).toBeNull();
  });
});

describe('user dialogs', () => {
  it('shows a refusal inside the dialog and closes on Escape', async () => {
    apiClient.post.mockRejectedValue(refused(400, 'Username already registered'));
    show(<UserManagementPage />);
    fireEvent.click(await screen.findByRole('button', { name: '+ Add User' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.submit(dialog.querySelector('form'));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Username already registered');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});

describe('password reset', () => {
  it('marks each field for the password manager', async () => {
    apiClient.post.mockResolvedValue({ data: { two_factor_enabled: true, message: '' } });
    render(<PasswordResetModal isOpen onClose={() => {}} />);
    const username = screen.getByLabelText('Username');
    expect(username).toHaveAttribute('autocomplete', 'username');
    expect(username).toHaveValue('');
    fireEvent.change(username, { target: { value: 'owner' } });
    fireEvent.submit(username.closest('form'));
    expect(await screen.findByLabelText('2FA Code')).toHaveAttribute('autocomplete', 'one-time-code');
    expect(screen.getByLabelText('New Password')).toHaveAttribute('autocomplete', 'new-password');
  });
});

it('does not repeat a rejected password on screen', () => {
  const text = describeApiError(refused(422, [{ loc: ['body', 'password'], msg: 'too short', input: 'hunter2' }]));
  expect(text).toBe('password: too short');
});
