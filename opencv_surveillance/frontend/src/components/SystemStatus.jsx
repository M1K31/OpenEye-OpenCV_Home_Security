// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
import React, { useEffect, useState } from 'react';
import axios from 'axios';
import { API_CONFIG } from '../config';

const CHECK_EVERY_MS = 30000;

/**
 * Header status, read from the server's health check.
 *
 * "degraded" means an optional feature is not installed. That is a supported
 * setup, so it is not shown as a fault.
 */
const SystemStatus = () => {
  const [label, setLabel] = useState('Checking…');

  useEffect(() => {
    let current = true;
    const check = async () => {
      let next = 'System Online';
      try {
        // Plain axios: the API client retries, which would delay bad news.
        await axios.get(`${API_CONFIG.baseURL}/health`, { timeout: 10000 });
      } catch (err) {
        next = err.response ? 'System Unhealthy' : 'Server Unreachable';
      }
      if (current) setLabel(next);
    };
    check();
    const timer = setInterval(check, CHECK_EVERY_MS);
    return () => { current = false; clearInterval(timer); };
  }, []);

  return <span className="system-status" role="status">{label}</span>;
};

export default SystemStatus;
