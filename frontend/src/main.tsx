import React, { useEffect, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Activity, Archive, ArrowDownToLine, ArrowUpRight, Bell, Check, ChevronDown, ChevronLeft, ChevronRight, CircleHelp, Clock3, CloudUpload, FileImage, FileSearch, FileText, FolderClosed, LayoutDashboard, Link2, LockKeyhole, Menu, MoreHorizontal, Plus, Search, Settings2, ShieldCheck, SlidersHorizontal, Sparkles, Trash2, X } from 'lucide-react'
import './style.css'
import KnowledgeGraph from './KnowledgeGraph'

type View = 'Overview' | 'Upload lab' | 'Documents' | 'Needs review' | 'Related records' | 'Audit trail' | 'Settings'
type Role = 'Staff' | 'Student'
type Stage = 'staged' | 'intake' | 'awaiting' | 'uploading' | 'submitted' | 'failed'
type Staged = { id: string; file: File; stage: Stage; error?: string }
type RecordItem = { name: string; category: string; group: string; date: string; type: string; owner: string; status: string; restricted?: boolean; studentAllowed?: boolean }

const NAV: { label: View; icon: React.ComponentType<{ size?: number; strokeWidth?: number }> }[] = [
  { label: 'Overview', icon: LayoutDashboard }, { label: 'Upload lab', icon: CloudUpload },
  { label: 'Documents', icon: FolderClosed }, { label: 'Needs review', icon: FileSearch },
  { label: 'Related records', icon: Link2 }, { label: 'Audit trail', icon: Activity },
]

const records: RecordItem[] = [
  { name: 'AI Research Grant Sanction.pdf', category: 'Grant sanction', group: 'Department', date: '14 Aug 2025', type: 'PDF', owner: 'Dr. Meera Shah', status: 'Classified' },
  { name: 'Patent Application — IoT Sensor.pdf', category: 'Patent', group: 'Faculty', date: '12 Aug 2025', type: 'PDF', owner: 'Prof. A. Menon', status: 'Classified' },
  { name: 'Internship Certificate — Aarav.pdf', category: 'Internship', group: 'Students', date: '08 Aug 2025', type: 'PDF', owner: 'Aarav Patel', status: 'Classified', studentAllowed: true },
  { name: 'Department Circular 2025-08.png', category: 'Circular', group: 'Department', date: '06 Aug 2025', type: 'PNG', owner: 'Department office', status: 'Classified' },
  { name: 'Project Report — Vision Lab.pdf', category: 'Project report', group: 'Students', date: '02 Aug 2025', type: 'PDF', owner: 'Aarav Patel', status: 'Classified', studentAllowed: true },
  { name: 'Scan 024 — classification pending.tif', category: 'Unassigned', group: 'Needs review', date: '30 Jul 2025', type: 'TIFF', owner: 'Department office', status: 'Needs review', restricted: true },
  { name: 'Exam disciplinary notice.pdf', category: 'UFM / disciplinary', group: 'Students', date: '29 Jul 2025', type: 'PDF', owner: 'Examination office', status: 'Restricted', restricted: true },
]

const categories = [
  { label: 'Faculty', count: '428', icon: 'F', tint: 'rose', description: 'Research, patents & evaluations' },
  { label: 'Department', count: '1,184', icon: 'D', tint: 'olive', description: 'Grants, notices & records' },
  { label: 'Students', count: '846', icon: 'S', tint: 'blue', description: 'Internships, projects & forms' },
]

const formatBytes = (bytes: number) => bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`
const apiBase = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '')

function App() {
  const [view, setView] = useState<View>('Overview')
  const [role, setRole] = useState<Role>('Staff')
  const [menuOpen, setMenuOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [group, setGroup] = useState('All groups')
  const [selected, setSelected] = useState<RecordItem | null>(null)
  const [staged, setStaged] = useState<Staged[]>([])
  const [dragging, setDragging] = useState(false)
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const student = role === 'Student'
  const allowedViews: View[] = student ? ['Overview', 'Upload lab', 'Documents', 'Settings'] : [...NAV.map(n => n.label), 'Settings']
  const visibleRecords = useMemo(() => records.filter(r => !student || (r.studentAllowed && !r.restricted)), [student])
  const filtered = useMemo(() => visibleRecords.filter(r => {
    const term = query.trim().toLowerCase()
    const matches = !term || `${r.name} ${r.category} ${r.owner} ${r.date}`.toLowerCase().includes(term)
      || (term.includes('14/08/2025') && r.date === '14 Aug 2025')
      || (term.includes('august 2025') && r.date.includes('Aug 2025'))
    return matches && (group === 'All groups' || r.group === group)
  }), [visibleRecords, query, group])

  useEffect(() => { if (!allowedViews.includes(view)) setView('Overview'); setSelected(null) }, [role])
  useEffect(() => { if (!notice) return; const timer = window.setTimeout(() => setNotice(''), 5000); return () => window.clearTimeout(timer) }, [notice])

  function navigate(next: View) { setView(next); setMenuOpen(false); setSelected(null); if (next !== 'Documents') { setQuery(''); setGroup('All groups') } }
  function addFiles(list: FileList | File[]) {
    const files = Array.from(list)
    const accepted: Staged[] = []
    let rejected = 0
    for (const file of files) {
      const valid = /\.(pdf|png|jpe?g|tiff?|webp)$/i.test(file.name) && file.size <= 25 * 1024 * 1024
      if (valid) accepted.push({ id: crypto.randomUUID(), file, stage: 'staged' })
      else rejected++
    }
    setStaged(current => [...current, ...accepted])
    if (rejected) setNotice(`${rejected} file${rejected > 1 ? 's' : ''} skipped. Use PDF, PNG, JPG, TIFF or WEBP up to 25 MB.`)
  }
  async function dumpDocuments() {
    const batch = staged.filter(item => item.stage === 'staged' || item.stage === 'failed' || item.stage === 'awaiting')
    if (!batch.length || busy) return
    setBusy(true)
    setStaged(current => current.map(item => batch.some(b => b.id === item.id) ? { ...item, stage: 'intake' } : item))
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (!reduced) await new Promise(resolve => window.setTimeout(resolve, 820))
    if (!apiBase) {
      setStaged(current => current.map(item => batch.some(b => b.id === item.id) ? { ...item, stage: 'awaiting' } : item))
      setNotice('Files are staged locally. Connect an API to submit them for OCR and classification.')
      setBusy(false)
      return
    }
    try {
      const create = await fetch(`${apiBase}/batches`, { method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ files: batch.map(item => ({ clientFileId: item.id, filename: item.file.name })) }) })
      if (!create.ok) throw new Error(`Batch request failed (${create.status})`)
      const { id: batchId } = await create.json()
      if (!batchId) throw new Error('Batch response has no ID')
      for (const item of batch) {
        setStaged(current => current.map(x => x.id === item.id ? { ...x, stage: 'uploading' } : x))
        const body = new FormData(); body.append('file', item.file); body.append('clientFileId', item.id)
        try {
          const result = await fetch(`${apiBase}/batches/${encodeURIComponent(batchId)}/files`, { method: 'POST', credentials: 'include', headers: { 'Idempotency-Key': item.id }, body })
          if (!result.ok) throw new Error(`Upload failed (${result.status})`)
          setStaged(current => current.map(x => x.id === item.id ? { ...x, stage: 'submitted' } : x))
        } catch (error) { setStaged(current => current.map(x => x.id === item.id ? { ...x, stage: 'failed', error: String(error) } : x)) }
      }
      setNotice('Files submitted. Classification results require the connected backend.')
    } catch (error) {
      setStaged(current => current.map(x => batch.some(b => b.id === x.id) ? { ...x, stage: 'failed', error: String(error) } : x))
      setNotice('Could not start the batch. Check the API connection and retry.')
    } finally { setBusy(false) }
  }
  function exportCsv() {
    const escape = (v: string) => `"${v.replaceAll('"', '""')}"`
    const rows = [['Filename', 'Category', 'Group', 'Date', 'Owner', 'Status'], ...filtered.map(r => [r.name, r.category, r.group, r.date, r.owner, r.status])]
    const blob = new Blob([rows.map(row => row.map(escape).join(',')).join('\r\n')], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob); const link = document.createElement('a'); link.href = url; link.download = 'sample-documents.csv'; link.click(); URL.revokeObjectURL(url)
  }

  return <div className="app-shell">
    <aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''}`}>
      <div className="brand"><span className="brand-mark"><span /></span><div><strong>folio</strong><small>DOCUMENT HUB</small></div><button className="mobile-close icon-button" aria-label="Close navigation" onClick={() => setMenuOpen(false)}><X size={19} /></button></div>
      <div className="workspace-select"><span className="workspace-avatar">CS</span><span><strong>Computer Science</strong><small>Department workspace</small></span><ChevronDown size={15}/></div>
      <div className="nav-label">WORKSPACE</div>
      <nav aria-label="Main navigation">{NAV.filter(n => allowedViews.includes(n.label)).map(({ label, icon: Icon }) => <button key={label} className={`nav-item ${view === label ? 'active' : ''}`} onClick={() => navigate(label)}><Icon size={19} strokeWidth={1.8}/><span>{label}</span>{label === 'Needs review' && <span className="nav-count">3</span>}</button>)}</nav>
      <div className="sidebar-bottom"><div className="nav-label">PREFERENCES</div><button className={`nav-item ${view === 'Settings' ? 'active' : ''}`} onClick={() => navigate('Settings')}><Settings2 size={19} strokeWidth={1.8}/><span>Settings</span></button><div className="sidebar-help"><span className="help-icon"><CircleHelp size={19}/></span><strong>Need a hand?</strong><p>Keep your department archive organized and easy to find.</p><button onClick={() => setNotice('Help documentation will be available when the backend is connected.')}>View help center <ArrowUpRight size={14}/></button></div><div className="profile"><div className="profile-avatar">OM</div><span><strong>Workspace preview</strong><small>{role} view</small></span><MoreHorizontal size={18}/></div></div>
    </aside>
    {menuOpen && <button className="scrim" aria-label="Close navigation" onClick={() => setMenuOpen(false)}/>}
    <div className="main-column">
      <header className="topbar"><div className="breadcrumbs"><button className="mobile-menu icon-button" aria-label="Open navigation" onClick={() => setMenuOpen(true)}><Menu size={20}/></button><span>Workspace</span><ChevronRight size={15}/><strong>{view}</strong></div><div className="top-actions"><span className="preview-pill"><span/> INTERFACE PREVIEW</span><button className="icon-button top-help" aria-label="Help" onClick={() => setNotice('This is an interface preview with sample records.') }><CircleHelp size={19}/></button><button className="icon-button top-help" aria-label="Notifications" onClick={() => setNotice('No new notifications in this preview.')}><Bell size={19}/></button><div className="top-avatar">OM</div></div></header>
      <main>
        {view === 'Overview' && <><div className="page-heading"><div><div className="eyebrow">THURSDAY, 03 DECEMBER 2026</div><h1>Good afternoon, team <span className="wave">✳</span></h1><p>Here’s what’s happening in your document workspace.</p></div><button className="primary-button" onClick={() => navigate('Upload lab')}><Plus size={18}/> Upload documents</button></div><div className="preview-note"><Sparkles size={17}/><span>Explore the interface with sample records. Connect your department API for live data, OCR, and permissions.</span><button onClick={() => setNotice('Set VITE_API_BASE_URL to enable upload requests to your backend.')} aria-label="About API connection"><CircleHelp size={17}/></button></div><div className="stats-grid"><Metric label="Total documents" value={student ? '2' : '2,458'} change="Across your archive" icon={<FolderClosed size={20}/>} tone="blue"/><Metric label="Processed this month" value={student ? '1' : '186'} change="Recent additions" icon={<Check size={20}/>} tone="olive"/><Metric label="Needs review" value={student ? '0' : '3'} change="Awaiting a decision" icon={<FileSearch size={20}/>} tone="amber"/><Metric label="Storage used" value={student ? '—' : '24.8 GB'} change="Sample workspace" icon={<Archive size={20}/>} tone="rose"/></div><div className="overview-grid"><section className="panel category-panel"><div className="section-title"><div><h2>Browse by category</h2><p>Everything in its place.</p></div><button className="text-button" onClick={() => navigate('Documents')}>View all <ChevronRight size={16}/></button></div><div className="category-list">{categories.filter(c => !student || c.label === 'Students').map(c => <button key={c.label} className="category-row" onClick={() => { setGroup(c.label); setView('Documents') }}><span className={`category-icon ${c.tint}`}>{c.icon}</span><span className="category-info"><strong>{c.label}</strong><small>{c.description}</small></span><span className="category-count">{student ? '2' : c.count}</span><ChevronRight size={17}/></button>)}</div><div className="category-footer"><ShieldCheck size={17}/><span>Records are organized by access level and category.</span></div></section><section className="panel activity-panel"><div className="section-title"><div><h2>Recent activity</h2><p>The latest changes in your workspace.</p></div><button className="small-icon" aria-label="More activity" onClick={() => student ? setNotice('Activity is limited in Student preview.') : navigate('Audit trail')}><MoreHorizontal size={21}/></button></div><div className="activity-list">{(student ? visibleRecords.slice(0, 2) : records.slice(0, 4)).map((item, i) => <div className="activity-item" key={item.name}><span className={`activity-symbol ${i === 0 ? 'mint' : i === 1 ? 'lavender' : 'sand'}`}>{i === 0 ? <CloudUpload size={17}/> : i === 1 ? <Check size={17}/> : <FileText size={17}/>}</span><span><strong>{i === 0 ? 'New document added' : i === 1 ? 'Document classified' : 'Record updated'}</strong><small>{item.name}</small></span><time>{i === 0 ? '2h ago' : i === 1 ? '5h ago' : 'Yesterday'}</time></div>)}</div><button className="activity-all" onClick={() => student ? navigate('Documents') : navigate('Audit trail')}>View all activity <ChevronRight size={16}/></button></section></div><section className="panel recent-panel"><div className="section-title"><div><h2>Recent documents</h2><p>Pick up where you left off.</p></div><button className="text-button" onClick={() => navigate('Documents')}>All documents <ChevronRight size={16}/></button></div><DocumentTable items={visibleRecords.slice(0, 4)} onOpen={setSelected}/></section></>}
        {view === 'Upload lab' && <><div className="page-heading compact"><div><div className="eyebrow">DOCUMENT PROCESSING</div><h1>Upload lab</h1><p>Bring documents in. Follow each file from intake to its verified result.</p></div><span className="surface-chip"><span className="chip-dot"/> {apiBase ? 'API configured' : 'Local preview'}</span></div><div className="upload-layout"><section className="panel upload-left"><div className="section-title"><div><h2>New batch</h2><p>PDF, PNG, JPG, TIFF or WEBP · 25 MB each</p></div></div><input ref={fileInput} className="visually-hidden" type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp" onChange={e => { if (e.target.files) addFiles(e.target.files); e.target.value = '' }}/><div className={`dropzone ${dragging ? 'dragging' : ''}`} onDragOver={e => { e.preventDefault(); setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={e => { e.preventDefault(); setDragging(false); if (e.dataTransfer.files) addFiles(e.dataTransfer.files) }}><span className="dropzone-icon"><CloudUpload size={26} strokeWidth={1.7}/></span><strong>Drop your files here</strong><p>or choose documents from your device</p><button className="secondary-button" onClick={() => fileInput.current?.click()}>Browse files</button></div><div className="manifest-head"><strong>Batch manifest</strong><span>{staged.length} files</span></div><div className="manifest">{staged.length ? staged.map(item => <div className="manifest-item" key={item.id}><span className="file-icon">{/\.(png|jpe?g|webp|tiff?)$/i.test(item.file.name) ? <FileImage size={20}/> : <FileText size={20}/>}</span><span className="manifest-name"><strong title={item.file.name}>{item.file.name}</strong><small>{formatBytes(item.file.size)} · {item.stage === 'awaiting' ? 'Awaiting API' : item.stage === 'submitted' ? 'Submitted' : item.stage === 'uploading' ? 'Uploading' : item.stage === 'intake' ? 'Entering intake' : item.stage === 'failed' ? 'Failed — retry available' : 'Ready to submit'}</small></span>{item.stage === 'staged' || item.stage === 'awaiting' || item.stage === 'failed' ? <button className="small-icon" aria-label={`Remove ${item.file.name}`} onClick={() => setStaged(current => current.filter(x => x.id !== item.id))}><X size={17}/></button> : <span className={`status-dot ${item.stage}`}/>}</div>) : <div className="empty-manifest">Selected files will appear here.</div>}</div><button className="primary-button dump-button" disabled={!staged.some(x => x.stage === 'staged' || x.stage === 'failed' || x.stage === 'awaiting') || busy} onClick={() => void dumpDocuments()}><CloudUpload size={18}/> {busy ? 'Preparing batch…' : `Dump ${staged.filter(x => x.stage === 'staged' || x.stage === 'failed' || x.stage === 'awaiting').length} document${staged.filter(x => x.stage === 'staged' || x.stage === 'failed' || x.stage === 'awaiting').length === 1 ? '' : 's'}`}</button></section><section className="panel funnel-panel"><div className="funnel-head"><div><span className="eyebrow">LIVE WORKSPACE</span><h2>Processing flow</h2></div><span className="scene-mode">2D overview</span></div><div className="flow-stage"><div className="flow-dots"><span/><span/><span/><span/><span/></div>{busy && staged.filter(x => x.stage === "intake").slice(0, 3).map((item, index) => <span className="flying-document" style={{ animationDelay: `${index * 110}ms` }} key={item.id}><FileText size={16}/></span>)}<div className="flow-step step-staged"><span className="step-icon"><FileText size={20}/></span><span><strong>Staged documents</strong><small>{staged.filter(x => x.stage === 'staged').length} ready</small></span></div><div className="flow-line"/><div className={`intake-vessel ${busy ? 'active' : ''}`}><div className="vessel-mouth"/><div className="vessel-body"><span className="vessel-ring ring-one"/><span className="vessel-ring ring-two"/><span className="vessel-core">{busy ? <span className="processing-pulse"/> : <CloudUpload size={28} strokeWidth={1.3}/>}</span></div><div className="vessel-neck"/></div><div className="flow-line short"/><div className="flow-step step-intake"><span className="step-icon"><Sparkles size={20}/></span><span><strong>Intake & processing</strong><small>{staged.filter(x => ['intake','awaiting','uploading','submitted'].includes(x.stage)).length} files at intake</small></span></div><div className="branch-lines"><span/><span/><span/></div><div className="destination-grid"><div><span className="destination-symbol rose">F</span><strong>Faculty</strong><small>Verified results</small></div><div><span className="destination-symbol olive">D</span><strong>Department</strong><small>Verified results</small></div><div><span className="destination-symbol blue">S</span><strong>Students</strong><small>Verified results</small></div></div></div><div className="flow-foot"><LockKeyhole size={16}/><span>Files are routed only after the backend confirms their category.</span></div></section><section className="panel upload-right"><div className="section-title"><div><h2>Batch status</h2><p>Every stage, clearly accounted for.</p></div></div><div className="batch-status-list"><StatusRow label="Ready to submit" count={staged.filter(x => x.stage === 'staged').length} tone="neutral"/><StatusRow label="At intake" count={staged.filter(x => ['intake','awaiting','uploading'].includes(x.stage)).length} tone="blue"/><StatusRow label="Submitted" count={staged.filter(x => x.stage === 'submitted').length} tone="green"/><StatusRow label="Action required" count={staged.filter(x => x.stage === 'failed').length} tone="amber"/></div><div className="inspector-note"><span><ShieldCheck size={19}/></span><strong>Honest processing status</strong><p>OCR, classification and extracted details appear only when your backend reports them. This preview does not invent results.</p></div><button className="text-button inspector-link" onClick={() => navigate('Documents')}>Browse sample archive <ChevronRight size={16}/></button></section></div></>}
        {view === 'Documents' && <><div className="page-heading compact"><div><div className="eyebrow">YOUR ARCHIVE</div><h1>Documents</h1><p>Find the right record, without the folder hunt.</p></div><button className="primary-button" onClick={() => navigate('Upload lab')}><Plus size={18}/> Upload documents</button></div><section className="panel documents-panel"><div className="documents-toolbar"><div className="search-box"><Search size={19}/><input aria-label="Search documents" placeholder="Search documents, dates, people..." value={query} onChange={e => setQuery(e.target.value)}/>{query && <button aria-label="Clear search" onClick={() => setQuery('')}><X size={16}/></button>}</div><div className="toolbar-right"><label className="select-wrap"><SlidersHorizontal size={17}/><select aria-label="Filter group" value={group} onChange={e => setGroup(e.target.value)}><option>All groups</option>{(student ? ['Students'] : ['Faculty','Department','Students','Needs review']).map(g => <option key={g}>{g}</option>)}</select><ChevronDown size={15}/></label><button className="secondary-button export-button" onClick={exportCsv}><ArrowDownToLine size={17}/> Export sample CSV</button></div></div><div className="table-heading"><strong>{filtered.length} documents</strong><span>Sample archive · Local search</span></div><DocumentTable items={filtered} onOpen={setSelected}/>{!filtered.length && <div className="empty-results"><FileSearch size={28}/><strong>No matching documents</strong><p>Try another keyword or group.</p></div>}</section></>}
        {view === 'Needs review' && <SimplePage eyebrow="QUALITY CONTROL" title="Needs review" subtitle="Give uncertain scans a second look before they join the archive." icon={<FileSearch size={30}/>} heading="Review queue" body="Sample items are shown here. Connect the backend to inspect scans, correct fields and confirm classifications." action={() => { setGroup('Needs review'); setView('Documents') }} actionLabel="View sample item"/>}
        {view === 'Related records' && <KnowledgeGraph onOpenDocument={(filename) => { const record = records.find(item => item.name === filename); if (record) setSelected(record) }}/>}
        {view === 'Audit trail' && <SimplePage eyebrow="ACCOUNTABILITY" title="Audit trail" subtitle="A reliable history of changes across the workspace." icon={<Activity size={30}/>} heading="Activity with context" body="The immutable audit trail must come from the backend. This preview does not fabricate audit events." action={() => navigate('Overview')} actionLabel="Back to overview"/>}
        {view === 'Settings' && <><div className="page-heading compact"><div><div className="eyebrow">WORKSPACE PREFERENCES</div><h1>Settings</h1><p>Preview the interface as a staff or student user.</p></div></div><section className="panel settings-panel"><div className="settings-symbol"><ShieldCheck size={25}/></div><h2>Preview access</h2><p>Switching views only filters this sample interface. Your production backend must enforce permissions for every request and file.</p><div className="role-switch"><button className={role === 'Staff' ? 'selected' : ''} onClick={() => setRole('Staff')}>Staff preview</button><button className={role === 'Student' ? 'selected' : ''} onClick={() => setRole('Student')}>Student preview</button></div><div className="setting-detail"><span>API connection</span><strong>{apiBase ? 'Configured' : 'Not configured'}</strong></div><div className="setting-detail"><span>Data shown</span><strong>Sample records</strong></div></section></>}
      </main>
    </div>
    {selected && <div className="drawer-backdrop" onMouseDown={() => setSelected(null)}><aside className="detail-drawer" onMouseDown={e => e.stopPropagation()}><div className="drawer-top"><span>DOCUMENT DETAILS</span><button className="icon-button" aria-label="Close details" onClick={() => setSelected(null)}><X size={20}/></button></div><div className="detail-file"><span className="file-icon large"><FileText size={27}/></span><h2>{selected.name}</h2><p>Sample record · Preview unavailable</p></div><div className="detail-section"><h3>Document information</h3>{[['Category',selected.category],['Group',selected.group],['Date',selected.date],['Owner',selected.owner],['Status',selected.status]].map(([label,value]) => <div className="detail-row" key={label}><span>{label}</span><strong>{value}</strong></div>)}</div><div className="detail-message"><LockKeyhole size={18}/><span>Authenticated previews, version history and edits require a connected backend.</span></div></aside></div>}
    {notice && <div className="toast" role="status"><CircleHelp size={18}/><span>{notice}</span><button aria-label="Dismiss" onClick={() => setNotice('')}><X size={17}/></button></div>}
  </div>
}

function Metric({ label, value, change, icon, tone }: { label: string; value: string; change: string; icon: React.ReactNode; tone: string }) { return <div className="metric-card"><span className={`metric-icon ${tone}`}>{icon}</span><span className="metric-label">{label}</span><strong className="metric-value">{value}</strong><span className="metric-caption">{change}</span></div> }
function StatusRow({ label, count, tone }: { label: string; count: number; tone: string }) { return <div className="status-row"><span className={`status-indicator ${tone}`}/><span>{label}</span><strong>{count}</strong></div> }
function DocumentTable({ items, onOpen }: { items: RecordItem[]; onOpen: (item: RecordItem) => void }) { return <div className="table-scroll"><table className="doc-table"><thead><tr><th>DOCUMENT</th><th>CATEGORY</th><th>DATE ADDED</th><th>STATUS</th><th aria-label="Open"/></tr></thead><tbody>{items.map(item => <tr key={item.name} onClick={() => onOpen(item)} tabIndex={0} onKeyDown={e => { if (e.key === 'Enter') onOpen(item) }}><td><span className="table-file-icon">{item.type === 'PNG' || item.type === 'TIFF' ? <FileImage size={19}/> : <FileText size={19}/>}</span><span className="table-filename"><strong>{item.name}</strong><small>{item.type} · {item.owner}</small></span></td><td><span className="table-category">{item.category}</span></td><td className="table-date">{item.date}</td><td><span className={`table-status ${item.status === 'Classified' ? 'classified' : 'review'}`}><span/>{item.status}</span></td><td><MoreHorizontal size={19}/></td></tr>)}</tbody></table></div> }
function SimplePage({ eyebrow, title, subtitle, icon, heading, body, action, actionLabel }: { eyebrow: string; title: string; subtitle: string; icon: React.ReactNode; heading: string; body: string; action: () => void; actionLabel: string }) { return <><div className="page-heading compact"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p>{subtitle}</p></div></div><section className="panel simple-panel"><span className="simple-icon">{icon}</span><h2>{heading}</h2><p>{body}</p><button className="secondary-button" onClick={action}>{actionLabel}</button></section></> }

createRoot(document.getElementById('root')!).render(<App />)
