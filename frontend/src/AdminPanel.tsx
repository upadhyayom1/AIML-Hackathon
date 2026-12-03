import { useEffect, useState, type FormEvent } from 'react'
import { Activity, Download, LogOut, ShieldCheck, UserPlus, Users } from 'lucide-react'
import {
  api,
  ApiError,
  triggerBlobDownload,
  type AuditLogOut,
  type AuthUser,
  type HealthResponse,
  type UserRole,
} from './api'

type AdminPanelProps = {
  token: string
  user: AuthUser
  onSignOut: () => void
  onOpenDocumentId: (docId: string) => void
  onNotice: (message: string) => void
}

export default function AdminPanel({ token, user, onSignOut, onOpenDocumentId, onNotice }: AdminPanelProps) {
  const isAdmin = user.role === 'ADMIN'
  const portalLabel = user.role === 'STUDENT' ? 'Student portal' : 'Department portal'

  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [users, setUsers] = useState<AuthUser[]>([])
  const [auditLogs, setAuditLogs] = useState<AuditLogOut[]>([])
  const [auditAction, setAuditAction] = useState('')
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
      const [uList, aRes] = await Promise.all([
        api.listUsers(token),
        api.listAuditLogs(token, { action: auditAction || undefined, limit: 50 }),
      ])
      setUsers(uList)
      setAuditLogs(aRes.items)
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Failed to load admin data.')
    }
  }

  useEffect(() => {
    void refreshAdminData()
  }, [token, isAdmin, auditAction])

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

  async function handleExportAudit() {
    try {
      const { blob, filename } = await api.exportAuditCsv(token, { action: auditAction || undefined })
      triggerBlobDownload(blob, filename || 'campusvault-audit.csv')
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Audit export failed.')
    }
  }

  return (
    <div className="settings-stack">
      <div className="page-heading compact">
        <div>
          <div className="eyebrow">ACCOUNT &amp; RBAC</div>
          <h1>Settings</h1>
          <p>Authenticated session details, system health{isAdmin ? ', user management, and audit logs' : ''}.</p>
        </div>
      </div>

      <div className="settings-grid">
        <section className="panel settings-panel">
          <div className="settings-symbol"><ShieldCheck size={25}/></div>
          <h2>{portalLabel}</h2>
          <p>Access is enforced on the backend via Argon2id + JWT verification and role checks on every endpoint.</p>
          <div className="setting-detail"><span>Display name</span><strong>{user.display_name}</strong></div>
          <div className="setting-detail"><span>Username</span><strong>@{user.username}</strong></div>
          <div className="setting-detail"><span>RBAC role</span><strong>{user.role}</strong></div>
          {user.roll_number && <div className="setting-detail"><span>Verified roll number</span><strong>{user.roll_number}</strong></div>}
          <div className="setting-detail"><span>Upload &amp; review</span><strong>{isAdmin ? 'Allowed' : 'Restricted to Admin'}</strong></div>
          <div className="setting-detail"><span>Knowledge graph</span><strong>{isAdmin ? 'Allowed' : 'Restricted to Admin'}</strong></div>
          <div style={{ marginTop: 22 }}>
            <button type="button" className="secondary-button" onClick={onSignOut}><LogOut size={16}/> Sign out</button>
          </div>
        </section>

        <section className="panel settings-panel">
          <div className="settings-symbol"><Activity size={25}/></div>
          <h2>Backend Health</h2>
          <p>Live status from <code>GET /api/health</code>.</p>
          <div className="setting-detail"><span>API status</span><strong>{health?.status ?? 'Checking…'}</strong></div>
          <div className="setting-detail"><span>Database</span><strong>{health?.database ?? '—'}</strong></div>
          <div className="setting-detail"><span>Intelligence engine</span><strong>{health ? (health.intelligence_ready ? 'Ready' : 'Degraded') : '—'}</strong></div>
          <div className="setting-detail"><span>Queued jobs</span><strong>{health ? health.worker_queue.queued_jobs : '—'}</strong></div>
          <div className="setting-detail"><span>Active worker jobs</span><strong>{health ? health.worker_queue.active_jobs : '—'}</strong></div>
        </section>
      </div>

      {isAdmin && (
        <>
          <section className="panel admin-section">
            <div className="section-title">
              <div><h2><Users size={16} style={{ verticalAlign: -2, marginRight: 6 }}/> User Management</h2><p>Provision Student or Department Admin accounts (`GET/POST/PATCH /api/users`).</p></div>
            </div>
            <form className="user-create-form" onSubmit={e => void handleCreateUser(e)}>
              <input placeholder="Username" value={newUsername} onChange={e => setNewUsername(e.target.value)} required/>
              <input placeholder="Full name" value={newDisplayName} onChange={e => setNewDisplayName(e.target.value)} required/>
              <select value={newRole} onChange={e => setNewRole(e.target.value as UserRole)}>
                <option value="STUDENT">STUDENT</option>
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
                <thead><tr><th>USER</th><th>ROLE</th><th>ROLL NUMBER</th><th>STATUS</th><th>ACTION</th></tr></thead>
                <tbody>
                  {users.map(u => (
                    <tr key={u.id}>
                      <td><span className="table-filename"><strong>{u.display_name}</strong><small>@{u.username}</small></span></td>
                      <td><span className="table-category">{u.role}</span></td>
                      <td>{u.roll_number || '—'}</td>
                      <td><span className={`table-status ${u.active ? 'classified' : 'review'}`}><span/>{u.active ? 'Active' : 'Disabled'}</span></td>
                      <td>
                        {u.id !== user.id && (
                          <button className="text-button" disabled={busy} onClick={() => void handleToggleActive(u)}>
                            {u.active ? 'Disable' : 'Enable'}
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="panel admin-section">
            <div className="section-title">
              <div><h2><Activity size={16} style={{ verticalAlign: -2, marginRight: 6 }}/> Audit Trail</h2><p>Immutable security &amp; document log (`GET /api/audit`).</p></div>
              <div className="toolbar-right">
                <select className="audit-filter" aria-label="Filter audit action" value={auditAction} onChange={e => setAuditAction(e.target.value)}>
                  <option value="">All actions</option>
                  {[
                    'DOCUMENT_UPLOADED',
                    'OCR_COMPLETED',
                    'OCR_FAILED',
                    'DOCUMENT_CLASSIFIED',
                    'METADATA_UPDATED',
                    'REVIEWED',
                    'VERSION_CREATED',
                    'DOCUMENT_ARCHIVED',
                    'DOCUMENT_RESTORED',
                    'DOCUMENT_DELETED',
                    'USER_CREATED',
                    'ROLE_CHANGED',
                  ].map(a => <option key={a} value={a}>{a}</option>)}
                </select>
                <button className="secondary-button compact-btn" onClick={() => void handleExportAudit()}>
                  <Download size={14}/> Export audit CSV
                </button>
              </div>
            </div>
            <div className="table-scroll" style={{ marginTop: 14 }}>
              <table className="doc-table">
                <thead><tr><th>ACTION</th><th>ACTOR</th><th>TIME</th><th>DOCUMENT</th></tr></thead>
                <tbody>
                  {auditLogs.map(log => (
                    <tr key={log.id} onClick={() => { if (log.document_id) onOpenDocumentId(log.document_id) }}>
                      <td><span className="table-category">{log.action}</span></td>
                      <td>{log.actor_label}</td>
                      <td className="table-date">{new Date(log.created_at).toLocaleString()}</td>
                      <td>{log.document_id ? <code>{log.document_id.slice(0, 8)}…</code> : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  )
}
