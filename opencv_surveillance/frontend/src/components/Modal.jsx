// Copyright (c) 2025 Mikel Smart
// This file is part of OpenEye-OpenCV_Home_Security

import React, { useEffect, useId, useRef, useCallback } from 'react';
import './Modal.css';

// Open modals, oldest first. Only the last one, the one on top, reacts to keys.
const openModals = [];

/**
 * Modal Component - Accessible modal dialog with backdrop blur
 * 
 * Features:
 * - Focus trap (focus stays within modal)
 * - Escape key to close
 * - Click outside to close
 * - Smooth animations with backdrop blur effect
 * - Respects reduce-motion preferences
 * - Theme-aware styling
 * - Accessible (ARIA attributes, focus management)
 * 
 * @param {boolean} isOpen - Controls modal visibility
 * @param {function} onClose - Called when modal should close
 * @param {string} title - Modal title (aria-labelledby)
 * @param {ReactNode} children - Modal content
 * @param {string} size - 'sm', 'md', 'lg', 'xl'
 * @param {boolean} showCloseButton - Show X button in corner
 * @param {boolean} closeOnBackdropClick - Allow closing by clicking outside
 * @param {boolean} closeOnEscape - Allow closing with Escape key
 */
const Modal = ({ 
  isOpen = false,
  onClose,
  title,
  children,
  size = 'md',
  showCloseButton = true,
  closeOnBackdropClick = true,
  closeOnEscape = true,
  closeLabel = 'Close modal',
  footer = null
}) => {
  const modalRef = useRef(null);
  const previousFocusRef = useRef(null);
  const modalId = useId();

  // Focus trap - cycle through focusable elements
  const trapFocus = useCallback((e) => {
    if (!modalRef.current || e.key !== 'Tab') return;

    // Exclude disabled controls: while an async confirm is in flight both
    // buttons are disabled, and a disabled control cannot hold focus. If they
    // stayed in the list the first/last endpoints would be unfocusable and Tab
    // would slip past the trap out to the page behind.
    const focusableElements = modalRef.current.querySelectorAll(
      'button:not([disabled]), [href], input:not([disabled]), ' +
      'select:not([disabled]), textarea:not([disabled]), ' +
      '[tabindex]:not([tabindex="-1"])'
    );

    if (focusableElements.length === 0) {
      // Nothing inside can take focus (e.g. every button disabled). Keep focus
      // on the dialog itself rather than letting Tab wander into the page.
      e.preventDefault();
      modalRef.current.focus();
      return;
    }

    const firstElement = focusableElements[0];
    const lastElement = focusableElements[focusableElements.length - 1];

    if (e.shiftKey) {
      // Shift + Tab
      if (document.activeElement === firstElement || document.activeElement === modalRef.current) {
        e.preventDefault();
        lastElement.focus();
      }
    } else {
      // Tab
      if (document.activeElement === lastElement) {
        e.preventDefault();
        firstElement.focus();
      }
    }
  }, []);

  // Handle escape key
  const handleKeyDown = useCallback((e) => {
    if (openModals[openModals.length - 1] !== modalId) return;
    if (e.key === 'Escape') {
      // This dialog is on top, so Escape is its own even while it cannot be
      // dismissed. Without this, a dialog underneath would close as well and
      // lose what was typed into it.
      e.stopPropagation();
      if (closeOnEscape) onClose();
      return;
    }
    trapFocus(e);
  }, [closeOnEscape, onClose, trapFocus, modalId]);

  // Focus capture/restore and body scroll lock — bound to open/close only.
  //
  // Kept separate from the keyboard listener below so it does NOT rerun when
  // handleKeyDown changes identity (e.g. when `closeOnEscape` flips while a
  // confirm is busy). If it reran mid-open it would overwrite previousFocusRef
  // with a control inside the dialog, and closing could no longer return focus
  // to the element that opened it.
  useEffect(() => {
    if (!isOpen) return undefined;

    // Remember where focus came from, so it can go back there on close.
    previousFocusRef.current = document.activeElement;
    openModals.push(modalId);

    const focusTimer = setTimeout(() => {
      modalRef.current?.focus();
    }, 100); // Delay for animation

    document.body.style.overflow = 'hidden';

    return () => {
      clearTimeout(focusTimer);
      openModals.splice(openModals.indexOf(modalId), 1);
      document.body.style.overflow = '';
      const returnTo = previousFocusRef.current;
      if (returnTo && typeof returnTo.focus === 'function') {
        returnTo.focus();
      }
    };
  }, [isOpen, modalId]);

  // Keyboard handling (Escape + focus trap) — rebinds when the handler changes.
  // Listens in the capture phase to run before the dialogs that listen for
  // Escape on the document themselves.
  useEffect(() => {
    if (!isOpen) return undefined;
    document.addEventListener('keydown', handleKeyDown, true);
    return () => document.removeEventListener('keydown', handleKeyDown, true);
  }, [isOpen, handleKeyDown]);

  // Handle backdrop click
  const handleBackdropClick = (e) => {
    if (closeOnBackdropClick && e.target === e.currentTarget) {
      onClose();
    }
  };

  if (!isOpen) return null;

  // aria-modal is declared on the dialog below, not on this overlay.
  //
  // It used to be set here, on an element carrying role="presentation" — which
  // is explicitly removed from the accessibility tree, so the attribute
  // described nothing at all. On the dialog it does what it is for: tells a
  // screen reader that everything outside is unavailable while this is open.
  return (
    <div
      className="modal-overlay"
      onClick={handleBackdropClick}
      role="presentation"
    >
      <div
        ref={modalRef}
        className={`modal modal-${size}`}
        onClick={(e) => e.stopPropagation()}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby="modal-title"
        aria-describedby="modal-description"
      >
        {/* Header with title and close button */}
        <div className="modal-header">
          {title && (
            <h2 id="modal-title" className="modal-title">
              {title}
            </h2>
          )}
          {showCloseButton && (
            <button
              className="modal-close"
              onClick={onClose}
              aria-label={closeLabel}
              type="button"
            >
              ×
            </button>
          )}
        </div>

        {/* Content */}
        <div id="modal-description" className="modal-body">
          {children}
        </div>

        {/* Footer */}
        {footer && (
          <div className="modal-footer">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
};

/**
 * Confirmation Modal - presentational confirm/cancel dialog.
 *
 * This is a controlled, presentational component: it renders the message and
 * the two buttons, and reports clicks through `onConfirm` / `onClose`. It does
 * not own the pending/error state — the caller (usually the `ConfirmProvider`)
 * drives `busy` and `error` so one dialog can both ask and then report progress.
 *
 * While `busy` is true the dialog cannot be dismissed (Escape and backdrop are
 * disabled, both buttons disabled), so an in-flight destructive action can't be
 * abandoned half-way, and `error` renders in a live region for retry.
 *
 * @param {boolean}  busy        an async confirm is in flight
 * @param {string}   busyText    label shown on the confirm button while busy
 * @param {string}   error       message to show in the dialog's alert region
 */
export const ConfirmModal = ({
  isOpen,
  onClose,
  onConfirm,
  title = 'Confirm Action',
  message,
  confirmText = 'Confirm',
  cancelText = 'Cancel',
  variant = 'primary', // 'primary', 'danger'
  busy = false,
  busyText = 'Working…',
  error = null,
}) => {
  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={title}
      size="sm"
      showCloseButton={false}
      closeOnBackdropClick={!busy}
      closeOnEscape={!busy}
    >
      <p style={{ marginBottom: error ? '12px' : '24px' }}>{message}</p>
      {error && (
        <p
          role="alert"
          className="confirm-error"
          style={{ marginBottom: '24px', color: 'var(--color-error)', fontWeight: 500 }}
        >
          {error}
        </p>
      )}
      <div className="modal-footer">
        <button
          className="btn btn-secondary"
          onClick={onClose}
          type="button"
          disabled={busy}
        >
          {cancelText}
        </button>
        <button
          className={`btn btn-${variant}`}
          onClick={onConfirm}
          type="button"
          disabled={busy}
          aria-busy={busy || undefined}
        >
          {busy ? busyText : confirmText}
        </button>
      </div>
    </Modal>
  );
};

export default Modal;
