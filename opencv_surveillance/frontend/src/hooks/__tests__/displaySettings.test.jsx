// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { act, cleanup, renderHook } from '@testing-library/react';
import apiClient from '../../api/apiClient';
import { useDisplayMode } from '../useDisplayMode';
import { applyUiSettings } from '../../utils/uiSettings';

vi.mock('../../api/apiClient', () => ({ default: { get: vi.fn() } }));

const cameras = ['a', 'b', 'c'];

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

async function display(settings, list = cameras) {
  apiClient.get.mockResolvedValue({ data: settings });
  const hook = renderHook(({ items }) => useDisplayMode(items), { initialProps: { items: list } });
  await act(async () => {});
  return hook;
}

describe('display mode', () => {
  it.each(['grid', 'vertical', 'horizontal'])('%s shows every camera', async (mode) => {
    const { result } = await display({ display_mode: mode });
    expect(result.current.mode).toBe(mode);
    expect(result.current.visible).toEqual(cameras);
  });

  it('cycles through the cameras on the saved interval, and can be paused', async () => {
    const { result } = await display({ display_mode: 'cycle', cycle_interval: 3 });
    const after = (ms) => { act(() => { vi.advanceTimersByTime(ms); }); return result.current.visible; };
    expect(result.current.visible).toEqual(['a']);
    expect(after(2999)).toEqual(['a']);
    expect(after(1)).toEqual(['b']);
    expect(after(6000)).toEqual(['a']);
    act(() => result.current.togglePaused());
    expect(after(9000)).toEqual(['a']);
  });

  it('survives a camera being removed while cycling', async () => {
    const { result, rerender } = await display({ display_mode: 'cycle', cycle_interval: 1 });
    act(() => { vi.advanceTimersByTime(2000); });
    expect(result.current.visible).toEqual(['c']);
    rerender({ items: ['a', 'b'] });
    expect(result.current.visible).toEqual(['a']);
    rerender({ items: [] });
    expect(result.current.visible).toEqual([]);
  });
});

it('accessibility settings switch off as well as on', () => {
  const classes = document.documentElement.classList;
  applyUiSettings({ reduce_motion: true, use_8pt_grid: true, enhanced_touch_targets: true, show_focus_indicators: false });
  expect([...classes].sort()).toEqual(['enhanced-touch-targets', 'hide-focus-indicators', 'reduce-motion', 'use-8pt-grid']);
  applyUiSettings({ reduce_motion: false });
  expect(classes).toHaveLength(0);
});
