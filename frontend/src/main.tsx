import React, { useEffect, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Archive, ArrowDownToLine, Check, ChevronDown, ChevronRight, CircleHelp, CloudUpload, FileImage, FileSearch, FileText, FolderClosed, LayoutDashboard, Link2, LockKeyhole, Menu, MoreHorizontal, Plus, Search, Settings2, ShieldCheck, SlidersHorizontal, X } from 'lucide-react'
import './style.css'
import KnowledgeGraph from './KnowledgeGraph'
import UploadLab from './UploadLab'

type View = 'Overview' | 'Upload lab' | 'Documents' | 'Needs review' | 'Related records' | 'Settings'
type Role = 'Staff' | 'Student'
type RecordItem = { name: string; category: string; group: string; date: string; type: string; owner: string; status: string; restricted?: boolean; studentAllowed?: boolean }

const TODAY_LABEL = new Intl.DateTimeFormat('en-GB', {
  weekday: 'long',
  day: '2-digit',
  month: 'long',
  year: 'numeric',
}).format(new Date()).toUpperCase()

const NAV: { label: View; icon: React.ComponentType<{ size?: number; strokeWidth?: number }> }[] = [
  { label: 'Overview', icon: LayoutDashboard }, { label: 'Upload lab', icon: CloudUpload },
  { label: 'Documents', icon: FolderClosed }, { label: 'Needs review', icon: FileSearch },
  { label: 'Related records', icon: Link2 },
]

const records: RecordItem[] = [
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

function App() {
  const [view, setView] = useState<View>('Overview')
  const [role, setRole] = useState<Role>('Staff')
  const [menuOpen, setMenuOpen] = useState(false)
  const [profileMenuOpen, setProfileMenuOpen] = useState(false)
  const profileMenuRef = useRef<HTMLDivElement>(null)
  const [query, setQuery] = useState('')
  const [group, setGroup] = useState('All groups')
  const [selected, setSelected] = useState<RecordItem | null>(null)
  const [notice, setNotice] = useState('')
  const student = role === 'Student'
  const allowedViews: View[] = student ? ['Overview', 'Documents', 'Settings'] : [...NAV.map(n => n.label), 'Settings']
  const visibleRecords = useMemo(() => records.filter(r => !student || (r.studentAllowed && !r.restricted)), [student])
  const reviewRecords = useMemo(() => records.filter(r => r.status === 'Needs review'), [])
  const filtered = useMemo(() => visibleRecords.filter(r => {
    const term = query.trim().toLowerCase()
    const matches = !term || `${r.name} ${r.category} ${r.owner} ${r.date}`.toLowerCase().includes(term)
      || (term.includes('14/08/2025') && r.date === '14 Aug 2025')
      || (term.includes('august 2025') && r.date.includes('Aug 2025'))
    return matches && (group === 'All groups' || r.group === group)
  }), [visibleRecords, query, group])

  useEffect(() => { if (!allowedViews.includes(view)) setView('Overview'); setSelected(null) }, [role])
  useEffect(() => { if (!notice) return; const timer = window.setTimeout(() => setNotice(''), 5000); return () => window.clearTimeout(timer) }, [notice])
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

  function navigate(next: View) { if (!allowedViews.includes(next)) { setNotice('This section is restricted to staff accounts.'); return } setView(next); setMenuOpen(false); setProfileMenuOpen(false); setSelected(null); if (next !== 'Documents') { setQuery(''); setGroup('All groups') } }
  function exportCsv() {
    const escape = (v: string) => `"${v.replaceAll('"', '""')}"`
    const rows = [['Filename', 'Category', 'Group', 'Date', 'Owner', 'Status'], ...filtered.map(r => [r.name, r.category, r.group, r.date, r.owner, r.status])]
    const blob = new Blob([rows.map(row => row.map(escape).join(',')).join('\r\n')], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob); const link = document.createElement('a'); link.href = url; link.download = 'department-documents.csv'; link.click(); URL.revokeObjectURL(url)
  }

  return <div className="app-shell">
    <div className="sidebar-slot">
      <aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''} ${profileMenuOpen ? 'sidebar-menu-open' : ''}`} aria-label="Sidebar navigation">
        <div className="brand">
          <span className="brand-mark"><span /></span>
          <div className="brand-copy"><strong>folio</strong><small>DOCUMENT HUB</small></div>
          <button className="mobile-close icon-button" aria-label="Close navigation" onClick={() => setMenuOpen(false)}><X size={19} /></button>
        </div>
        <div className="workspace-select" title="Computer Science — Department workspace">
          <span className="workspace-avatar">CS</span>
          <span><strong>Computer Science</strong><small>Department workspace</small></span>
          <ChevronDown size={15}/>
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
              {label === 'Needs review' && reviewRecords.length > 0 && <span className="nav-count">{reviewRecords.length}</span>}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom" ref={profileMenuRef}>
          {profileMenuOpen && (
            <div className="profile-menu" role="menu" aria-label="Profile options">
              <div className="profile-menu-label">ACCESS ROLE</div>
              {(['Staff', 'Student'] as Role[]).map(option => (
                <button
                  key={option}
                  type="button"
                  role="menuitemradio"
                  aria-checked={role === option}
                  className={`profile-menu-item ${role === option ? 'selected' : ''}`}
                  onClick={() => {
                    setRole(option)
                    setProfileMenuOpen(false)
                    setMenuOpen(false)
                  }}
                >
                  <ShieldCheck size={16} strokeWidth={1.8}/>
                  <span>{option}</span>
                  {role === option && <Check size={15} className="profile-menu-check"/>}
                </button>
              ))}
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
            </div>
          )}
          <div className="profile" title={`Computer Science (${role})`}>
            <div className="profile-avatar">{student ? 'ST' : 'DA'}</div>
            <span><strong>{student ? 'Student Account' : 'Department Admin'}</strong><small>{role} · Computer Science</small></span>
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
              <div className="eyebrow">{TODAY_LABEL}</div>
              <h1>Department overview</h1>
              <p>Monitor indexed records, recent activity, and documents awaiting review.</p>
            </div>
            {!student && <button className="primary-button" onClick={() => navigate('Upload lab')}><Plus size={18}/> Upload documents</button>}
          </div>
          <div className="stats-grid">
            <Metric label="Total documents" value={student ? '2' : '2,458'} change="Across department archive" icon={<FolderClosed size={20}/>} tone="blue"/>
            <Metric label="Processed this month" value={student ? '1' : '186'} change="Indexed and classified" icon={<Check size={20}/>} tone="olive"/>
            <Metric label="Needs review" value={student ? '0' : String(reviewRecords.length)} change="Awaiting verification" icon={<FileSearch size={20}/>} tone="amber"/>
            <Metric label="Storage used" value={student ? '—' : '24.8 GB'} change="Of 100 GB allocated" icon={<Archive size={20}/>} tone="rose"/>
          </div>
          <div className="overview-grid">
            <section className="panel category-panel">
              <div className="section-title"><div><h2>Browse by category</h2><p>Organized by unit and access level.</p></div><button className="text-button" onClick={() => navigate('Documents')}>View all <ChevronRight size={16}/></button></div>
              <div className="category-list">{categories.filter(c => !student || c.label === 'Students').map(c => <button key={c.label} className="category-row" onClick={() => { setGroup(c.label); setView('Documents') }}><span className={`category-icon ${c.tint}`}>{c.icon}</span><span className="category-info"><strong>{c.label}</strong><small>{c.description}</small></span><span className="category-count">{student ? '2' : c.count}</span><ChevronRight size={17}/></button>)}</div>
              <div className="category-footer"><ShieldCheck size={17}/><span>Records are organized by access level and category.</span></div>
            </section>
            <section className="panel activity-panel">
              <div className="section-title"><div><h2>Recent activity</h2><p>Latest updates in the department archive.</p></div><button className="small-icon" aria-label="More activity" onClick={() => student ? setNotice('Activity history is limited for student accounts.') : navigate('Documents')}><MoreHorizontal size={21}/></button></div>
              <div className="activity-list">{(student ? visibleRecords.slice(0, 2) : records.slice(0, 4)).map((item, i) => <div className="activity-item" key={item.name}><span className={`activity-symbol ${i === 0 ? 'mint' : i === 1 ? 'lavender' : 'sand'}`}>{i === 0 ? <CloudUpload size={17}/> : i === 1 ? <Check size={17}/> : <FileText size={17}/>}</span><span><strong>{i === 0 ? 'New document added' : i === 1 ? 'Document classified' : 'Record updated'}</strong><small>{item.name}</small></span><time>{i === 0 ? '2h ago' : i === 1 ? '5h ago' : 'Yesterday'}</time></div>)}</div>
              <button className="activity-all" onClick={() => navigate('Documents')}>View all activity <ChevronRight size={16}/></button>
            </section>
          </div>
          <section className="panel recent-panel">
            <div className="section-title"><div><h2>Recent documents</h2><p>Recently indexed and updated records.</p></div><button className="text-button" onClick={() => navigate('Documents')}>All documents <ChevronRight size={16}/></button></div>
            <DocumentTable items={visibleRecords.slice(0, 4)} onOpen={setSelected}/>
          </section>
        </>}
        {view === 'Upload lab' && <UploadLab onNotice={setNotice} onBrowseArchive={() => navigate('Documents')}/>}
        {view === 'Documents' && <>
          <div className="page-heading compact">
            <div>
              <div className="eyebrow">DOCUMENT ARCHIVE</div>
              <h1>Documents</h1>
              <p>Search, filter, and inspect department records.</p>
            </div>
            {!student && <button className="primary-button" onClick={() => navigate('Upload lab')}><Plus size={18}/> Upload documents</button>}
          </div>
          <section className="panel documents-panel">
            <div className="documents-toolbar">
              <div className="search-box"><Search size={19}/><input aria-label="Search documents" placeholder="Search documents, dates, people..." value={query} onChange={e => setQuery(e.target.value)}/>{query && <button aria-label="Clear search" onClick={() => setQuery('')}><X size={16}/></button>}</div>
              <div className="toolbar-right">
                <label className="select-wrap"><SlidersHorizontal size={17}/><select aria-label="Filter group" value={group} onChange={e => setGroup(e.target.value)}><option>All groups</option>{(student ? ['Students'] : ['Faculty','Department','Students','Needs review']).map(g => <option key={g}>{g}</option>)}</select><ChevronDown size={15}/></label>
                <button className="secondary-button export-button" onClick={exportCsv}><ArrowDownToLine size={17}/> Export CSV</button>
              </div>
            </div>
            <div className="table-heading"><strong>{filtered.length} documents</strong><span>{group === 'All groups' ? 'All department groups' : group}</span></div>
            <DocumentTable items={filtered} onOpen={setSelected}/>
            {!filtered.length && <div className="empty-results"><FileSearch size={28}/><strong>No matching documents</strong><p>Try another keyword or group.</p></div>}
          </section>
        </>}
        {view === 'Needs review' && <>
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
            <DocumentTable items={reviewRecords} onOpen={setSelected}/>
            {!reviewRecords.length && <div className="empty-results"><Check size={28}/><strong>Queue is clear</strong><p>All uploaded documents have verified classifications.</p></div>}
          </section>
        </>}
        {view === 'Related records' && <KnowledgeGraph onOpenDocument={(filename) => { const record = records.find(item => item.name === filename); if (record) setSelected(record) }}/>}
        {view === 'Settings' && <>
          <div className="page-heading compact">
            <div>
              <div className="eyebrow">WORKSPACE PREFERENCES</div>
              <h1>Settings</h1>
              <p>Manage workspace role, document access policies, and indexing defaults.</p>
            </div>
          </div>
          <section className="panel settings-panel">
            <div className="settings-symbol"><ShieldCheck size={25}/></div>
            <h2>Access role</h2>
            <p>Switch between Staff and Student views to verify document visibility and workspace permissions.</p>
            <div className="role-switch">
              <button className={role === 'Staff' ? 'selected' : ''} onClick={() => setRole('Staff')}>Staff</button>
              <button className={role === 'Student' ? 'selected' : ''} onClick={() => setRole('Student')}>Student</button>
            </div>
            <div className="setting-detail"><span>Department</span><strong>Computer Science</strong></div>
            <div className="setting-detail"><span>Classification engine</span><strong>Automated OCR &amp; taxonomy rules</strong></div>
            <div className="setting-detail"><span>Access policy</span><strong>Role-based document permissions</strong></div>
          </section>
        </>}
      </main>
    </div>
    {selected && <div className="drawer-backdrop" onMouseDown={() => setSelected(null)}><aside className="detail-drawer" onMouseDown={e => e.stopPropagation()}><div className="drawer-top"><span>DOCUMENT DETAILS</span><button className="icon-button" aria-label="Close details" onClick={() => setSelected(null)}><X size={20}/></button></div><div className="detail-file"><span className="file-icon large"><FileText size={27}/></span><h2>{selected.name}</h2><p>{selected.type} document · {selected.owner}</p></div><div className="detail-section"><h3>Document information</h3>{[['Category',selected.category],['Group',selected.group],['Date added',selected.date],['Owner',selected.owner],['Status',selected.status],['Access',selected.restricted ? 'Restricted (Staff only)' : selected.studentAllowed ? 'Staff & Students' : 'Staff only']].map(([label,value]) => <div className="detail-row" key={label}><span>{label}</span><strong>{value}</strong></div>)}</div><div className="detail-message"><LockKeyhole size={18}/><span>{selected.restricted ? 'Restricted record. Access is limited to authorized department staff.' : 'Access is governed by department role policies and recorded in the audit log.'}</span></div></aside></div>}
    {notice && <div className="toast" role="status"><CircleHelp size={18}/><span>{notice}</span><button aria-label="Dismiss" onClick={() => setNotice('')}><X size={17}/></button></div>}
  </div>
}

function Metric({ label, value, change, icon, tone }: { label: string; value: string; change: string; icon: React.ReactNode; tone: string }) { return <div className="metric-card"><span className={`metric-icon ${tone}`}>{icon}</span><span className="metric-label">{label}</span><strong className="metric-value">{value}</strong><span className="metric-caption">{change}</span></div> }
function DocumentTable({ items, onOpen }: { items: RecordItem[]; onOpen: (item: RecordItem) => void }) { return <div className="table-scroll"><table className="doc-table"><thead><tr><th>DOCUMENT</th><th>CATEGORY</th><th>DATE ADDED</th><th>STATUS</th><th aria-label="Open"/></tr></thead><tbody>{items.map(item => <tr key={item.name} onClick={() => onOpen(item)} tabIndex={0} onKeyDown={e => { if (e.key === 'Enter') onOpen(item) }}><td><span className="table-file-icon">{item.type === 'PNG' || item.type === 'TIFF' ? <FileImage size={19}/> : <FileText size={19}/>}</span><span className="table-filename"><strong>{item.name}</strong><small>{item.type} · {item.owner}</small></span></td><td><span className="table-category">{item.category}</span></td><td className="table-date">{item.date}</td><td><span className={`table-status ${item.status === 'Classified' ? 'classified' : 'review'}`}><span/>{item.status}</span></td><td><MoreHorizontal size={19}/></td></tr>)}</tbody></table></div> }

createRoot(document.getElementById('root')!).render(<App />)
