// Copyright (c) 2025 Mikel Smart
// This file is part of OpenEye-OpenCV_Home_Security

import React, { createContext, useCallback, useContext, useRef, useState } from 'react';
import { ConfirmModal } from '../components/Modal';

/**
 * One shared, accessible confirmation dialog for the whole app.
 *
 * Why this exists
 * ---------------
 * The destructive actions in OpenEye — delete camera, delete user, wipe a
 * person's photos, remove a recording, reset metrics, rotate the shared secret —
 * each guarded themselves with a native `window.confirm(...)`. Native confirm
 * is a blocking, unstyled, unthemed OS prompt: it names the target only as plain
 * text, can't show a danger colour, can't show progress or a failure, and reads
 * nothing of the app's focus management. A `ConfirmModal` already existed but
 * nothing used it.
 *
 * This provider mounts exactly one accessible dialog and hands every caller an
 * imperative `confirm()` that reads almost like the native one it replaces:
 *
 *     const confirm = useConfirm();
 *     if (!(await confirm({ title: 'Delete camera?',
 *                           message: `Delete "${name}"? This cannot be undone.` }))) return;
 *     // ...proceed exactly as before
 *
 * `confirm(options)` resolves to `true` when the user confirms and `false` when
 * they cancel, close, or press Escape — so the common `if (!confirm) return;`
 * guard carries over unchanged.
 *
 * In-flight actions
 * -----------------
 * Pass an async `onConfirm` to let the dialog own the destructive call itself.
 * While it runs, both buttons disable and the confirm button shows `busyText`,
 * so a half-finished delete can't be double-submitted or abandoned. If it
 * throws, the thrown message shows in the dialog's `role="alert"` region and the
 * dialog stays open for retry or cancel. On success the dialog closes and
 * `confirm()` resolves `true`:
 *
 *     await confirm({
 *       title: 'Delete 5 items?',
 *       message: 'This cannot be undone.',
 *       confirmText: 'Delete',
 *       onConfirm: async () => { await deleteAll(); },  // throw Error('3/5 deleted — …') to report partial failure
 *     });
 */
const ConfirmContext = createContext(null);

const CLOSED = { open: false, options: {}, busy: false, error: null };

export function ConfirmProvider({ children }) {
  const [state, setState] = useState(CLOSED);
  // The resolver for the promise currently handed out to a caller. Held in a
  // ref (not state) so settling it never races a render.
  const resolverRef = useRef(null);
  // Mirrors state.busy synchronously. A new confirm() must not replace the
  // resolver while an async onConfirm is running: if it did, that action's
  // completion would settle — or its error would land on — the wrong request.
  const busyRef = useRef(false);

  const settle = useCallback((value) => {
    const resolve = resolverRef.current;
    resolverRef.current = null;
    busyRef.current = false;
    setState(CLOSED);
    if (resolve) resolve(value);
  }, []);

  const confirm = useCallback((options = {}) => {
    // An async action owns the open dialog; refuse to clobber it so its
    // completion can only ever settle the request that started it.
    if (busyRef.current) {
      return Promise.resolve(false);
    }
    // If a (non-busy) dialog is somehow already open — callers should await, so
    // this is defensive — resolve the old promise false before replacing it.
    if (resolverRef.current) {
      const stale = resolverRef.current;
      resolverRef.current = null;
      stale(false);
    }
    return new Promise((resolve) => {
      resolverRef.current = resolve;
      setState({ open: true, options, busy: false, error: null });
    });
  }, []);

  const handleCancel = useCallback(() => {
    // Never dismiss while a destructive action is mid-flight.
    if (state.busy) return;
    settle(false);
  }, [state.busy, settle]);

  const handleConfirm = useCallback(async () => {
    const onConfirm = state.options?.onConfirm;
    if (typeof onConfirm !== 'function') {
      settle(true);
      return;
    }
    busyRef.current = true;
    setState((s) => ({ ...s, busy: true, error: null }));
    try {
      await onConfirm();
      settle(true);
    } catch (err) {
      const message =
        (err && err.message) || 'Something went wrong. Please try again.';
      // Keep the dialog open so the user can retry or cancel.
      busyRef.current = false;
      setState((s) => ({ ...s, busy: false, error: message }));
    }
  }, [state.options, settle]);

  const { open, options, busy, error } = state;

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      <ConfirmModal
        isOpen={open}
        onClose={handleCancel}
        onConfirm={handleConfirm}
        title={options.title || 'Confirm Action'}
        message={options.message}
        confirmText={options.confirmText || 'Confirm'}
        cancelText={options.cancelText || 'Cancel'}
        variant={options.variant || 'danger'}
        busyText={options.busyText || 'Working…'}
        busy={busy}
        error={error}
      />
    </ConfirmContext.Provider>
  );
}

/**
 * Returns the imperative `confirm(options) => Promise<boolean>` function.
 * Throws if used outside a <ConfirmProvider>, which is a wiring bug.
 */
export function useConfirm() {
  const confirm = useContext(ConfirmContext);
  if (!confirm) {
    throw new Error('useConfirm must be used within a <ConfirmProvider>');
  }
  return confirm;
}

export default ConfirmProvider;
