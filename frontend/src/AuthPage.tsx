import { useState, type FormEvent } from 'react'
import { AlertCircle, Building2, Eye, EyeOff, GraduationCap, LockKeyhole, ShieldCheck } from 'lucide-react'
import './auth.css'

export type UserRole = 'ADMIN' | 'FACULTY' | 'STAFF' | 'VIEWER' | 'STUDENT'
export type AuthUser = {
  id: string
  username: string
  display_name: string
  role: UserRole
  roll_number: string | null
  active: boolean
  created_at: string
}

type AuthMode = 'login' | 'signup'
type PortalChoice = 'STUDENT' | 'DEPARTMENT'
type DepartmentRole = 'STAFF' | 'FACULTY' | 'VIEWER'

type AuthPageProps = {
  apiBase: string
  onAuthenticated: (token: string, user: AuthUser) => void
}

const ROLE_HINTS: Record<DepartmentRole, string> = {
  STAFF: 'Upload batches, review queued documents, and manage department records.',
  FACULTY: 'Upload research/patent files and browse faculty & department records.',
  VIEWER: 'Read-only access to published faculty and department documents.',
}

export default function AuthPage({ apiBase, onAuthenticated }: AuthPageProps) {
  const [mode, setMode] = useState<AuthMode>('login')
  const [portal, setPortal] = useState<PortalChoice>('STUDENT')
  const [departmentRole, setDepartmentRole] = useState<DepartmentRole>('STAFF')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [rollNumber, setRollNumber] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')

  function switchMode(next: AuthMode) {
    setMode(next)
    setError('')
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    if (submitting) return
    setError('')

    const trimmedUser = username.trim()
    if (!trimmedUser) {
      setError('Please enter your username.')
      return
    }
    if (!password) {
      setError('Please enter your password.')
      return
    }

    if (mode === 'signup') {
      if (!displayName.trim()) {
        setError('Please enter your full name.')
        return
      }
      if (password.length < 8) {
        setError('Password must be at least 8 characters.')
        return
      }
      if (portal === 'STUDENT' && !rollNumber.trim()) {
        setError('Student accounts require a roll number.')
        return
      }
    }

    setSubmitting(true)
    try {
      const endpoint = mode === 'login' ? `${apiBase}/auth/login` : `${apiBase}/auth/signup`
      const payload = mode === 'login'
        ? { username: trimmedUser, password }
        : {
            username: trimmedUser,
            password,
            display_name: displayName.trim(),
            portal,
            ...(portal === 'STUDENT'
              ? { roll_number: rollNumber.trim() }
              : { department_role: departmentRole }),
          }

      const response = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) {
        setError(typeof data?.detail === 'string' ? data.detail : 'Authentication failed. Please check your details.')
        return
      }
      if (!data?.access_token || !data?.user) {
        setError('Unexpected response from authentication server.')
        return
      }
      onAuthenticated(data.access_token, data.user as AuthUser)
    } catch {
      setError('Unable to reach the authentication server. Confirm the backend API is running.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="auth-shell">
      <div className="auth-frame">
        <section className="auth-intro">
          <div className="auth-brand">
            <span className="brand-mark"><span /></span>
            <div>
              <strong>CampusVault</strong>
              <small>DOCUMENT HUB</small>
            </div>
          </div>
          <h1>Role-based access to your department archive.</h1>
          <p>Sign in or create an account. CampusVault verifies your RBAC role with the backend and opens either the Student Portal or the Department Portal.</p>
          <div className="auth-portals">
            <div className="auth-portal-info">
              <span className="auth-portal-icon student"><GraduationCap size={18} /></span>
              <div>
                <strong>Student Portal</strong>
                <small>Scoped strictly to your own verified roll-number records (internships, scholarships, project reports).</small>
              </div>
            </div>
            <div className="auth-portal-info">
              <span className="auth-portal-icon"><Building2 size={18} /></span>
              <div>
                <strong>Department Portal</strong>
                <small>Upload intake, classification review, archive search, and knowledge graph tools based on Staff, Faculty, Viewer, or Admin role.</small>
              </div>
            </div>
          </div>
        </section>

        <section className="auth-card" aria-label="Authentication">
          <div className="auth-tabs" role="tablist" aria-label="Authentication mode">
            <button type="button" role="tab" aria-selected={mode === 'login'} className={mode === 'login' ? 'active' : ''} onClick={() => switchMode('login')}>
              Sign in
            </button>
            <button type="button" role="tab" aria-selected={mode === 'signup'} className={mode === 'signup' ? 'active' : ''} onClick={() => switchMode('signup')}>
              Create account
            </button>
          </div>

          <form className="auth-form" onSubmit={e => void handleSubmit(e)}>
            {mode === 'signup' && (
              <>
                <div className="auth-field">
                  <label>Portal</label>
                  <div className="auth-portal-picker">
                    <button
                      type="button"
                      className={`auth-portal-option ${portal === 'STUDENT' ? 'selected' : ''}`}
                      onClick={() => setPortal('STUDENT')}
                    >
                      <GraduationCap size={18} />
                      <span>
                        <strong>Student</strong>
                        <small>Personal records</small>
                      </span>
                    </button>
                    <button
                      type="button"
                      className={`auth-portal-option ${portal === 'DEPARTMENT' ? 'selected' : ''}`}
                      onClick={() => setPortal('DEPARTMENT')}
                    >
                      <Building2 size={18} />
                      <span>
                        <strong>Department</strong>
                        <small>Staff, Faculty, Viewer</small>
                      </span>
                    </button>
                  </div>
                </div>

                <div className="auth-field">
                  <label htmlFor="auth-display-name">Full name</label>
                  <input
                    id="auth-display-name"
                    type="text"
                    autoComplete="name"
                    placeholder="e.g. Aarav Patel"
                    value={displayName}
                    onChange={e => setDisplayName(e.target.value)}
                  />
                </div>
              </>
            )}

            <div className="auth-field">
              <label htmlFor="auth-username">Username</label>
              <input
                id="auth-username"
                type="text"
                autoComplete="username"
                placeholder="Enter username"
                value={username}
                onChange={e => setUsername(e.target.value)}
              />
            </div>

            {mode === 'signup' && portal === 'STUDENT' && (
              <div className="auth-field">
                <label htmlFor="auth-roll">Roll number</label>
                <input
                  id="auth-roll"
                  type="text"
                  placeholder="e.g. 22BTCS101"
                  value={rollNumber}
                  onChange={e => setRollNumber(e.target.value)}
                />
              </div>
            )}

            {mode === 'signup' && portal === 'DEPARTMENT' && (
              <div className="auth-field">
                <label htmlFor="auth-dept-role">Department role</label>
                <select
                  id="auth-dept-role"
                  value={departmentRole}
                  onChange={e => setDepartmentRole(e.target.value as DepartmentRole)}
                >
                  <option value="STAFF">Staff</option>
                  <option value="FACULTY">Faculty</option>
                  <option value="VIEWER">Viewer</option>
                </select>
                <span className="auth-hint">{ROLE_HINTS[departmentRole]}</span>
              </div>
            )}

            <div className="auth-field">
              <label htmlFor="auth-password">Password</label>
              <div className="auth-password-wrap">
                <input
                  id="auth-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                  placeholder={mode === 'signup' ? 'At least 8 characters' : 'Enter password'}
                  value={password}
                  onChange={e => setPassword(e.target.value)}
                />
                <button
                  type="button"
                  className="auth-password-toggle"
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  onClick={() => setShowPassword(v => !v)}
                >
                  {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
            </div>

            {error && (
              <div className="auth-error" role="alert">
                <AlertCircle size={16} />
                <span>{error}</span>
              </div>
            )}

            <button className="primary-button auth-submit" type="submit" disabled={submitting}>
              <LockKeyhole size={16} />
              {submitting
                ? (mode === 'login' ? 'Signing in…' : 'Creating account…')
                : (mode === 'login' ? 'Sign in to workspace' : `Create ${portal === 'STUDENT' ? 'Student' : 'Department'} account`)}
            </button>
          </form>

          <p className="auth-footer-note">
            <ShieldCheck size={15} />
            <span>Portal routing and document visibility are enforced by backend RBAC on every request.</span>
          </p>
        </section>
      </div>
    </div>
  )
}
