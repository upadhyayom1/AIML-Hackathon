import { useRef, useState } from 'react'
import { ChevronRight, CloudUpload, FileImage, FileText, Layers, LockKeyhole, ShieldCheck, X } from 'lucide-react'

type Stage = 'staged' | 'intake' | 'awaiting' | 'uploading' | 'submitted' | 'failed'
type Staged = { id: string; file: File; stage: Stage; error?: string }

const formatBytes = (bytes: number) => bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`
const defaultApiBase = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')

type UploadLabProps = {
  apiBase?: string
  token?: string
  onNotice?: (message: string) => void
  onBrowseArchive?: () => void
}

export default function UploadLab({ apiBase = defaultApiBase, token = '', onNotice, onBrowseArchive }: UploadLabProps) {
  const [staged, setStaged] = useState<Staged[]>([])
  const [dragging, setDragging] = useState(false)
  const [busy, setBusy] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)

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
    if (rejected) onNotice?.(`${rejected} file${rejected > 1 ? 's' : ''} skipped. Use PDF, PNG, JPG, TIFF or WEBP up to 25 MB.`)
  }

  async function dumpDocuments() {
    const batch = staged.filter(item => item.stage === 'staged' || item.stage === 'failed' || item.stage === 'awaiting')
    if (!batch.length || busy) return
    setBusy(true)
    setStaged(current => current.map(item => batch.some(b => b.id === item.id) ? { ...item, stage: 'intake' } : item))
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (!reduced) await new Promise(resolve => window.setTimeout(resolve, 820))
    if (!apiBase || !token) {
      setStaged(current => current.map(item => batch.some(b => b.id === item.id) ? { ...item, stage: 'awaiting' } : item))
      onNotice?.('Files are staged locally. Sign in with a Department Admin session to submit them.')
      setBusy(false)
      return
    }
    try {
      setStaged(current => current.map(x => batch.some(b => b.id === x.id) ? { ...x, stage: 'uploading' } : x))
      const body = new FormData()
      for (const item of batch) body.append('files', item.file)
      const response = await fetch(`${apiBase}/documents/upload`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body,
      })
      const payload = await response.json().catch(() => ({}))
      if (!response.ok && !Array.isArray(payload?.items)) {
        throw new Error(typeof payload?.detail === 'string' ? payload.detail : `Upload failed (${response.status})`)
      }
      const resultItems: Array<{ filename?: string; status?: string; error_message?: string }> = Array.isArray(payload?.items) ? payload.items : []
      let submittedCount = 0
      let failedCount = 0
      setStaged(current => current.map(item => {
        const batchIdx = batch.findIndex(b => b.id === item.id)
        if (batchIdx === -1) return item
        const entry = resultItems[batchIdx]
        if (entry?.status === 'QUEUED') {
          submittedCount++
          return { ...item, stage: 'submitted', error: undefined }
        }
        failedCount++
        return { ...item, stage: 'failed', error: entry?.error_message || payload?.detail || 'Upload failed' }
      }))
      if (submittedCount && !failedCount) {
        onNotice?.(`${submittedCount} file${submittedCount === 1 ? '' : 's'} queued for OCR and classification.`)
      } else if (submittedCount && failedCount) {
        onNotice?.(`${submittedCount} queued, ${failedCount} rejected. Check failed items to retry.`)
      } else {
        onNotice?.(typeof payload?.detail === 'string' ? payload.detail : 'Upload rejected by server.')
      }
    } catch (error) {
      setStaged(current => current.map(x => batch.some(b => b.id === x.id) ? { ...x, stage: 'failed', error: String(error) } : x))
      onNotice?.('Unable to submit batch. Please check the connection and retry.')
    } finally { setBusy(false) }
  }

  return <>
    <div className="page-heading compact"><div><div className="eyebrow">DOCUMENT PROCESSING</div><h1>Upload lab</h1><p>Upload documents for OCR extraction, classification, and archive routing.</p></div><span className="surface-chip"><span className="chip-dot" /> {apiBase ? 'Service connected' : 'Intake ready'}</span></div>
    <div className="upload-layout">
      <section className="panel upload-left">
        <div className="section-title"><div><h2>New batch</h2><p>PDF, PNG, JPG, TIFF or WEBP · 25 MB each</p></div></div>
        <input ref={fileInput} className="visually-hidden" type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp" onChange={e => { if (e.target.files) addFiles(e.target.files); e.target.value = '' }} />
        <div className={`dropzone ${dragging ? 'dragging' : ''}`} onDragOver={e => { e.preventDefault(); setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={e => { e.preventDefault(); setDragging(false); if (e.dataTransfer.files) addFiles(e.dataTransfer.files) }}>
          <span className="dropzone-icon"><CloudUpload size={26} strokeWidth={1.7} /></span>
          <strong>Drop your files here</strong>
          <p>or choose documents from your device</p>
          <button className="secondary-button" onClick={() => fileInput.current?.click()}>Browse files</button>
        </div>
        <div className="manifest-head"><strong>Batch manifest</strong><span>{staged.length} files</span></div>
        <div className="manifest">{staged.length ? staged.map(item => <div className="manifest-item" key={item.id}><span className="file-icon">{/\.(png|jpe?g|webp|tiff?)$/i.test(item.file.name) ? <FileImage size={20} /> : <FileText size={20} />}</span><span className="manifest-name"><strong title={item.file.name}>{item.file.name}</strong><small>{formatBytes(item.file.size)} · {item.stage === 'awaiting' ? 'Queued for OCR' : item.stage === 'submitted' ? 'Submitted' : item.stage === 'uploading' ? 'Uploading' : item.stage === 'intake' ? 'Entering intake' : item.stage === 'failed' ? 'Failed — retry available' : 'Ready to submit'}</small></span>{item.stage === 'staged' || item.stage === 'awaiting' || item.stage === 'failed' ? <button className="small-icon" aria-label={`Remove ${item.file.name}`} onClick={() => setStaged(current => current.filter(x => x.id !== item.id))}><X size={17} /></button> : <span className={`status-dot ${item.stage}`} />}</div>) : <div className="empty-manifest">Selected files will appear here.</div>}</div>
        <button className="primary-button dump-button" disabled={!staged.some(x => x.stage === 'staged' || x.stage === 'failed' || x.stage === 'awaiting') || busy} onClick={() => void dumpDocuments()}><CloudUpload size={18} /> {busy ? 'Preparing batch…' : `Submit ${staged.filter(x => x.stage === 'staged' || x.stage === 'failed' || x.stage === 'awaiting').length} document${staged.filter(x => x.stage === 'staged' || x.stage === 'failed' || x.stage === 'awaiting').length === 1 ? '' : 's'}`}</button>
      </section>
      <section className="panel funnel-panel">
        <div className="funnel-head"><div><span className="eyebrow">INGESTION PIPELINE</span><h2>Processing flow</h2></div><span className="scene-mode">Intake view</span></div>
        <div className="flow-stage">
          <div className="flow-dots"><span /><span /><span /><span /><span /></div>
          {busy && staged.filter(x => x.stage === 'intake').slice(0, 3).map((item, index) => <span className="flying-document" style={{ animationDelay: `${index * 110}ms` }} key={item.id}><FileText size={16} /></span>)}
          <div className="flow-step step-staged"><span className="step-icon"><FileText size={20} /></span><span><strong>Staged documents</strong><small>{staged.filter(x => x.stage === 'staged').length} ready</small></span></div>
          <div className="flow-line" />
          <div className={`intake-vessel ${busy ? 'active' : ''}`}><div className="vessel-mouth" /><div className="vessel-body"><span className="vessel-ring ring-one" /><span className="vessel-ring ring-two" /><span className="vessel-core">{busy ? <span className="processing-pulse" /> : <CloudUpload size={28} strokeWidth={1.3} />}</span></div><div className="vessel-neck" /></div>
          <div className="flow-line short" />
          <div className="flow-step step-intake"><span className="step-icon"><Layers size={20} /></span><span><strong>Intake &amp; processing</strong><small>{staged.filter(x => ['intake', 'awaiting', 'uploading', 'submitted'].includes(x.stage)).length} files at intake</small></span></div>
          <div className="branch-lines"><span /><span /><span /></div>
          <div className="destination-grid"><div><span className="destination-symbol rose">F</span><strong>Faculty</strong><small>Indexed archive</small></div><div><span className="destination-symbol olive">D</span><strong>Department</strong><small>Indexed archive</small></div><div><span className="destination-symbol blue">S</span><strong>Students</strong><small>Indexed archive</small></div></div>
        </div>
        <div className="flow-foot"><LockKeyhole size={16} /><span>Documents are routed after OCR extraction and category verification.</span></div>
      </section>
      <section className="panel upload-right">
        <div className="section-title"><div><h2>Batch status</h2><p>Stage counts for the current batch.</p></div></div>
        <div className="batch-status-list"><StatusRow label="Ready to submit" count={staged.filter(x => x.stage === 'staged').length} tone="neutral" /><StatusRow label="At intake" count={staged.filter(x => ['intake', 'awaiting', 'uploading'].includes(x.stage)).length} tone="blue" /><StatusRow label="Submitted" count={staged.filter(x => x.stage === 'submitted').length} tone="green" /><StatusRow label="Action required" count={staged.filter(x => x.stage === 'failed').length} tone="amber" /></div>
        <div className="inspector-note"><span><ShieldCheck size={19} /></span><strong>Verification &amp; routing</strong><p>Uploaded documents undergo OCR extraction, metadata indexing, and role-based classification before entering the archive.</p></div>
        <button className="text-button inspector-link" onClick={onBrowseArchive}>Browse document archive <ChevronRight size={16} /></button>
      </section>
    </div>
  </>
}

function StatusRow({ label, count, tone }: { label: string; count: number; tone: string }) { return <div className="status-row"><span className={`status-indicator ${tone}`} /><span>{label}</span><strong>{count}</strong></div> }
