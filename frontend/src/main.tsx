import React, { useEffect, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Archive, ArrowDownToLine, Check, ChevronDown, ChevronRight, CircleHelp, CloudUpload, FileImage, FileSearch, FileText, FolderClosed, LayoutDashboard, Link2, LockKeyhole, LogOut, Menu, MoreHorizontal, Plus, Search, Settings2, ShieldCheck, SlidersHorizontal, X } from 'lucide-react'
import './style.css'
import AuthPage, { type AuthUser } from './AuthPage'
import KnowledgeGraph from './KnowledgeGraph'
import UploadLab from './UploadLab'

type View = 'Overview' | 'Upload lab' | 'Documents' | 'Needs review' | 'Related records' | 'Settings'
type Role = 'Staff' | 'Student'
type RecordItem = { name: string; category: string; group: string; date: string; type: string; owner: string; status: string; restricted?: boolean; studentAllowed?: boolean }
type RecordItem = { id?: string; name: string; category: string; group: string; date: string; type: string; owner: string; status: string; restricted?: boolean; studentAllowed?: boolean }

const TOKEN_KEY = 'campusvault_token'
const apiBase = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')

const TODAY_LABEL = new Intl.DateTimeFormat('en-GB', {
  weekday: 'long',
  day: '2-digit',
  month: 'long',
  year: 'numeric',
}).format(new Date()).toUpperCase()

const NAV: { label: View; icon: React.ComponentType<{ size?: number; strokeWidth?: number }> }[] = [
  { label: 'Overview', icon: LayoutDashboard }, { label: 'Upload lab', icon: CloudUpload },
  { label: 'Documents', icon: FolderClosed }, { label: 'Needs review', icon: FileSearch },
  { label: 'Overview', icon: LayoutDashboard },
  { label: 'Upload lab', icon: CloudUpload },
  { label: 'Documents', icon: FolderClosed },
  { label: 'Needs review', icon: FileSearch },
  { label: 'Related records', icon: Link2 },
]

const sampleRecords: RecordItem[] = [
  { name: 'AI Research Grant Sanction.pdf', category: 'Grant sanction', group: 'Department', date: '14 Aug 2025', type: 'PDF', owner: 'Dr. Meera Shah', status: 'Classified' },
  { name: 'Patent Application — IoT Sensor.pdf', category: 'Patent', group: 'Faculty', date: '12 Aug 2025', type: 'PDF', owner: 'Prof. A. Menon', status: 'Classified' },
  { name: 'Internship Certificate — Aarav.pdf', category: 'Internship', group: 'Students', date: '08 Aug 2025', type: 'PDF', owner: 'Aarav Patel', status: 'Classified', studentAllowed: true },
  { name: 'Department Circular 2025-08.png', category: 'Circular', group: 'Department', date: '06 Aug 2025', type: 'PNG', owner: 'Department office', status: 'Classified' },
  { name: 'Project Report — Vision Lab.pdf', category: 'Project report', group: 'Students', date: '02 Aug 2025', type: 'PDF', owner: 'Aarav Patel', status: 'Classified', studentAllowed: true },
  { name: 'Scan 024 — classification pending.tif', category: 'Unassigned', group: 'Needs review', date: '30 Jul 2025', type: 'TIFF', owner: 'Department office', status: 'Needs review', restricted: true },
  { name: 'Lab Equipment Invoice — Scan 019.pdf', category: 'Unassigned', group: 'Needs review', date: '29 Jul 2025', type: 'PDF', owner: 'Department office', status: 'Needs review', restricted: true },
  { name: 'Faculty Leave Application — Scan 031.png', category: 'Unassigned', group: 'Needs review', date: '28 Jul 2025', type: 'PNG', owner: 'Department office', status: 'Needs review', restricted: true },
  { name: 'Exam disciplinary notice.pdf', category: 'UFM / disciplinary', group: 'Students', date: '29 Jul 2025', type: 'PDF', owner: 'Examination office', status: 'Restricted', restricted: true },
]

const categories = [
  { label: 'Faculty', count: '428', icon: 'F', tint: 'rose', description: 'Research, patents & evaluations' },
  { label: 'Department', count: '1,184', icon: 'D', tint: 'olive', description: 'Grants, notices & records' },
  { label: 'Students', count: '846', icon: 'S', tint: 'blue', description: 'Internships, projects & forms' },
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

function App() {
  const [token, setToken] = useState<string>(() => window.localStorage.getItem(TOKEN_KEY) || '')
  const [user, setUser] = useState<AuthUser | null>(null)
  const [authLoading, setAuthLoading] = useState<boolean>(() => Boolean(window.localStorage.getItem(TOKEN_KEY)))

  const [view, setView] = useState<View>('Overview')
  const [menuOpen, setMenuOpen] = useState(false)
  const [profileMenuOpen, setProfileMenuOpen] = useState(false)
  const profileMenuRef = useRef<HTMLDivElement>(null)
  const [query, setQuery] = useState('')
  const [group, setGroup] = useState('All groups')
  const [selected, setSelected] = useState<RecordItem | null>(null)
  const [notice, setNotice] = useState('')
  const [liveRecords, setLiveRecords] = useState<RecordItem[] | null>(null)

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
    fetch(`${apiBase}/auth/me`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then(async res => {
        if (!res.ok) throw new Error('Session expired')
        return (await res.json()) as AuthUser
      })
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
    if (!token || !user) {
      setLiveRecords(null)
      return
    }
    let cancelled = false
    fetch(`${apiBase}/documents?limit=50`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then(async res => {
        if (!res.ok) throw new Error('Failed to load documents')
        return await res.json()
      })
      .then(data => {
        if (cancelled) return
        const items = Array.isArray(data?.items) ? data.items : []
        const mapped: RecordItem[] = items.map((doc: any) => {
          const filename = doc.active_version?.original_filename || doc.title || 'Untitled document'
          const mime = doc.active_version?.mime_type || ''
          const ext = mime.includes('png') ? 'PNG' : mime.includes('tiff') ? 'TIFF' : mime.includes('jpeg') || mime.includes('jpg') ? 'JPG' : 'PDF'
          const rawDate = doc.document_date || doc.created_at
          const formattedDate = rawDate ? new Date(rawDate).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' }) : '—'
          const owner = doc.metadata?.author || doc.metadata?.student_name || doc.student_roll || user.display_name
          return {
            id: doc.id,
            name: filename,
            category: formatCategory(doc.category || 'UNKNOWN'),
            group: formatGroup(doc.group || 'UNKNOWN'),
            date: formattedDate,
            type: ext,
            owner,
            status: formatStatus(doc.status || 'PROCESSING'),
            restricted: doc.sensitivity === 'RESTRICTED' || doc.sensitivity === 'CONFIDENTIAL',
            studentAllowed: doc.group === 'STUDENT',
          }
        })
        setLiveRecords(mapped)
      })
      .catch(() => {
        if (!cancelled) setLiveRecords(null)
      })
    return () => { cancelled = true }
  }, [token, user, view])

  const student = user?.role === 'STUDENT'
  const canUpload = user ? ['ADMIN', 'STAFF', 'FACULTY'].includes(user.role) : false
  const canReview = user ? ['ADMIN', 'STAFF'].includes(user.role) : false
  const canViewGraph = Boolean(user && !student)

  const allowedViews = useMemo<View[]>(() => {
    if (!user) return ['Overview']
    const views: View[] = ['Overview']
    if (canUpload) views.push('Upload lab')
    views.push('Documents')
    if (canReview) views.push('Needs review')
    if (canViewGraph) views.push('Related records')
    views.push('Settings')
    return views
  }, [user, canUpload, canReview, canViewGraph])

  const visibleRecords = useMemo(() => {
    if (liveRecords !== null) return liveRecords
    return sampleRecords.filter(r => !student || (r.studentAllowed && !r.restricted))
  }, [liveRecords, student])

  const reviewRecords = useMemo(() => visibleRecords.filter(r => r.status === 'Needs review'), [visibleRecords])
  const reviewCount = reviewRecords.length

  const categories = useMemo(() => {
    const countFor = (label: string) => String(visibleRecords.filter(r => r.group === label).length)
    return [
      { label: 'Faculty', count: countFor('Faculty'), icon: 'F', tint: 'rose', description: 'Research, patents & evaluations' },
      { label: 'Department', count: countFor('Department'), icon: 'D', tint: 'olive', description: 'Grants, notices & records' },
      { label: 'Students', count: countFor('Students'), icon: 'S', tint: 'blue', description: 'Internships, projects & forms' },
    ]
  }, [visibleRecords])

  const filtered = useMemo(() => visibleRecords.filter(r => {
    const term = query.trim().toLowerCase()
    const matches = !term || `${r.name} ${r.category} ${r.owner} ${r.date}`.toLowerCase().includes(term)
      || (term.includes('14/08/2025') && r.date === '14 Aug 2025')
      || (term.includes('august 2025') && r.date.includes('Aug 2025'))
    return matches && (group === 'All groups' || r.group === group)
  }), [visibleRecords, query, group])

  useEffect(() => {
    if (!allowedViews.includes(view)) setView('Overview')
    setSelected(null)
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
    setLiveRecords(null)
    setProfileMenuOpen(false)
    setMenuOpen(false)
    setSelected(null)
    setView('Overview')
  }

  function navigate(next: View) {
    if (!allowedViews.includes(next)) {
      setNotice('Access restricted for your current role.')
      return
    }
    setView(next)
    setMenuOpen(false)
    setProfileMenuOpen(false)
    setSelected(null)
    if (next !== 'Documents') { setQuery(''); setGroup('All groups') }
  }

  function exportCsv() {
    const escape = (v: string) => `"${v.replaceAll('"', '""')}"`
    const rows = [['Filename', 'Category', 'Group', 'Date', 'Owner', 'Status'], ...filtered.map(r => [r.name, r.category, r.group, r.date, r.owner, r.status])]
    const blob = new Blob([rows.map(row => row.map(escape).join(',')).join('\r\n')], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob); const link = document.createElement('a'); link.href = url; link.download = 'campusvault-documents.csv'; link.click(); URL.revokeObjectURL(url)
  }

  if (authLoading) {
    return <div className="auth-loading">Verifying session…</div>
  }

  if (!user || !token) {
    return <AuthPage apiBase={apiBase} onAuthenticated={handleAuthenticated} />
  }

  const portalLabel = student ? 'Student portal' : 'Department portal'

  return <div className="app-shell">
    <div className="sidebar-slot">
      <aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''} ${profileMenuOpen ? 'sidebar-menu-open' : ''}`} aria-label="Sidebar navigation">
        <div className="brand">
          <span className="brand-mark"><span /></span>
          <div className="brand-copy"><strong>folio</strong><small>DOCUMENT HUB</small></div>
          <div className="brand-copy"><strong>CampusVault</strong><small>{student ? 'STUDENT PORTAL' : 'DEPARTMENT PORTAL'}</small></div>
          <button className="mobile-close icon-button" aria-label="Close navigation" onClick={() => setMenuOpen(false)}><X size={19} /></button>
        </div>
        <div className="workspace-select" title="Computer Science — Department workspace">
          <span className="workspace-avatar">CS</span>
          <span><strong>Computer Science</strong><small>Department workspace</small></span>
          <ChevronDown size={15} />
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
              <Icon size={19} strokeWidth={1.8} />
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
                <Settings2 size={16} strokeWidth={1.8} />
                <span>Settings</span>
              </button>
              <button
                type="button"
                role="menuitem"
                className="profile-menu-item danger"
                onClick={signOut}
              >
                <LogOut size={16} strokeWidth={1.8} />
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
              <MoreHorizontal size={18} />
            </button>
          </div>
        </div>
      </aside>
    </div>
    {menuOpen && <button className="scrim" aria-label="Close navigation" onClick={() => setMenuOpen(false)} />}
    <div className={`main-column ${view === 'Related records' ? 'graph-mode' : ''}`}>
      <button className="mobile-menu icon-button" aria-label="Open navigation" onClick={() => setMenuOpen(true)}><Menu size={20} /></button>
      <main>
        {view === 'Overview' && <>
          <div className="page-heading">
            <div>
              <div className="eyebrow">{student ? `STUDENT PORTAL · ${user.roll_number || user.username.toUpperCase()}` : `${TODAY_LABEL} · ${user.role}`}</div>
              <h1>{student ? 'Student overview' : 'Department overview'}</h1>
              <p>{student ? 'Access your verified academic documents and certificates.' : 'Monitor indexed records, classification status, and documents awaiting review.'}</p>
            </div>
            {canUpload && <button className="primary-button" onClick={() => navigate('Upload lab')}><Plus size={18}/> Upload documents</button>}
          </div>
          <div className="stats-grid">
            <Metric label="Visible documents" value={String(visibleRecords.length)} change={student ? 'Matched to your roll number' : 'Across your access scope'} icon={<FolderClosed size={20}/>} tone="blue"/>
            <Metric label="Classified" value={String(visibleRecords.filter(r => r.status === 'Classified').length)} change="Indexed in archive" icon={<Check size={20}/>} tone="olive"/>
            <Metric label="Needs review" value={canReview ? String(reviewCount) : '—'} change={canReview ? 'Awaiting verification' : 'Restricted to Staff/Admin'} icon={<FileSearch size={20}/>} tone="amber"/>
            <Metric label="Portal access" value={user.role} change={portalLabel} icon={<Archive size={20}/>} tone="rose"/>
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
              <div className="category-footer"><ShieldCheck size={17}/><span>Records are organized by RBAC access level and category.</span></div>
            </section>
            <section className="panel activity-panel">
              <div className="section-title"><div><h2>Recent documents</h2><p>Latest visible items for your role.</p></div><button className="small-icon" aria-label="More activity" onClick={() => navigate('Documents')}><MoreHorizontal size={21}/></button></div>
              <div className="activity-list">
                {visibleRecords.length ? visibleRecords.slice(0, 4).map((item, i) => (
                  <div className="activity-item" key={item.id || item.name}>
                    <span className={`activity-symbol ${i === 0 ? 'mint' : i === 1 ? 'lavender' : 'sand'}`}>{i === 0 ? <CloudUpload size={17}/> : i === 1 ? <Check size={17}/> : <FileText size={17}/>}</span>
                    <span><strong>{item.category}</strong><small>{item.name}</small></span>
                    <time>{item.date}</time>
                  </div>
                )) : <div className="empty-manifest">No visible documents in your scope yet.</div>}
              </div>
              <button className="activity-all" onClick={() => navigate('Documents')}>View all documents <ChevronRight size={16}/></button>
            </section>
          </div>
          <section className="panel recent-panel">
            <div className="section-title"><div><h2>Document archive</h2><p>Recently indexed and updated records.</p></div><button className="text-button" onClick={() => navigate('Documents')}>All documents <ChevronRight size={16}/></button></div>
            {visibleRecords.length
              ? <DocumentTable items={visibleRecords.slice(0, 4)} onOpen={setSelected}/>
              : <div className="empty-results"><FileSearch size={28}/><strong>No documents available</strong><p>{student ? 'Documents approved for your roll number will appear here.' : 'Upload documents in the Upload lab to populate your archive.'}</p></div>}
          </section>
        </>}
        {view === 'Upload lab' && canUpload && <UploadLab apiBase={apiBase} token={token} onNotice={setNotice} onBrowseArchive={() => navigate('Documents')}/>}
        {view === 'Documents' && <>
          <div className="page-heading compact"><div><div className="eyebrow">DOCUMENT ARCHIVE</div><h1>Documents</h1><p>Search, filter, and inspect department records.</p></div>{canUpload && <button className="primary-button" onClick={() => navigate('Upload lab')}><Plus size={18}/> Upload documents</button>}</div>
          <section className="panel documents-panel">
            <div className="documents-toolbar">
              <div className="search-box"><Search size={19} /><input aria-label="Search documents" placeholder="Search documents, dates, people..." value={query} onChange={e => setQuery(e.target.value)} />{query && <button aria-label="Clear search" onClick={() => setQuery('')}><X size={16} /></button>}</div>
              <div className="toolbar-right">
                <label className="select-wrap"><SlidersHorizontal size={17}/><select aria-label="Filter group" value={group} onChange={e => setGroup(e.target.value)}><option>All groups</option>{(student ? ['Students'] : ['Faculty', 'Department', 'Students', 'Needs review']).map(g => <option key={g}>{g}</option>)}</select><ChevronDown size={15}/></label>
                <button className="secondary-button export-button" onClick={exportCsv}><ArrowDownToLine size={17}/> Export CSV</button>
              </div>
            </div>
            <div className="table-heading"><strong>{filtered.length} documents</strong><span>{liveRecords !== null ? `${portalLabel} · ${user.role}` : (group === 'All groups' ? 'All department groups' : group)}</span></div>
            <DocumentTable items={filtered} onOpen={setSelected}/>
            {!filtered.length && <div className="empty-results"><FileSearch size={28}/><strong>No matching documents</strong><p>Try another keyword or group.</p></div>}
          </section>
        </>}
        {view === 'Needs review' && canReview && <>
          <div className="page-heading compact">
            <div>
              <div className="eyebrow">QUALITY CONTROL</div>
              <h1>Needs review</h1>
              <p>Verify uncertain scans and confirm document classifications before archiving.</p>
            </div>
            <button className="secondary-button" onClick={() => { setGroup('Needs review'); setView('Documents') }}>Open in Documents</button>
          </div>
          <section className="panel documents-panel">
            <div className="table-heading" style={{ marginTop: 4 }}>
              <strong>{reviewRecords.length} document{reviewRecords.length === 1 ? '' : 's'} awaiting verification</strong>
              <span>Pending classification check</span>
            </div>
            <DocumentTable items={reviewRecords} onOpen={setSelected} />
            {!reviewRecords.length && <div className="empty-results"><Check size={28} /><strong>Queue is clear</strong><p>All uploaded documents have verified classifications.</p></div>}
          </section>
        </>}
        {view === 'Related records' && canViewGraph && <KnowledgeGraph onOpenDocument={(filename) => { const record = visibleRecords.find(item => item.name === filename); if (record) setSelected(record) }}/>}
        {view === 'Settings' && <>
          <div className="page-heading compact"><div><div className="eyebrow">ACCOUNT &amp; RBAC</div><h1>Settings</h1><p>Authenticated session details and role permissions.</p></div></div>
          <section className="panel settings-panel">
            <div className="settings-symbol"><ShieldCheck size={25}/></div>
            <h2>{portalLabel}</h2>
            <p>Access is controlled by your verified backend JWT role. Sign out to switch to a different Student or Department account.</p>
            <div className="setting-detail"><span>Display name</span><strong>{user.display_name}</strong></div>
            <div className="setting-detail"><span>Username</span><strong>@{user.username}</strong></div>
            <div className="setting-detail"><span>RBAC role</span><strong>{user.role}</strong></div>
            {user.roll_number && <div className="setting-detail"><span>Verified roll number</span><strong>{user.roll_number}</strong></div>}
            <div className="setting-detail"><span>Upload documents</span><strong>{canUpload ? 'Allowed' : 'Restricted'}</strong></div>
            <div className="setting-detail"><span>Review queue</span><strong>{canReview ? 'Allowed' : 'Restricted'}</strong></div>
            <div className="setting-detail"><span>Related records graph</span><strong>{canViewGraph ? 'Allowed' : 'Restricted'}</strong></div>
            <div style={{ marginTop: 22 }}>
              <button type="button" className="secondary-button" onClick={signOut}><LogOut size={16}/> Sign out</button>
            </div>
          </section>
        </>}
      </main>
    </div>
    {selected && <div className="drawer-backdrop" onMouseDown={() => setSelected(null)}><aside className="detail-drawer" onMouseDown={e => e.stopPropagation()}><div className="drawer-top"><span>DOCUMENT DETAILS</span><button className="icon-button" aria-label="Close details" onClick={() => setSelected(null)}><X size={20}/></button></div><div className="detail-file"><span className="file-icon large"><FileText size={27}/></span><h2>{selected.name}</h2><p>{selected.id ? `Record ID: ${selected.id}` : `${selected.type} document · ${selected.owner}`}</p></div><div className="detail-section"><h3>Document information</h3>{[['Category', selected.category], ['Group', selected.group], ['Date added', selected.date], ['Owner', selected.owner], ['Status', selected.status], ['Access', selected.restricted ? 'Restricted (Staff only)' : selected.studentAllowed ? 'Staff & Students' : 'Staff only']].map(([label, value]) => <div className="detail-row" key={label}><span>{label}</span><strong>{value}</strong></div>)}</div><div className="detail-message"><LockKeyhole size={18}/><span>{selected.restricted ? 'Restricted record. Access is limited to authorized department staff.' : `Document access and file downloads are scoped to your ${user.role} role.`}</span></div></aside></div>}
    {notice && <div className="toast" role="status"><CircleHelp size={18}/><span>{notice}</span><button aria-label="Dismiss" onClick={() => setNotice('')}><X size={17}/></button></div>}
  </div>
}

function Metric({ label, value, change, icon, tone }: { label: string; value: string; change: string; icon: React.ReactNode; tone: string }) { return <div className="metric-card"><span className={`metric-icon ${tone}`}>{icon}</span><span className="metric-label">{label}</span><strong className="metric-value">{value}</strong><span className="metric-caption">{change}</span></div> }
function DocumentTable({ items, onOpen }: { items: RecordItem[]; onOpen: (item: RecordItem) => void }) { return <div className="table-scroll"><table className="doc-table"><thead><tr><th>DOCUMENT</th><th>CATEGORY</th><th>DATE ADDED</th><th>STATUS</th><th aria-label="Open"/></tr></thead><tbody>{items.map(item => <tr key={item.id || item.name} onClick={() => onOpen(item)} tabIndex={0} onKeyDown={e => { if (e.key === 'Enter') onOpen(item) }}><td><span className="table-file-icon">{item.type === 'PNG' || item.type === 'TIFF' ? <FileImage size={19}/> : <FileText size={19}/>}</span><span className="table-filename"><strong>{item.name}</strong><small>{item.type} · {item.owner}</small></span></td><td><span className="table-category">{item.category}</span></td><td className="table-date">{item.date}</td><td><span className={`table-status ${item.status === 'Classified' ? 'classified' : 'review'}`}><span/>{item.status}</span></td><td><MoreHorizontal size={19}/></td></tr>)}</tbody></table></div> }

createRoot(document.getElementById('root')!).render(<App />)