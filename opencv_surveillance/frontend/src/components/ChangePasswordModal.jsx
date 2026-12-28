// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
import React, { useState } from 'react';
import apiClient from '../api/apiClient';
import authService from '../services/authService';
import { describeApiError } from '../utils/apiError';
import Modal from './Modal';

const EMPTY = { current: '', next: '', confirm: '' };

/**
 * Change the signed-in user's own password.
 *
 * The server ends every session when the password changes, this one included,
 * so success leads to the sign-in page.
 */
const ChangePasswordModal = ({ isOpen, onClose, user }) => {
  const [form, setForm] = useState(EMPTY);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  const close = () => {
    if (busy) return;
    if (done) {
      authService.handleAuthFailure();
      return;
    }
    setForm(EMPTY);
    setError('');
    onClose();
  };

  const submit = async (e) => {
    e.preventDefault();
    if (form.next !== form.confirm) {
      setError('The new passwords do not match.');
      return;
    }
    setError('');
    setBusy(true);
    try {
      await apiClient.post(`/users/${user.id}/password`, {
        current_password: form.current,
        new_password: form.next,
      });
      setDone(true);
    } catch (err) {
      setError(describeApiError(err, 'The password could not be changed.'));
    } finally {
      setBusy(false);
    }
  };

  const field = (name, label, autoComplete, extra = {}) => (
    <div className="form-group">
      <label htmlFor={`change-password-${name}`}>{label}</label>
      <input
        id={`change-password-${name}`}
        name={name}
        type="password"
        autoComplete={autoComplete}
        value={form[name]}
        onChange={(e) => setForm({ ...form, [name]: e.target.value })}
        disabled={busy}
        required
        {...extra}
      />
    </div>
  );

  return (
    <Modal
      isOpen={isOpen}
      onClose={close}
      title={done ? 'Password Changed' : 'Change Password'}
      size="sm"
      closeOnBackdropClick={false}
      closeOnEscape={!busy}
    >
      {done ? (
        <>
          <p role="status">All sessions were signed out. Sign in with the new password.</p>
          <div className="modal-actions">
            <button type="button" className="btn btn-primary" onClick={close}>Sign In</button>
          </div>
        </>
      ) : (
        <form onSubmit={submit}>
          {/* Tells a password manager which account this is for. */}
          <input type="text" name="username" autoComplete="username" value={user.username} readOnly hidden />
          {field('current', 'Current password', 'current-password')}
          {field('next', 'New password', 'new-password', {
            minLength: 8, 'aria-describedby': 'change-password-rules',
          })}
          <small id="change-password-rules">
            At least 8 characters, with upper and lower case letters, a number and a symbol.
          </small>
          {field('confirm', 'Confirm new password', 'new-password')}
          {error && <p role="alert" style={{ color: 'var(--color-error)' }}>{error}</p>}
          <div className="modal-actions">
            <button type="button" className="btn btn-secondary" onClick={close} disabled={busy}>Cancel</button>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? 'Changing…' : 'Change Password'}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
};

export default ChangePasswordModal;
