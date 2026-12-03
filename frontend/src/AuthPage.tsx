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

type AuthPageProps = {
  apiBase: string
  onAuthenticated: (token: string, user: AuthUser) => void
}

export default function AuthPage({ apiBase, onAuthenticated }: AuthPageProps) {
  const [mode, setMode] = useState<AuthMode>('login')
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
      if (!rollNumber.trim()) {
        setError('Student accounts require a roll number.')
        return
      }
      if (password.length < 8) {
        setError('Password must be at least 8 characters.')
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
            portal: 'STUDENT',
            roll_number: rollNumber.trim(),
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
          <p>Sign in with your Student, Department, or Admin credentials, or register a new Student account. CampusVault verifies your RBAC role and opens the right portal automatically.</p>
          <div className="auth-portals">
            <div className="auth-portal-info">
              <span className="auth-portal-icon student"><GraduationCap size={18} /></span>
              <div>
                <strong>Student Portal</strong>
                <small>Students can sign up or sign in to view records scoped strictly to their verified roll number.</small>
              </div>
            </div>
            <div className="auth-portal-info">
              <span className="auth-portal-icon"><Building2 size={18} /></span>
              <div>
                <strong>Department & Admin Portal</strong>
                <small>Admin, Staff, Faculty, and Viewer accounts sign in here to access upload intake, review queues, and archive search.</small>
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
              Student sign up
            </button>
          </div>

          <form className="auth-form" onSubmit={e => void handleSubmit(e)}>
            {mode === 'signup' && (
              <>
                <div className="auth-signup-note">
                  <GraduationCap size={16} />
                  <span>Student registration only. Department and admin accounts sign in through <strong>Sign in</strong>.</span>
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
                placeholder={mode === 'login' ? 'Student, department, or admin username' : 'Choose a username'}
                value={username}
                onChange={e => setUsername(e.target.value)}
              />
            </div>

            {mode === 'signup' && (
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
                : (mode === 'login' ? 'Sign in to workspace' : 'Create Student account')}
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
