import React, { useEffect, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Activity, Archive, Check, ChevronRight, CircleHelp, CloudUpload, FileImage, FileSearch, FileText, FolderClosed, LayoutDashboard, Link2, LogOut, Menu, MoreHorizontal, Plus, Settings2, ShieldCheck, Sparkles, X } from 'lucide-react'
import './style.css'
import { api, ApiError, type AuthUser, type DocumentOut, type HealthResponse } from './api'
import AdminPanel from './AdminPanel'
import AuditView from './AuditView'
import AuthPage from './AuthPage'
import DocumentDrawer from './DocumentDrawer'
import DocumentsView from './DocumentsView'
import KnowledgeGraph from './KnowledgeGraph'
import UploadLab from './UploadLab'

type View = 'Overview' | 'Upload lab' | 'Documents' | 'Needs review' | 'Related records' | 'Audit log' | 'Settings'
type TableRow = {
  id: string
  name: string
  category: string
  group: string
  date: string
  type: string
  owner: string
  status: string
  archived?: boolean
}

const TOKEN_KEY = 'campusvault_token'

const TODAY_LABEL = new Intl.DateTimeFormat('en-GB', {
  weekday: 'long',
  day: '2-digit',
  month: 'long',
  year: 'numeric',
}).format(new Date()).toUpperCase()

const NAV: { label: View; icon: React.ComponentType<{ size?: number; strokeWidth?: number }> }[] = [
  { label: 'Overview', icon: LayoutDashboard },
  { label: 'Upload lab', icon: CloudUpload },
  { label: 'Documents', icon: FolderClosed },
  { label: 'Needs review', icon: FileSearch },
  { label: 'Related records', icon: Link2 },
  { label: 'Audit log', icon: Activity },
]

function initialsOf(name: string) {
  const parts = name.trim().split(/\s+/).filter(Boolean)
  if (!parts.length) return 'CV'
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase()
  return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase()
}

function formatGroup(group: string) {
  if (group === 'FACULTY') return 'Faculty'
  if (group === 'DEPARTMENT') return 'Department'
  if (group === 'STUDENT') return 'Students'
  return 'Needs review'
}

function formatStatus(status: string) {
  if (status === 'READY') return 'Classified'
  if (status === 'NEEDS_REVIEW') return 'Needs review'
  if (status === 'PROCESSING') return 'Processing'
  return status
}

function formatCategory(category: string) {
  return category.replace(/_/g, ' ').toLowerCase().replace(/\b\w/g, c => c.toUpperCase())
}

function docToRow(doc: DocumentOut, fallbackOwner: string): TableRow {
  const filename = doc.active_version?.original_filename || doc.title || 'Untitled document'
  const mime = doc.active_version?.mime_type || ''
  const ext = mime.includes('png') ? 'PNG' : mime.includes('tiff') ? 'TIFF' : mime.includes('jpeg') || mime.includes('jpg') ? 'JPG' : 'PDF'
  const rawDate = doc.document_date || doc.created_at
  const formattedDate = rawDate ? new Date(rawDate).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' }) : '—'
  const metaOwner = typeof doc.metadata?.author === 'string'
    ? doc.metadata.author
    : typeof doc.metadata?.student_name === 'string'
      ? doc.metadata.student_name
      : doc.student_roll || fallbackOwner
  return {
    id: doc.id,
    name: filename,
    category: formatCategory(doc.category || 'UNKNOWN'),
    group: doc.status === 'NEEDS_REVIEW' ? 'Needs review' : formatGroup(doc.group || 'UNKNOWN'),
    date: formattedDate,
    type: ext,
    owner: metaOwner,
    status: formatStatus(doc.status || 'PROCESSING'),
    archived: Boolean(doc.archived_at),
  }
}

function App() {
  const [token, setToken] = useState<string>(() => window.localStorage.getItem(TOKEN_KEY) || '')
  const [user, setUser] = useState<AuthUser | null>(null)
  const [authLoading, setAuthLoading] = useState<boolean>(() => Boolean(window.localStorage.getItem(TOKEN_KEY)))

  const [view, setView] = useState<View>('Overview')
  const [menuOpen, setMenuOpen] = useState(false)
  const [profileMenuOpen, setProfileMenuOpen] = useState(false)
  const profileMenuRef = useRef<HTMLDivElement>(null)

  const [group, setGroup] = useState('All groups')

  const [docs, setDocs] = useState<DocumentOut[]>([])
  const [docsTotal, setDocsTotal] = useState(0)
  const [reviewDocs, setReviewDocs] = useState<DocumentOut[]>([])
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [dataTick, setDataTick] = useState(0)

  const [selectedDocId, setSelectedDocId] = useState<string | null>(null)
  const [notice, setNotice] = useState('')

  useEffect(() => {
    if (!token) {
      setUser(null)
      setAuthLoading(false)
      return
    }
    if (user) {
      setAuthLoading(false)
      return
    }
    let cancelled = false
    setAuthLoading(true)
    api.me(token)
      .then(me => {
        if (cancelled) return
        setUser(me)
        setAuthLoading(false)
      })
      .catch(() => {
        if (cancelled) return
        window.localStorage.removeItem(TOKEN_KEY)
        setToken('')
        setUser(null)
        setAuthLoading(false)
      })
    return () => { cancelled = true }
  }, [token, user])

  useEffect(() => {
    if (!token || !user) return
    let cancelled = false

    api.health().then(h => { if (!cancelled) setHealth(h) }).catch(() => {})

    api.listDocuments(token, { limit: 100 })
      .then(res => {
        if (cancelled) return
        setDocs(res.items)
        setDocsTotal(res.total)
      })
      .catch(err => {
        if (!cancelled && err instanceof ApiError) setNotice(err.message)
      })

    if (user.role === 'ADMIN' || user.role === 'STAFF') {
      api.listDocuments(token, { status: 'NEEDS_REVIEW', limit: 100 })
        .then(res => { if (!cancelled) setReviewDocs(res.items) })
        .catch(() => {})
    } else {
      setReviewDocs([])
    }

    return () => { cancelled = true }
  }, [token, user, dataTick, view])

  const student = user?.role === 'STUDENT'
  const isAdmin = user?.role === 'ADMIN'
  const canUpload = user ? ['ADMIN', 'STAFF', 'FACULTY'].includes(user.role) : false
  const canReview = user ? ['ADMIN', 'STAFF'].includes(user.role) : false
  const canViewGraph = Boolean(user && !student)
  const canViewAudit = user ? ['ADMIN', 'STAFF'].includes(user.role) : false

  const allowedViews = useMemo<View[]>(() => {
    if (!user) return ['Overview']
    const views: View[] = ['Overview']
    if (canUpload) views.push('Upload lab')
    views.push('Documents')
    if (canReview) views.push('Needs review')
    if (canViewGraph) views.push('Related records')
    if (canViewAudit) views.push('Audit log')
    views.push('Settings')
    return views
  }, [user, canUpload, canReview, canViewGraph, canViewAudit])

  const allDocRows = useMemo(
    () => (user ? docs.map(d => docToRow(d, user.display_name)) : []),
    [docs, user],
  )

  const reviewRows = useMemo(
    () => (user ? reviewDocs.map(d => docToRow(d, user.display_name)) : []),
    [reviewDocs, user],
  )
  const reviewCount = reviewRows.length

  const categories = useMemo(() => {
    const countFor = (label: string) => String(allDocRows.filter(r => r.group === label).length)
    return [
      { label: 'Faculty', count: countFor('Faculty'), icon: 'F', tint: 'rose', description: 'Research, patents & evaluations' },
      { label: 'Department', count: countFor('Department'), icon: 'D', tint: 'olive', description: 'Grants, notices & records' },
      { label: 'Students', count: countFor('Students'), icon: 'S', tint: 'blue', description: 'Internships, projects & forms' },
    ]
  }, [allDocRows])

  useEffect(() => {
    if (!allowedViews.includes(view)) setView('Overview')
    setSelectedDocId(null)
  }, [allowedViews, view])

  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => setNotice(''), 5000)
    return () => window.clearTimeout(timer)
  }, [notice])

  useEffect(() => {
    if (!profileMenuOpen) return
    const onMouseDown = (event: MouseEvent) => {
      if (profileMenuRef.current && !profileMenuRef.current.contains(event.target as Node)) setProfileMenuOpen(false)
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setProfileMenuOpen(false)
    }
    document.addEventListener('mousedown', onMouseDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onMouseDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [profileMenuOpen])

  function handleAuthenticated(nextToken: string, nextUser: AuthUser) {
    window.localStorage.setItem(TOKEN_KEY, nextToken)
    setToken(nextToken)
    setUser(nextUser)
    setAuthLoading(false)
    setView('Overview')
    setNotice(`Signed in to ${nextUser.role === 'STUDENT' ? 'Student Portal' : 'Department Portal'} as ${nextUser.display_name}.`)
  }

  function signOut() {
    window.localStorage.removeItem(TOKEN_KEY)
    setToken('')
    setUser(null)
    setDocs([])
    setReviewDocs([])
    setProfileMenuOpen(false)
    setMenuOpen(false)
    setSelectedDocId(null)
    setView('Overview')
  }

  function navigate(next: View) {
    if (!allowedViews.includes(next)) {
      setNotice('Access denied for your current RBAC role.')
      return
    }
    setView(next)
    setMenuOpen(false)
    setProfileMenuOpen(false)
    setSelectedDocId(null)
    if (next !== 'Documents') { setGroup('All groups') }
  }

  if (authLoading) {
    return <div className="auth-loading">Verifying session…</div>
  }

  if (!user || !token) {
    return <AuthPage onAuthenticated={handleAuthenticated} />
  }

  const portalLabel = student ? 'Student portal' : 'Department portal'

  return <div className="app-shell">
    <div className="sidebar-slot">
      <aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''} ${profileMenuOpen ? 'sidebar-menu-open' : ''}`} aria-label="Sidebar navigation">
        <div className="brand">
          <span className="brand-mark"><span /></span>
          <div className="brand-copy"><strong>CampusVault</strong><small>{student ? 'STUDENT PORTAL' : 'DEPARTMENT PORTAL'}</small></div>
          <button className="mobile-close icon-button" aria-label="Close navigation" onClick={() => setMenuOpen(false)}><X size={19} /></button>
        </div>
        <div className="nav-label"><span>WORKSPACE</span></div>
        <nav aria-label="Main navigation">
          {NAV.filter(n => allowedViews.includes(n.label)).map(({ label, icon: Icon }) => (
            <button
              key={label}
              className={`nav-item ${view === label ? 'active' : ''}`}
              title={label}
              aria-label={label}
              onClick={() => navigate(label)}
            >
              <Icon size={19} strokeWidth={1.8}/>
              <span>{label}</span>
              {label === 'Needs review' && reviewCount > 0 && <span className="nav-count">{reviewCount}</span>}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom" ref={profileMenuRef}>
          {profileMenuOpen && (
            <div className="profile-menu" role="menu" aria-label="Profile options">
              <div className="profile-menu-summary">
                <strong>{user.display_name}</strong>
                <small>@{user.username} · {user.role}{user.roll_number ? ` · ${user.roll_number}` : ''}</small>
                <span className="profile-portal-pill">{portalLabel}</span>
              </div>
              <div className="profile-menu-divider" role="separator"/>
              <button
                type="button"
                role="menuitem"
                className={`profile-menu-item ${view === 'Settings' ? 'selected' : ''}`}
                onClick={() => navigate('Settings')}
              >
                <Settings2 size={16} strokeWidth={1.8}/>
                <span>Settings</span>
              </button>
              <button
                type="button"
                role="menuitem"
                className="profile-menu-item danger"
                onClick={signOut}
              >
                <LogOut size={16} strokeWidth={1.8}/>
                <span>Sign out</span>
              </button>
            </div>
          )}
          <div className="profile" title={`${user.display_name} (${portalLabel} · ${user.role})`}>
            <div className="profile-avatar">{initialsOf(user.display_name)}</div>
            <span><strong>{user.display_name}</strong><small>{portalLabel} · {user.role}</small></span>
            <button
              type="button"
              className={`profile-menu-button icon-button ${profileMenuOpen ? 'active' : ''}`}
              aria-label="Profile menu"
              aria-expanded={profileMenuOpen}
              aria-haspopup="menu"
              onClick={() => setProfileMenuOpen(open => !open)}
            >
              <MoreHorizontal size={18}/>
            </button>
          </div>
        </div>
      </aside>
    </div>
    {menuOpen && <button className="scrim" aria-label="Close navigation" onClick={() => setMenuOpen(false)}/>}
    <div className={`main-column ${view === 'Related records' ? 'graph-mode' : ''}`}>
      <button className="mobile-menu icon-button" aria-label="Open navigation" onClick={() => setMenuOpen(true)}><Menu size={20}/></button>
      <main>
        {view === 'Overview' && <>
          <div className="page-heading">
            <div>
              <div className="eyebrow">{student ? `STUDENT PORTAL · ${user.roll_number || user.username.toUpperCase()}` : `${TODAY_LABEL} · ${user.role}`}</div>
              <h1>{student ? 'Student overview' : 'Department overview'}</h1>
              <p>{student ? 'Access your verified academic documents and certificates.' : 'Monitor indexed records, worker processing, and documents awaiting review.'}</p>
            </div>
            {canUpload && <button className="primary-button" onClick={() => navigate('Upload lab')}><Plus size={18}/> Upload documents</button>}
          </div>
          <div className="preview-note">
            <Sparkles size={17}/>
            <span>
              Authenticated as <strong>{user.username}</strong> ({user.role}) · {portalLabel}.
              {health ? ` API: ${health.status} · Intelligence: ${health.intelligence_ready ? 'ready' : 'offline'}` : ''}
            </span>
            <button onClick={() => setNotice(`RBAC session verified via /api/auth/me (${user.role}).`)} aria-label="About RBAC"><CircleHelp size={17}/></button>
          </div>
          <div className="stats-grid">
            <Metric label="Visible documents" value={String(docsTotal)} change={student ? 'Matched to your roll number' : 'Across your RBAC scope'} icon={<FolderClosed size={20}/>} tone="blue"/>
            <Metric label="Classified" value={String(allDocRows.filter(r => r.status === 'Classified').length)} change="Indexed in archive" icon={<Check size={20}/>} tone="olive"/>
            <Metric label="Needs review" value={canReview ? String(reviewCount) : '—'} change={canReview ? 'Awaiting verification' : 'Staff & Admin only'} icon={<FileSearch size={20}/>} tone="amber"/>
            <Metric label="Worker queue" value={health ? String(health.worker_queue.queued_jobs + health.worker_queue.active_jobs) : '—'} change={health ? `${health.worker_queue.active_jobs} active` : 'Checking API'} icon={<Archive size={20}/>} tone="rose"/>
          </div>
          <div className="overview-grid">
            <section className="panel category-panel">
              <div className="section-title"><div><h2>Browse by category</h2><p>Organized by unit and access level.</p></div><button className="text-button" onClick={() => navigate('Documents')}>View all <ChevronRight size={16}/></button></div>
              <div className="category-list">
                {categories.filter(c => !student || c.label === 'Students').map(c => (
                  <button key={c.label} className="category-row" onClick={() => { setGroup(c.label); setView('Documents') }}>
                    <span className={`category-icon ${c.tint}`}>{c.icon}</span>
                    <span className="category-info"><strong>{c.label}</strong><small>{c.description}</small></span>
                    <span className="category-count">{c.count}</span>
                    <ChevronRight size={17}/>
                  </button>
                ))}
              </div>
              <div className="category-footer"><ShieldCheck size={17}/><span>Records are scoped by PostgreSQL RBAC policies.</span></div>
            </section>
            <section className="panel activity-panel">
              <div className="section-title"><div><h2>Recent documents</h2><p>Latest visible items for your role.</p></div><button className="small-icon" aria-label="More activity" onClick={() => navigate('Documents')}><MoreHorizontal size={21}/></button></div>
              <div className="activity-list">
                {allDocRows.length ? allDocRows.slice(0, 4).map((item, i) => (
                  <div className="activity-item clickable" key={item.id} onClick={() => setSelectedDocId(item.id)}>
                    <span className={`activity-symbol ${i === 0 ? 'mint' : i === 1 ? 'lavender' : 'sand'}`}>{i === 0 ? <CloudUpload size={17}/> : i === 1 ? <Check size={17}/> : <FileText size={17}/>}</span>
                    <span><strong>{item.category}</strong><small>{item.name}</small></span>
                    <time>{item.date}</time>
                  </div>
                )) : <div className="empty-manifest">No visible documents in your RBAC scope yet.</div>}
              </div>
              <button className="activity-all" onClick={() => navigate('Documents')}>View all documents <ChevronRight size={16}/></button>
            </section>
          </div>
          <section className="panel recent-panel">
            <div className="section-title"><div><h2>Document archive</h2><p>Recently indexed and updated records.</p></div><button className="text-button" onClick={() => navigate('Documents')}>All documents <ChevronRight size={16}/></button></div>
            {allDocRows.length
              ? <DocumentTable items={allDocRows.slice(0, 5)} onOpen={row => setSelectedDocId(row.id)}/>
              : <div className="empty-results"><FileSearch size={28}/><strong>No documents available</strong><p>{student ? 'Documents approved for your roll number will appear here.' : 'Upload documents in Upload lab to populate your archive.'}</p></div>}
          </section>
        </>}

        {view === 'Upload lab' && canUpload && (
          <UploadLab
            token={token}
            onNotice={setNotice}
            onBrowseArchive={() => navigate('Documents')}
            onOpenDocument={id => setSelectedDocId(id)}
            onJobCompleted={() => setDataTick(t => t + 1)}
          />
        )}

        {view === 'Documents' && (
          <DocumentsView
            token={token}
            user={user}
            initialGroup={group}
            dataTick={dataTick}
            onOpenUpload={canUpload ? () => navigate('Upload lab') : undefined}
            onSelectDocId={id => setSelectedDocId(id)}
            onNotice={setNotice}
          />
        )}

        {view === 'Needs review' && canReview && <>
          <div className="page-heading compact">
            <div>
              <div className="eyebrow">QUALITY CONTROL</div>
              <h1>Needs review</h1>
              <p>Verify uncertain scans, edit metadata, and approve student visibility.</p>
            </div>
            <button className="secondary-button" onClick={() => { setGroup('Needs review'); setView('Documents') }}>Open in Documents</button>
          </div>
          <section className="panel documents-panel">
            <div className="table-heading" style={{ marginTop: 4 }}>
              <strong>{reviewRows.length} document{reviewRows.length === 1 ? '' : 's'} awaiting verification</strong>
              <span>Click any document to review &amp; approve</span>
            </div>
            <DocumentTable items={reviewRows} onOpen={row => setSelectedDocId(row.id)} />
            {!reviewRows.length && <div className="empty-results"><Check size={28} /><strong>Queue is clear</strong><p>All uploaded documents have verified classifications.</p></div>}
          </section>
        </>}

        {view === 'Related records' && canViewGraph && (
          <KnowledgeGraph
            token={token}
            onOpenDocumentId={id => setSelectedDocId(id)}
            onNotice={setNotice}
          />
        )}

        {view === 'Audit log' && canViewAudit && (
          <AuditView
            token={token}
            onOpenDocumentId={id => setSelectedDocId(id)}
            onNotice={setNotice}
          />
        )}

        {view === 'Settings' && (
          <AdminPanel
            token={token}
            user={user}
            onSignOut={signOut}
            onNotice={setNotice}
          />
        )}
      </main>
    </div>

    {selectedDocId && (
      <DocumentDrawer
        token={token}
        user={user}
        docId={selectedDocId}
        includeArchived={isAdmin}
        onClose={() => setSelectedDocId(null)}
        onSelectDocId={id => setSelectedDocId(id)}
        onChanged={() => setDataTick(t => t + 1)}
        onNotice={setNotice}
      />
    )}

    {notice && <div className="toast" role="status"><CircleHelp size={18}/><span>{notice}</span><button aria-label="Dismiss" onClick={() => setNotice('')}><X size={17}/></button></div>}
  </div>
}

function Metric({ label, value, change, icon, tone }: { label: string; value: string; change: string; icon: React.ReactNode; tone: string }) { return <div className="metric-card"><span className={`metric-icon ${tone}`}>{icon}</span><span className="metric-label">{label}</span><strong className="metric-value">{value}</strong><span className="metric-caption">{change}</span></div> }
function DocumentTable({ items, onOpen }: { items: TableRow[]; onOpen: (item: TableRow) => void }) { return <div className="table-scroll"><table className="doc-table"><thead><tr><th>DOCUMENT</th><th>CATEGORY</th><th>DATE ADDED</th><th>STATUS</th><th aria-label="Open"/></tr></thead><tbody>{items.map(item => <tr key={item.id} onClick={() => onOpen(item)} tabIndex={0} onKeyDown={e => { if (e.key === 'Enter') onOpen(item) }}><td><span className="table-file-icon">{item.type === 'PNG' || item.type === 'TIFF' ? <FileImage size={19}/> : <FileText size={19}/>}</span><span className="table-filename"><strong>{item.name}{item.archived ? ' (Archived)' : ''}</strong><small>{item.type} · {item.owner}</small></span></td><td><span className="table-category">{item.category}</span></td><td className="table-date">{item.date}</td><td><span className={`table-status ${item.status === 'Classified' ? 'classified' : 'review'}`}><span/>{item.status}</span></td><td><MoreHorizontal size={19}/></td></tr>)}</tbody></table></div> }

createRoot(document.getElementById('root')!).render(<App />)
