import { useRef, useState } from 'react'
import { ChevronRight, CloudUpload, FileImage, FileText, LockKeyhole, ShieldCheck, Sparkles, X } from 'lucide-react'

type Stage = 'staged' | 'intake' | 'awaiting' | 'uploading' | 'submitted' | 'failed'
type Staged = { id: string; file: File; stage: Stage; error?: string }

const formatBytes = (bytes: number) => bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`
const apiBase = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '')

type UploadLabProps = {
  onNotice?: (message: string) => void
  onBrowseArchive?: () => void
}

export default function UploadLab({ onNotice, onBrowseArchive }: UploadLabProps) {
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
    if (!apiBase) {
      setStaged(current => current.map(item => batch.some(b => b.id === item.id) ? { ...item, stage: 'awaiting' } : item))
      onNotice?.('Files are staged locally. Connect an API to submit them for OCR and classification.')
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
      onNotice?.('Files submitted. Classification results require the connected backend.')
    } catch (error) {
      setStaged(current => current.map(x => batch.some(b => b.id === x.id) ? { ...x, stage: 'failed', error: String(error) } : x))
      onNotice?.('Could not start the batch. Check the API connection and retry.')
    } finally { setBusy(false) }
  }

  return <>
    <div className="page-heading compact"><div><div className="eyebrow">DOCUMENT PROCESSING</div><h1>Upload lab</h1><p>Bring documents in. Follow each file from intake to its verified result.</p></div><span className="surface-chip"><span className="chip-dot"/> {apiBase ? 'API configured' : 'Local preview'}</span></div>
    <div className="upload-layout">
      <section className="panel upload-left">
        <div className="section-title"><div><h2>New batch</h2><p>PDF, PNG, JPG, TIFF or WEBP · 25 MB each</p></div></div>
        <input ref={fileInput} className="visually-hidden" type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp" onChange={e => { if (e.target.files) addFiles(e.target.files); e.target.value = '' }}/>
        <div className={`dropzone ${dragging ? 'dragging' : ''}`} onDragOver={e => { e.preventDefault(); setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={e => { e.preventDefault(); setDragging(false); if (e.dataTransfer.files) addFiles(e.dataTransfer.files) }}>
          <span className="dropzone-icon"><CloudUpload size={26} strokeWidth={1.7}/></span>
          <strong>Drop your files here</strong>
          <p>or choose documents from your device</p>
          <button className="secondary-button" onClick={() => fileInput.current?.click()}>Browse files</button>
        </div>
        <div className="manifest-head"><strong>Batch manifest</strong><span>{staged.length} files</span></div>
        <div className="manifest">{staged.length ? staged.map(item => <div className="manifest-item" key={item.id}><span className="file-icon">{/\.(png|jpe?g|webp|tiff?)$/i.test(item.file.name) ? <FileImage size={20}/> : <FileText size={20}/>}</span><span className="manifest-name"><strong title={item.file.name}>{item.file.name}</strong><small>{formatBytes(item.file.size)} · {item.stage === 'awaiting' ? 'Awaiting API' : item.stage === 'submitted' ? 'Submitted' : item.stage === 'uploading' ? 'Uploading' : item.stage === 'intake' ? 'Entering intake' : item.stage === 'failed' ? 'Failed — retry available' : 'Ready to submit'}</small></span>{item.stage === 'staged' || item.stage === 'awaiting' || item.stage === 'failed' ? <button className="small-icon" aria-label={`Remove ${item.file.name}`} onClick={() => setStaged(current => current.filter(x => x.id !== item.id))}><X size={17}/></button> : <span className={`status-dot ${item.stage}`}/>}</div>) : <div className="empty-manifest">Selected files will appear here.</div>}</div>
        <button className="primary-button dump-button" disabled={!staged.some(x => x.stage === 'staged' || x.stage === 'failed' || x.stage === 'awaiting') || busy} onClick={() => void dumpDocuments()}><CloudUpload size={18}/> {busy ? 'Preparing batch…' : `Dump ${staged.filter(x => x.stage === 'staged' || x.stage === 'failed' || x.stage === 'awaiting').length} document${staged.filter(x => x.stage === 'staged' || x.stage === 'failed' || x.stage === 'awaiting').length === 1 ? '' : 's'}`}</button>
      </section>
      <section className="panel funnel-panel">
        <div className="funnel-head"><div><span className="eyebrow">LIVE WORKSPACE</span><h2>Processing flow</h2></div><span className="scene-mode">2D overview</span></div>
        <div className="flow-stage">
          <div className="flow-dots"><span/><span/><span/><span/><span/></div>
          {busy && staged.filter(x => x.stage === 'intake').slice(0, 3).map((item, index) => <span className="flying-document" style={{ animationDelay: `${index * 110}ms` }} key={item.id}><FileText size={16}/></span>)}
          <div className="flow-step step-staged"><span className="step-icon"><FileText size={20}/></span><span><strong>Staged documents</strong><small>{staged.filter(x => x.stage === 'staged').length} ready</small></span></div>
          <div className="flow-line"/>
          <div className={`intake-vessel ${busy ? 'active' : ''}`}><div className="vessel-mouth"/><div className="vessel-body"><span className="vessel-ring ring-one"/><span className="vessel-ring ring-two"/><span className="vessel-core">{busy ? <span className="processing-pulse"/> : <CloudUpload size={28} strokeWidth={1.3}/>}</span></div><div className="vessel-neck"/></div>
          <div className="flow-line short"/>
          <div className="flow-step step-intake"><span className="step-icon"><Sparkles size={20}/></span><span><strong>Intake & processing</strong><small>{staged.filter(x => ['intake', 'awaiting', 'uploading', 'submitted'].includes(x.stage)).length} files at intake</small></span></div>
          <div className="branch-lines"><span/><span/><span/></div>
          <div className="destination-grid"><div><span className="destination-symbol rose">F</span><strong>Faculty</strong><small>Verified results</small></div><div><span className="destination-symbol olive">D</span><strong>Department</strong><small>Verified results</small></div><div><span className="destination-symbol blue">S</span><strong>Students</strong><small>Verified results</small></div></div>
        </div>
        <div className="flow-foot"><LockKeyhole size={16}/><span>Files are routed only after the backend confirms their category.</span></div>
      </section>
      <section className="panel upload-right">
        <div className="section-title"><div><h2>Batch status</h2><p>Every stage, clearly accounted for.</p></div></div>
        <div className="batch-status-list"><StatusRow label="Ready to submit" count={staged.filter(x => x.stage === 'staged').length} tone="neutral"/><StatusRow label="At intake" count={staged.filter(x => ['intake', 'awaiting', 'uploading'].includes(x.stage)).length} tone="blue"/><StatusRow label="Submitted" count={staged.filter(x => x.stage === 'submitted').length} tone="green"/><StatusRow label="Action required" count={staged.filter(x => x.stage === 'failed').length} tone="amber"/></div>
        <div className="inspector-note"><span><ShieldCheck size={19}/></span><strong>Honest processing status</strong><p>OCR, classification and extracted details appear only when your backend reports them. This preview does not invent results.</p></div>
        <button className="text-button inspector-link" onClick={onBrowseArchive}>Browse sample archive <ChevronRight size={16}/></button>
      </section>
    </div>
  </>
}

function StatusRow({ label, count, tone }: { label: string; count: number; tone: string }) { return <div className="status-row"><span className={`status-indicator ${tone}`}/><span>{label}</span><strong>{count}</strong></div> }
