import { useEffect, useState, type FormEvent } from 'react'
import { Activity, LogOut, ShieldCheck, UserPlus, Users } from 'lucide-react'
import {
  api,
  ApiError,
  type AuthUser,
  type HealthResponse,
  type UserRole,
} from './api'

type AdminPanelProps = {
  token: string
  user: AuthUser
  onSignOut: () => void
  onNotice: (message: string) => void
}

export default function AdminPanel({ token, user, onSignOut, onNotice }: AdminPanelProps) {
  const isAdmin = user.role === 'ADMIN'
  const canUpload = ['ADMIN', 'STAFF', 'FACULTY'].includes(user.role)
  const canReview = ['ADMIN', 'STAFF'].includes(user.role)
  const canViewGraph = user.role !== 'STUDENT'
  const portalLabel = user.role === 'STUDENT' ? 'Student portal' : 'Department portal'

  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [users, setUsers] = useState<AuthUser[]>([])
  const [busy, setBusy] = useState(false)

  // New user form
  const [newUsername, setNewUsername] = useState('')
  const [newDisplayName, setNewDisplayName] = useState('')
  const [newRole, setNewRole] = useState<UserRole>('STUDENT')
  const [newRoll, setNewRoll] = useState('')
  const [newPassword, setNewPassword] = useState('')

  async function refreshAdminData() {
    api.health().then(setHealth).catch(() => {})
    if (!isAdmin) return
    try {
      const uList = await api.listUsers(token)
      setUsers(uList)
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Failed to load admin data.')
    }
  }

  useEffect(() => {
    void refreshAdminData()
  }, [token, isAdmin])

  async function handleCreateUser(e: FormEvent) {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    try {
      await api.createUser(token, {
        username: newUsername.trim(),
        password: newPassword,
        display_name: newDisplayName.trim(),
        role: newRole,
        roll_number: newRole === 'STUDENT' ? newRoll.trim() : null,
      })
      setNewUsername('')
      setNewDisplayName('')
      setNewRoll('')
      setNewPassword('')
      onNotice('User account created.')
      await refreshAdminData()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Could not create user.')
    } finally {
      setBusy(false)
    }
  }

  async function handleToggleActive(target: AuthUser) {
    if (busy) return
    setBusy(true)
    try {
      await api.updateUser(token, target.id, { active: !target.active })
      onNotice(`${target.username} ${!target.active ? 'enabled' : 'disabled'}.`)
      await refreshAdminData()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Could not update user.')
    } finally {
      setBusy(false)
    }
  }

  async function handleToggleVerified(target: AuthUser) {
    if (busy) return
    setBusy(true)
    try {
      await api.updateUser(token, target.id, { identity_verified: !target.identity_verified })
      onNotice(
        !target.identity_verified
          ? `Student identity verified for ${target.username} (${target.roll_number || 'no roll'}).`
          : `Student identity verification revoked for ${target.username}.`,
      )
      await refreshAdminData()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Could not update student verification.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="settings-stack">
      <div className="page-heading compact">
        <div>
          <div className="eyebrow">ACCOUNT &amp; ACCESS</div>
          <h1>Settings</h1>
          <p>Account details, system status{isAdmin ? ', and user management' : ''}.</p>
        </div>
      </div>

      <div className="settings-grid">
        <section className="panel settings-panel">
          <div className="settings-symbol"><ShieldCheck size={25}/></div>
          <h2>{portalLabel}</h2>
          <p>Your permissions and access scope for this workspace.</p>
          <div className="setting-detail"><span>Display name</span><strong>{user.display_name}</strong></div>
          <div className="setting-detail"><span>Username</span><strong>@{user.username}</strong></div>
          <div className="setting-detail"><span>Role</span><strong>{user.role}</strong></div>
          {user.roll_number && <div className="setting-detail"><span>Roll number</span><strong>{user.roll_number}</strong></div>}
          {user.role === 'STUDENT' && (
            <div className="setting-detail">
              <span>Identity verification</span>
              <strong>{user.identity_verified ? 'Verified' : 'Pending admin verification'}</strong>
            </div>
          )}
          <div className="setting-detail"><span>Upload documents</span><strong>{canUpload ? 'Allowed' : 'Restricted'}</strong></div>
          <div className="setting-detail"><span>Review &amp; audit log</span><strong>{canReview ? 'Allowed' : 'Restricted'}</strong></div>
          <div className="setting-detail"><span>Knowledge graph</span><strong>{canViewGraph ? 'Allowed' : 'Restricted'}</strong></div>
          <div className="setting-detail"><span>Permanent delete &amp; users</span><strong>{isAdmin ? 'Allowed (Admin)' : 'Admin only'}</strong></div>
          <div style={{ marginTop: 22 }}>
            <button type="button" className="secondary-button" onClick={onSignOut}><LogOut size={16}/> Sign out</button>
          </div>
        </section>

        <section className="panel settings-panel">
          <div className="settings-symbol"><Activity size={25}/></div>
          <h2>System Status</h2>
          <p>Current service and processing queue status.</p>
          <div className="setting-detail"><span>Service</span><strong>{health?.status ?? 'Checking…'}</strong></div>
          <div className="setting-detail"><span>Database</span><strong>{health?.database ?? '—'}</strong></div>
          <div className="setting-detail"><span>Document processing</span><strong>{health ? (health.intelligence_ready ? 'Ready' : 'Degraded') : '—'}</strong></div>
          <div className="setting-detail"><span>Queued jobs</span><strong>{health ? health.worker_queue.queued_jobs : '—'}</strong></div>
          <div className="setting-detail"><span>Active jobs</span><strong>{health ? health.worker_queue.active_jobs : '—'}</strong></div>
        </section>
      </div>

      {isAdmin && (
        <section className="panel admin-section">
          <div className="section-title">
            <div><h2><Users size={16} style={{ verticalAlign: -2, marginRight: 6 }}/> User Management</h2><p>Create and manage Admin, Faculty, Staff, Viewer, and Student accounts.</p></div>
          </div>
          <form className="user-create-form" onSubmit={e => void handleCreateUser(e)}>
            <input placeholder="Username" value={newUsername} onChange={e => setNewUsername(e.target.value)} required/>
            <input placeholder="Full name" value={newDisplayName} onChange={e => setNewDisplayName(e.target.value)} required/>
            <select value={newRole} onChange={e => setNewRole(e.target.value as UserRole)}>
              <option value="STUDENT">STUDENT</option>
              <option value="VIEWER">VIEWER</option>
              <option value="FACULTY">FACULTY</option>
              <option value="STAFF">STAFF</option>
              <option value="ADMIN">ADMIN</option>
            </select>
            {newRole === 'STUDENT' && (
              <input placeholder="Roll number" value={newRoll} onChange={e => setNewRoll(e.target.value)} required/>
            )}
            <input type="password" placeholder="Password (8+ chars)" value={newPassword} onChange={e => setNewPassword(e.target.value)} required minLength={8}/>
            <button className="primary-button compact-btn" type="submit" disabled={busy}><UserPlus size={15}/> Create user</button>
          </form>
          <div className="table-scroll" style={{ marginTop: 14 }}>
            <table className="doc-table">
              <thead><tr><th>USER</th><th>ROLE</th><th>ROLL NUMBER</th><th>IDENTITY</th><th>STATUS</th><th>ACTION</th></tr></thead>
              <tbody>
                {users.map(u => (
                  <tr key={u.id}>
                    <td><span className="table-filename"><strong>{u.display_name}</strong><small>@{u.username}</small></span></td>
                    <td><span className="table-category">{u.role}</span></td>
                    <td>{u.roll_number || '—'}</td>
                    <td>
                      {u.role === 'STUDENT' ? (
                        <span className={`table-status ${u.identity_verified ? 'classified' : 'review'}`}>
                          <span/>{u.identity_verified ? 'Verified' : 'Pending verification'}
                        </span>
                      ) : 'Verified'}
                    </td>
                    <td><span className={`table-status ${u.active ? 'classified' : 'review'}`}><span/>{u.active ? 'Active' : 'Disabled'}</span></td>
                    <td>
                      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                        {u.role === 'STUDENT' && (
                          <button className="text-button" disabled={busy} onClick={() => void handleToggleVerified(u)}>
                            {u.identity_verified ? 'Revoke verification' : 'Verify identity'}
                          </button>
                        )}
                        {u.id !== user.id && (
                          <button className="text-button" disabled={busy} onClick={() => void handleToggleActive(u)}>
                            {u.active ? 'Disable' : 'Enable'}
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  )
}
