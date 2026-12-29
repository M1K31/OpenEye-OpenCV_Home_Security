// Copyright (c) 2025 Mikel Smart
// This file is part of OpenEye-OpenCV_Home_Security
/**
 * User Management Page
 * v3.11.1: Full user management with ecosystem integration
 * 
 * Features:
 * - List all users (admin only)
 * - Create new users
 * - Edit user profiles
 * - Change roles
 * - Link face profiles
 * - Manage camera permissions
 */
import React, { useState, useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import apiClient from '../api/apiClient';
import { logger } from '../utils/logger';
import './UserManagementPage.css';
import { describeApiError } from '../utils/apiError';
import { useConfirm } from '../context/ConfirmContext';
import Modal from '../components/Modal';

const UserManagementPage = () => {
  const navigate = useNavigate();
  const confirm = useConfirm();
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  // Shown inside the open dialog; the page's own banner is behind it.
  const [formError, setFormError] = useState(null);
  // A dialog stays open while it submits, so its answer has somewhere to go.
  const [submitting, setSubmitting] = useState(false);
  const latestLoad = useRef(0);
  const [currentUser, setCurrentUser] = useState(null);
  
  // Modal states
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [showEditModal, setShowEditModal] = useState(false);
  const [showPreferencesModal, setShowPreferencesModal] = useState(false);
  const [selectedUser, setSelectedUser] = useState(null);
  
  // Form state
  const [formData, setFormData] = useState({
    username: '',
    email: '',
    password: '',
    role: 'viewer',
    display_name: '',
    face_profile_name: ''
  });
  
  // Available face profiles
  const [faceProfiles, setFaceProfiles] = useState([]);
  
  // Load current user and all users on mount
  useEffect(() => {
    loadCurrentUser();
    loadUsers();
    loadFaceProfiles();
  }, []);
  
  const loadCurrentUser = async () => {
    try {
      const response = await apiClient.get('/users/me');
      setCurrentUser(response.data);
    } catch (err) {
      logger.error('Failed to load current user:', err);
    }
  };
  
  // `loading` covers the first load only, so a change to one user does not
  // replace the whole page with the spinner.
  const loadUsers = async () => {
    const thisLoad = ++latestLoad.current;
    try {
      const response = await apiClient.get('/users/', {
        params: { page: 1, page_size: 100, include_inactive: true }
      });
      // A slower, older answer must not replace a newer one.
      if (thisLoad !== latestLoad.current) return;
      setUsers(response.data.users || []);
      setError(null);
    } catch (err) {
      if (thisLoad !== latestLoad.current) return;
      setError('Failed to load users: ' + (describeApiError(err)));
    } finally {
      setLoading(false);
    }
  };
  
  const loadFaceProfiles = async () => {
    try {
      const response = await apiClient.get('/faces/people');
      const people = response.data?.data || response.data?.people || [];
      setFaceProfiles(people.map(p => p.name));
    } catch (err) {
      logger.error('Failed to load face profiles:', err);
    }
  };
  
  const handleCreateUser = async (e) => {
    e.preventDefault();
    if (submitting) return;
    setFormError(null);
    setSubmitting(true);
    try {
      await apiClient.post('/users/', formData);
      setShowCreateModal(false);
      resetForm();
      loadUsers();
    } catch (err) {
      setFormError('Failed to create user: ' + (describeApiError(err)));
    } finally {
      setSubmitting(false);
    }
  };
  
  const handleUpdateUser = async (e) => {
    e.preventDefault();
    if (submitting) return;
    setFormError(null);
    setSubmitting(true);
    try {
      await apiClient.put(`/users/${selectedUser.id}`, {
        username: formData.username,
        email: formData.email,
        display_name: formData.display_name,
        face_profile_name: formData.face_profile_name
      });
      setShowEditModal(false);
      resetForm();
      loadUsers();
    } catch (err) {
      setFormError('Failed to update user: ' + (describeApiError(err)));
    } finally {
      setSubmitting(false);
    }
  };
  
  const handleChangeRole = async (userId, newRole) => {
    try {
      await apiClient.patch(`/users/${userId}/role`, { role: newRole });
      loadUsers();
    } catch (err) {
      setError('Failed to change role: ' + (describeApiError(err)));
    }
  };
  
  const handleDeleteUser = async (userId, username) => {
    if (!(await confirm({
      title: 'Delete user?',
      message: `Are you sure you want to delete user "${username}"? This cannot be undone.`,
      confirmText: 'Delete',
      variant: 'danger',
    }))) {
      return;
    }
    
    try {
      await apiClient.delete(`/users/${userId}`);
      loadUsers();
    } catch (err) {
      setError('Failed to delete user: ' + (describeApiError(err)));
    }
  };
  
  const handleLinkFace = async (userId, profileName) => {
    try {
      if (profileName) {
        await apiClient.post(`/users/${userId}/link-face`, { face_profile_name: profileName });
      } else {
        await apiClient.delete(`/users/${userId}/link-face`);
      }
      loadUsers();
    } catch (err) {
      setError('Failed to link face: ' + (describeApiError(err)));
    }
  };
  
  const openEditModal = (user) => {
    setSelectedUser(user);
    setFormData({
      username: user.username,
      email: user.email || '',
      password: '',
      role: user.role,
      display_name: user.display_name || '',
      face_profile_name: user.face_profile_name || ''
    });
    setShowEditModal(true);
  };
  
  const resetForm = () => {
    setFormData({
      username: '',
      email: '',
      password: '',
      role: 'viewer',
      display_name: '',
      face_profile_name: ''
    });
    setSelectedUser(null);
    setFormError(null);
  };

  const closeModals = () => {
    if (submitting) return;
    setShowCreateModal(false);
    setShowEditModal(false);
    resetForm();
  };
  
  const getRoleBadgeClass = (role) => {
    switch (role) {
      case 'admin': return 'role-badge admin';
      case 'user': return 'role-badge user';
      default: return 'role-badge viewer';
    }
  };
  
  const isAdmin = currentUser?.role === 'admin';
  
  if (loading) {
    return (
      <div className="user-management-page">
        <div className="loading-container">
          <div className="loading-spinner"></div>
          <p>Loading users...</p>
        </div>
      </div>
    );
  }
  
  return (
    <div className="user-management-page">
      <header className="page-header">
        <div className="header-content">
          <h1>User Management</h1>
          <p className="subtitle">Manage users, roles, and permissions</p>
        </div>
        {isAdmin && (
          <button 
            className="btn btn-primary"
            onClick={() => setShowCreateModal(true)}
          >
            + Add User
          </button>
        )}
      </header>
      
      {error && (
        <div className="error-banner">
          <span>{error}</span>
          <button onClick={() => setError(null)}>×</button>
        </div>
      )}
      
      <div className="users-grid">
        {users.map(user => (
          <div key={user.id} className={`user-card ${!user.is_active ? 'inactive' : ''}`}>
            <div className="user-avatar">
              {user.avatar_url ? (
                <img src={user.avatar_url} alt={user.username} />
              ) : (
                <span className="avatar-placeholder">
                  {(user.display_name || user.username).charAt(0).toUpperCase()}
                </span>
              )}
              {user.face_profile_name && (
                <span className="face-linked-badge" title="Face profile linked">👤</span>
              )}
            </div>
            
            <div className="user-info">
              <h3>{user.display_name || user.username}</h3>
              <p className="username">@{user.username}</p>
              {user.email && <p className="email">{user.email}</p>}
              
              <div className="user-meta">
                <span className={getRoleBadgeClass(user.role)}>{user.role}</span>
                {user.two_factor_enabled && (
                  <span className="badge-2fa" title="2FA Enabled">🔐</span>
                )}
                {user.synced_from && (
                  <span className="badge-synced" title={`Synced from ${user.synced_from}`}>↔️</span>
                )}
                {!user.is_active && (
                  <span className="badge-inactive">Inactive</span>
                )}
              </div>
              
              {user.face_profile_name && (
                <p className="face-link">
                  Face: <strong>{user.face_profile_name}</strong>
                </p>
              )}
              
              {user.last_login && (
                <p className="last-login">
                  Last login: {new Date(user.last_login).toLocaleString()}
                </p>
              )}
            </div>
            
            {isAdmin && user.id !== currentUser?.id && (
              <div className="user-actions">
                <button 
                  className="btn btn-sm btn-secondary"
                  onClick={() => openEditModal(user)}
                >
                  Edit
                </button>
                <select 
                  value={user.role}
                  onChange={(e) => handleChangeRole(user.id, e.target.value)}
                  className="role-select"
                >
                  <option value="admin">Admin</option>
                  <option value="user">User</option>
                  <option value="viewer">Viewer</option>
                </select>
                <button 
                  className="btn btn-sm btn-danger"
                  onClick={() => handleDeleteUser(user.id, user.username)}
                >
                  Delete
                </button>
              </div>
            )}
            
            {user.id === currentUser?.id && (
              <div className="user-actions">
                <button 
                  className="btn btn-sm btn-secondary"
                  onClick={() => navigate('/profile')}
                >
                  My Profile
                </button>
              </div>
            )}
          </div>
        ))}
      </div>
      
      {/* Create User Modal */}
      {showCreateModal && (
        <Modal isOpen onClose={closeModals} title="Create New User" closeOnBackdropClick={false}>
          <div>
            <form onSubmit={handleCreateUser}>
              <div className="form-group">
                <label htmlFor="user-form-1">Username *</label>
                <input
                  id="user-form-1"
                  type="text"
                  value={formData.username}
                  onChange={(e) => setFormData({...formData, username: e.target.value})}
                  required
                  minLength={3}
                />
              </div>
              <div className="form-group">
                <label htmlFor="user-form-2">Email</label>
                <input
                  id="user-form-2"
                  type="email"
                  value={formData.email}
                  onChange={(e) => setFormData({...formData, email: e.target.value})}
                />
              </div>
              <div className="form-group">
                <label htmlFor="user-form-3">Password *</label>
                <input
                  id="user-form-3"
                  type="password"
                  autoComplete="new-password"
                  value={formData.password}
                  onChange={(e) => setFormData({...formData, password: e.target.value})}
                  required
                  minLength={8}
                />
                <small>At least 8 characters, with upper and lower case letters, a number and a symbol</small>
              </div>
              <div className="form-group">
                <label htmlFor="user-form-4">Display Name</label>
                <input
                  id="user-form-4"
                  type="text"
                  value={formData.display_name}
                  onChange={(e) => setFormData({...formData, display_name: e.target.value})}
                  placeholder="Friendly display name"
                />
              </div>
              <div className="form-group">
                <label htmlFor="user-form-5">Role</label>
                <select
                  id="user-form-5"
                  value={formData.role}
                  onChange={(e) => setFormData({...formData, role: e.target.value})}
                >
                  <option value="viewer">Viewer (Read-only)</option>
                  <option value="user">User (Can control cameras)</option>
                  <option value="admin">Admin (Full access)</option>
                </select>
              </div>
              <div className="form-group">
                <label htmlFor="user-form-6">Link Face Profile</label>
                <select
                  id="user-form-6"
                  value={formData.face_profile_name}
                  onChange={(e) => setFormData({...formData, face_profile_name: e.target.value})}
                >
                  <option value="">-- No face profile --</option>
                  {faceProfiles.map(name => (
                    <option key={name} value={name}>{name}</option>
                  ))}
                </select>
                <small>Link to a face recognition profile for automatic detection</small>
              </div>
              {formError && <p role="alert" className="form-error">{formError}</p>}
              <div className="modal-actions">
                <button type="button" className="btn btn-secondary" onClick={closeModals} disabled={submitting}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  {submitting ? 'Creating…' : 'Create User'}
                </button>
              </div>
            </form>
          </div>
        </Modal>
      )}
      
      {/* Edit User Modal */}
      {showEditModal && selectedUser && (
        <Modal isOpen onClose={closeModals} title={`Edit User: ${selectedUser.username}`} closeOnBackdropClick={false}>
          <div>
            <form onSubmit={handleUpdateUser}>
              <div className="form-group">
                <label htmlFor="user-form-7">Username</label>
                <input
                  id="user-form-7"
                  type="text"
                  value={formData.username}
                  onChange={(e) => setFormData({...formData, username: e.target.value})}
                  required
                />
              </div>
              <div className="form-group">
                <label htmlFor="user-form-8">Email</label>
                <input
                  id="user-form-8"
                  type="email"
                  value={formData.email}
                  onChange={(e) => setFormData({...formData, email: e.target.value})}
                />
              </div>
              <div className="form-group">
                <label htmlFor="user-form-9">Display Name</label>
                <input
                  id="user-form-9"
                  type="text"
                  value={formData.display_name}
                  onChange={(e) => setFormData({...formData, display_name: e.target.value})}
                  placeholder="Friendly display name"
                />
              </div>
              <div className="form-group">
                <label htmlFor="user-form-10">Link Face Profile</label>
                <select
                  id="user-form-10"
                  value={formData.face_profile_name}
                  onChange={(e) => setFormData({...formData, face_profile_name: e.target.value})}
                >
                  <option value="">-- No face profile --</option>
                  {faceProfiles.map(name => (
                    <option key={name} value={name}>{name}</option>
                  ))}
                </select>
              </div>
              {formError && <p role="alert" className="form-error">{formError}</p>}
              <div className="modal-actions">
                <button type="button" className="btn btn-secondary" onClick={closeModals} disabled={submitting}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  {submitting ? 'Saving…' : 'Save Changes'}
                </button>
              </div>
            </form>
          </div>
        </Modal>
      )}
      
      {/* Info Panel */}
      <div className="info-panel">
        <h3>User Roles</h3>
        <ul>
          <li><strong>Admin:</strong> Full system access. Can manage users, cameras, and all settings.</li>
          <li><strong>User:</strong> Can view and control cameras, manage their own settings and face profiles.</li>
          <li><strong>Viewer:</strong> Read-only access. Can view camera feeds and recordings.</li>
        </ul>
        <h3>Face Profile Linking</h3>
        <p>
          Link a user account to a face recognition profile to enable:
        </p>
        <ul>
          <li>Automatic detection when the user is on camera</li>
          <li>Personalized notifications when the user arrives home</li>
          <li>Home presence detection for automations</li>
          <li>User-specific event routing to devices</li>
        </ul>
      </div>
    </div>
  );
};

export default UserManagementPage;
