// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
import { describe, expect, it } from 'vitest';
import apiClient from '../apiClient';

const load = async (data) => {
  const adapter = async (config) => ({ data, status: 200, statusText: 'OK', headers: {}, config });
  return (await apiClient.get('/automations/', { adapter })).data;
};

describe('server timestamps', () => {
  it('are marked as UTC, and settings a person typed are left alone', async () => {
    const typed = { message: '2026-12-29T09:00:00', nested: ['2026-12-29T09:00:00'] };
    const data = await load({
      rules: [{ created_at: '2026-12-29T09:00:00', actions: [{ type: 'notification', config: typed }] }]
    });
    expect(data.rules[0].created_at).toBe('2026-12-29T09:00:00Z');
    expect(data.rules[0].actions[0].config).toEqual(typed);
  });
});
