// Copyright (c) 2025 Mikel Smart
// This file is part of OpenEye-OpenCV_Home_Security

import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor, act, within } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import apiClient from '../../api/apiClient';
import { ConfirmProvider } from '../../context/ConfirmContext';
import RecordingsPage from '../RecordingsPage';

vi.mock('../../api/apiClient', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));

const event = (id) => ({
  id, camera_id: `cam-${id}`, snapshot_path: `s${id}.jpg`, timestamp: '2026-12-01T10:00:00',
});
const failure = (status) => Object.assign(new Error('failed'), { response: { status } });

let recordings; // answer to /recordings/
let events; // answers to /motion-events/, in order; the last one repeats
let requests;
let scroll;

beforeEach(() => {
  requests = [];
  recordings = [];
  vi.stubGlobal('IntersectionObserver', class {
    constructor(callback) { scroll = () => callback([{ isIntersecting: true }]); }
    observe() {}
    unobserve() {}
    disconnect() {}
  });
  apiClient.get.mockImplementation(async (url) => {
    if (url.startsWith('/recordings/')) return { data: recordings };
    if (!url.startsWith('/motion-events/')) return { data: [] };
    requests.push(new URLSearchParams(url.split('?')[1]).get('page'));
    const answer = events.length > 1 ? events.shift() : events[0];
    if (answer instanceof Error) throw answer;
    return { data: await answer };
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const page = (list, hasMore = false) => ({ events: list, total: 40, has_more: hasMore });
const selected = (n) => screen.findByText(`Select All (${n} selected)`);

async function openSnapshots() {
  render(<MemoryRouter><ConfirmProvider><RecordingsPage /></ConfirmProvider></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: /Snapshots/ }));
}

async function deleteAll(count) {
  await selected(0);
  fireEvent.click(screen.getByRole('switch'));
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(`Delete Selected \\(${count}\\)`) }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
}

describe('snapshots that cannot be loaded', () => {
  it('shows an error that can be retried, not an empty collection', async () => {
    events = [failure(500), page([event(1)])];
    await openSnapshots();

    expect(await screen.findByRole('alert')).toHaveTextContent('Failed to load snapshots');
    expect(screen.queryByText(/No snapshots found/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await selected(0);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('keeps the rows that were not deleted when the reload fails', async () => {
    events = [page([event(1), event(2)]), failure(500)];
    apiClient.delete.mockImplementation(async (url) => {
      if (url.endsWith('/2')) throw failure(500);
    });
    await openSnapshots();
    await deleteAll(2);

    expect(await screen.findByText(/1\/2 deleted/)).toBeInTheDocument();
    expect(screen.getByText('Failed to load snapshots')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Snapshots \(1\)/ })).toBeInTheDocument();
  });
});

describe('batch delete', () => {
  it('counts an item that is already gone as deleted', async () => {
    events = [page([event(1)]), page([])];
    apiClient.delete.mockRejectedValue(failure(404));
    await openSnapshots();
    await deleteAll(1);

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(await screen.findByText(/No snapshots found/)).toBeInTheDocument();
  });
});

describe('recordings, which have a recording_id instead of an id', () => {
  it('are selected and removed by it', async () => {
    recordings = [{ recording_id: 42, camera_id: 'cam', timestamp: '2026-12-01T10:00:00' }];
    apiClient.delete.mockResolvedValue({});
    render(<MemoryRouter><ConfirmProvider><RecordingsPage /></ConfirmProvider></MemoryRouter>);
    await screen.findByRole('button', { name: /Videos \(1\)/ });
    apiClient.get.mockRejectedValue(failure(500)); // the reload after the delete fails

    await deleteAll(1);
    expect(await screen.findByRole('button', { name: /Videos \(0\)/ })).toBeInTheDocument();
    expect(apiClient.delete).toHaveBeenCalledWith('/recordings/42');
  });
});

describe('selection', () => {
  it('deletes a snapshot by its own id, not by the recording it belongs to', async () => {
    events = [page([{ ...event(1), recording_id: 42 }]), page([])];
    apiClient.delete.mockResolvedValue({});
    await openSnapshots();
    await deleteAll(1);
    await waitFor(() => expect(apiClient.delete).toHaveBeenCalledTimes(1));
    expect(apiClient.delete).toHaveBeenCalledWith('/motion-events/1');
  });

  it('is cleared when the tab or a filter changes', async () => {
    recordings = [{ recording_id: 1, camera_id: 'cam' }];
    events = [page([event(1)])];
    render(<MemoryRouter><ConfirmProvider><RecordingsPage /></ConfirmProvider></MemoryRouter>);
    await selected(0);
    fireEvent.click(screen.getByRole('switch'));
    await selected(1);

    fireEvent.click(screen.getByRole('button', { name: /Snapshots/ }));
    await selected(0);
    expect(screen.queryByRole('button', { name: /Delete Selected/ })).toBeNull();

    fireEvent.click(screen.getByRole('switch'));
    await selected(1);
    fireEvent.change(screen.getByPlaceholderText('Enter person name...'), { target: { value: 'Sam' } });
    await selected(0);
  });
});

it('a delete that finishes on another tab does not disturb that tab', async () => {
  recordings = [{ recording_id: 1, camera_id: 'cam' }];
  let finishDelete;
  let answerSnapshots;
  apiClient.delete.mockReturnValue(new Promise((resolve) => { finishDelete = resolve; }));
  events = [new Promise((resolve) => { answerSnapshots = resolve; })];
  render(<MemoryRouter><ConfirmProvider><RecordingsPage /></ConfirmProvider></MemoryRouter>);
  await selected(0);
  fireEvent.click(screen.getAllByRole('button', { name: 'Delete' })[0]);
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(apiClient.delete).toHaveBeenCalled());

  fireEvent.click(screen.getByRole('button', { name: /Snapshots/ }));
  await act(async () => finishDelete({}));
  await act(async () => answerSnapshots(page([event(1)])));
  expect(await screen.findByRole('button', { name: /Snapshots \(1\)/ })).toBeInTheDocument();
});

describe('scrolling', () => {
  it('ignores an answer for filters that are no longer chosen', async () => {
    let answerLate;
    events = [
      page([event(1)], true),
      new Promise((resolve) => { answerLate = resolve; }),
      page([event(3)], true),
      page([event(4)], true),
    ];
    await openSnapshots();
    await screen.findByRole('button', { name: /Snapshots \(1\)/ });
    await act(async () => scroll());

    fireEvent.change(screen.getByPlaceholderText('Enter person name...'), { target: { value: 'Sam' } });
    await waitFor(() => expect(requests).toEqual(['1', '2', '1']));
    await act(async () => answerLate(page([event(2)], true)));
    expect(screen.getByRole('button', { name: /Snapshots \(1\)/ })).toBeInTheDocument();

    await act(async () => scroll());
    expect(requests).toEqual(['1', '2', '1', '2']);
  });

  it('asks for each page once, and for the same page after a failure', async () => {
    events = [page([event(1)], true), page([event(2)], true), failure(500), page([event(1)], true)];
    await openSnapshots();
    await screen.findByRole('button', { name: /Snapshots \(1\)/ });

    await act(async () => scroll());
    await screen.findByRole('button', { name: /Snapshots \(2\)/ });
    await act(async () => scroll());
    await screen.findByRole('alert');
    // The rows stay, and a failing server is not asked again until the user retries.
    expect(screen.getByRole('button', { name: /Snapshots \(2\)/ })).toBeInTheDocument();
    await act(async () => scroll());
    expect(requests).toEqual(['1', '2', '3']);
  });
});
