// Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security

import React, { useState, useEffect } from 'react';
import apiClient from '../api/apiClient';
import { describeApiError } from '../utils/apiError';
import { logger } from '../utils/logger';
import './LostPeopleNotice.css';

/**
 * Offers to restore people who are named on detections but have no profile.
 *
 * Splitting a cluster used to leave them that way. Nothing is changed until the
 * button is pressed, and only for the people left ticked.
 */
const LostPeopleNotice = ({ onRestored }) => {
  const [people, setPeople] = useState([]);
  const [skipped, setSkipped] = useState(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const load = async () => {
    try {
      const { data } = await apiClient.get('/faces/lost-people');
      setPeople(data?.people || []);
    } catch (err) {
      logger.error('Error checking for missing people:', err);
    }
  };

  useEffect(() => { load(); }, []);

  const toggle = (name) => setSkipped(prev => {
    const next = new Set(prev);
    if (!next.delete(name)) next.add(name);
    return next;
  });

  const chosen = people.filter(person => !skipped.has(person.name));

  const restore = async () => {
    setBusy(true);
    setError(null);
    try {
      await apiClient.post('/faces/lost-people/restore', { names: chosen.map(p => p.name) });
      await load();
      onRestored();
    } catch (err) {
      setError(describeApiError(err, 'Could not restore these people. Please try again.'));
      // Refused when somebody chosen has since been restored elsewhere.
      await load();
    } finally {
      setBusy(false);
    }
  };

  if (people.length === 0) return null;

  return (
    <div className="lost-people">
      <h3>Some people are missing from this list</h3>
      <p>
        These names are on your detections but have no profile. Untick anyone you
        renamed or don&apos;t want back.
      </p>
      <ul>
        {people.map(person => (
          <li key={person.name}>
            <label>
              <input
                type="checkbox"
                checked={!skipped.has(person.name)}
                onChange={() => toggle(person.name)}
                disabled={busy}
              />
              {' '}{person.name}: {person.detections} detection{person.detections === 1 ? '' : 's'},
              {' '}{person.photos} photo{person.photos === 1 ? '' : 's'}
            </label>
          </li>
        ))}
      </ul>
      {error && <p role="alert">{error}</p>}
      <button type="button" className="btn btn-primary" onClick={restore}
        disabled={busy || chosen.length === 0}>
        {busy ? 'Restoring…' : `Restore ${chosen.length} ${chosen.length === 1 ? 'person' : 'people'}`}
      </button>
    </div>
  );
};

export default LostPeopleNotice;
