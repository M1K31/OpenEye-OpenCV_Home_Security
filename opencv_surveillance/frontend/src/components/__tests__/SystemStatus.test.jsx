// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import React from 'react';
import axios from 'axios';
import { API_CONFIG } from '../../config';
import SystemStatus from '../SystemStatus';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it.each([
  ['System Online', () => Promise.resolve({ data: { status: 'degraded' } })],
  ['System Unhealthy', () => Promise.reject({ response: { status: 503 } })],
  ['Server Unreachable', () => Promise.reject(new Error('Network Error'))],
])('reports "%s"', async (label, answer) => {
  vi.spyOn(axios, 'get').mockImplementation(answer);
  render(<SystemStatus />);
  expect(await screen.findByText(label)).toBeInTheDocument();
});

it('asks the server the rest of the app uses', async () => {
  const usual = API_CONFIG.baseURL;
  API_CONFIG.baseURL = 'https://cameras.example/api';
  const get = vi.spyOn(axios, 'get').mockResolvedValue({});
  render(<SystemStatus />);
  await screen.findByText('System Online');
  API_CONFIG.baseURL = usual;
  expect(get.mock.calls[0][0]).toBe('https://cameras.example/api/health');
});
