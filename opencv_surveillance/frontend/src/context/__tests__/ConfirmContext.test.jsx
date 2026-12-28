// Copyright (c) 2025 Mikel Smart
// This file is part of OpenEye-OpenCV_Home_Security
//
// The one shared confirm dialog replaces ~19 native window.confirm() prompts.
// These tests pin the behaviour the call sites rely on: an awaited boolean that
// is true only on confirm, a named title/message, a danger default, and — for
// destructive actions that own their own network call — an in-flight state that
// disables both buttons and surfaces a failure inline for retry instead of
// resolving.

import { describe, it, expect, afterEach, vi } from 'vitest';
import {
  render, screen, cleanup, fireEvent, waitFor, act,
} from '@testing-library/react';
import React, { useState } from 'react';
import { ConfirmProvider, useConfirm } from '../ConfirmContext';
import { useEscapeToClose } from '../../hooks/useEscapeToClose';

afterEach(cleanup);

function Harness({ options }) {
  const confirm = useConfirm();
  const [result, setResult] = useState('idle');
  return (
    <>
      <button type="button" onClick={async () => setResult(String(await confirm(options)))}>
        trigger
      </button>
      <div data-testid="result">{result}</div>
    </>
  );
}

function open(options) {
  render(
    <ConfirmProvider>
      <Harness options={options} />
    </ConfirmProvider>
  );
  fireEvent.click(screen.getByText('trigger'));
}

const result = () => screen.getByTestId('result').textContent;

describe('useConfirm resolves a boolean', () => {
  it('resolves true when the confirm button is pressed', async () => {
    open({ title: 'Delete user?', message: 'This cannot be undone.', confirmText: 'Delete' });

    expect(await screen.findByText('Delete user?')).toBeInTheDocument();
    expect(screen.getByText('This cannot be undone.')).toBeInTheDocument();
    // The dialog declares the rest of the page unavailable (audit I-1).
    expect(screen.getByRole('dialog')).toHaveAttribute('aria-modal', 'true');

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(result()).toBe('true'));
  });

  it('resolves false when cancelled', async () => {
    open({ message: 'Sure?' });
    await screen.findByText('Sure?');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(result()).toBe('false'));
  });

  it('resolves false on Escape', async () => {
    open({ message: 'Sure?' });
    await screen.findByText('Sure?');
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(result()).toBe('false'));
  });

  it('defaults to the danger variant', async () => {
    open({ message: 'Sure?' });
    const confirmBtn = await screen.findByRole('button', { name: 'Confirm' });
    expect(confirmBtn).toHaveClass('btn-danger');
  });
});

describe('an async onConfirm drives the in-flight state', () => {
  it('disables both buttons and shows the busy label while it runs', async () => {
    let settle;
    const onConfirm = vi.fn(() => new Promise((resolve) => { settle = resolve; }));
    open({ message: 'Delete 5 items?', confirmText: 'Delete', busyText: 'Deleting…', onConfirm });

    await screen.findByText('Delete 5 items?');
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));

    const busyBtn = await screen.findByRole('button', { name: 'Deleting…' });
    expect(busyBtn).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    expect(result()).toBe('idle'); // not resolved while in flight

    await act(async () => { settle(); });
    await waitFor(() => expect(result()).toBe('true'));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it('ignores a second confirm while an action is in flight', async () => {
    let settleFirst;
    const onConfirm = () => new Promise((resolve) => { settleFirst = resolve; });

    function Multi() {
      const confirm = useConfirm();
      const [log, setLog] = useState('');
      return (
        <>
          <button type="button" onClick={async () => {
            const r = await confirm({ message: 'first', confirmText: 'Go', onConfirm });
            setLog((l) => `${l}A${r}`);
          }}>a</button>
          <button type="button" onClick={async () => {
            const r = await confirm({ message: 'second' });
            setLog((l) => `${l}B${r}`);
          }}>b</button>
          <div data-testid="log">{log}</div>
        </>
      );
    }

    render(<ConfirmProvider><Multi /></ConfirmProvider>);
    fireEvent.click(screen.getByText('a'));
    await screen.findByText('first');
    fireEvent.click(screen.getByRole('button', { name: 'Go' })); // enter busy state

    fireEvent.click(screen.getByText('b')); // second call while busy
    await waitFor(() => expect(screen.getByTestId('log')).toHaveTextContent('Bfalse'));
    // The first dialog is untouched — not replaced by the second request.
    expect(screen.getByText('first')).toBeInTheDocument();

    await act(async () => { settleFirst(); });
    await waitFor(() => expect(screen.getByTestId('log')).toHaveTextContent('Atrue'));
  });

  it('shows the thrown message in an alert and stays open for retry', async () => {
    let reject;
    const onConfirm = vi.fn(() => new Promise((_, rej) => { reject = rej; }));
    open({ message: 'Delete 5 items?', confirmText: 'Delete', onConfirm });

    await screen.findByText('Delete 5 items?');
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await screen.findByText('Working…'); // busy label (default)

    await act(async () => { reject(new Error('3/5 deleted — 2 could not be removed.')); });

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('3/5 deleted');
    // Dialog stays open, promise unresolved, confirm button usable again.
    expect(result()).toBe('idle');
    expect(screen.getByRole('button', { name: 'Delete' })).toBeEnabled();
  });
});

describe('wiring guard', () => {
  it('throws when used outside a ConfirmProvider', () => {
    const Bare = () => { useConfirm(); return null; };
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
    expect(() => render(<Bare />)).toThrow(/within a <ConfirmProvider>/);
    spy.mockRestore();
  });
});

describe('Escape belongs to the dialog on top', () => {
  function Settings({ onClose, options }) {
    useEscapeToClose(onClose);
    return <Harness options={options} />;
  }

  const openOver = (options) => {
    const onClose = vi.fn();
    render(<ConfirmProvider><Settings onClose={onClose} options={options} /></ConfirmProvider>);
    fireEvent.click(screen.getByText('trigger'));
    return onClose;
  };

  it('cancels the confirmation and leaves the dialog underneath open', async () => {
    const onClose = openOver({ message: 'Delete zone?' });
    await screen.findByText('Delete zone?');

    fireEvent.keyDown(document.body, { key: 'Escape' });
    await waitFor(() => expect(result()).toBe('false'));
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('closes nothing while an action is running', async () => {
    let finish;
    const onClose = openOver({
      message: 'Delete zone?',
      confirmText: 'Delete',
      onConfirm: () => new Promise((resolve) => { finish = resolve; }),
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }));

    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    expect(result()).toBe('idle');

    await act(async () => finish());
    expect(result()).toBe('true');
  });
});
