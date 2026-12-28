// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
import { useEffect, useState } from 'react';
import apiClient from '../api/apiClient';
import { logger } from '../utils/logger';

/**
 * Arrange the dashboard by the Display Mode and Cycle Interval settings.
 *
 * In cycle mode `visible` holds one camera, which changes on the interval
 * unless paused. In every other mode it holds all of them.
 */
export function useDisplayMode(cameras) {
  const [mode, setMode] = useState('grid');
  const [seconds, setSeconds] = useState(5);
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    let current = true;
    apiClient.get('/settings')
      .then(({ data }) => {
        if (!current) return;
        setMode(data?.display_mode || 'grid');
        setSeconds(Number(data?.cycle_interval) || 5);
      })
      .catch((err) => logger.error('Could not load the display mode:', err));
    return () => { current = false; };
  }, []);

  const cycling = mode === 'cycle' && cameras.length > 1;

  useEffect(() => {
    if (!cycling || paused) return undefined;
    const timer = setInterval(() => setIndex((i) => i + 1), seconds * 1000);
    return () => clearInterval(timer);
  }, [cycling, paused, seconds]);

  // Wrapped here rather than in the timer, so removing a camera is harmless.
  const position = cameras.length ? index % cameras.length : 0;

  return {
    mode,
    cycling,
    paused,
    togglePaused: () => setPaused((p) => !p),
    position,
    visible: cycling ? [cameras[position]] : cameras,
  };
}

export default useDisplayMode;
