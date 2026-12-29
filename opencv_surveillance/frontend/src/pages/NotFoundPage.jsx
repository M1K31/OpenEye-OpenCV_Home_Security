// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security
import React from 'react';
import { Link } from 'react-router-dom';

const NotFoundPage = () => (
  <div style={{ textAlign: 'center', padding: 'var(--spacing-2xl, 48px)' }}>
    <h1>Page Not Found</h1>
    <p>There is no page at this address.</p>
    <Link to="/" className="btn btn-primary">Go to Dashboard</Link>
  </div>
);

export default NotFoundPage;
