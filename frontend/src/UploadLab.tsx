import { useEffect, useRef, useState } from 'react'
import { ChevronRight, CloudUpload, FileImage, FileText, LockKeyhole, RotateCcw, ShieldCheck, Sparkles, X } from 'lucide-react'
import { ChevronRight, CloudUpload, FileImage, FileText, RotateCcw, Sparkles, X } from 'lucide-react'
import { api, ApiError } from './api'

type Stage = 'staged' | 'intake' | 'uploading' | 'processing' | 'completed' | 'failed'
type Staged = {
  id: string
  file: File
  stage: Stage
  documentId?: string
  jobId?: string
  jobStatus?: string
  documentStatus?: string
  progress?: number
  error?: string
}

const formatBytes = (bytes: number) => bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`

type UploadLabProps = {
  token: string
  onNotice?: (message: string) => void
  onBrowseArchive?: () => void
  onOpenDocument?: (docId: string) => void
  onJobCompleted?: () => void
}

export default function UploadLab({ token, onNotice, onBrowseArchive, onOpenDocument, onJobCompleted }: UploadLabProps) {
  const [staged, setStaged] = useState<Staged[]>([])
  const [dragging, setDragging] = useState(false)
  const [busy, setBusy] = useState(false)
  const [allowDuplicate, setAllowDuplicate] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)

  const activeJobs = staged.filter(item => item.stage === 'processing' && item.jobId)

  useEffect(() => {
    if (!token || !activeJobs.length) return
    let cancelled = false

    const poll = async () => {
      for (const item of activeJobs) {
        if (!item.jobId || cancelled) continue
        try {
          const job = await api.getJob(token, item.jobId)
          if (cancelled) return
          if (job.status === 'COMPLETED') {
            setStaged(curr => curr.map(x => x.id === item.id ? {
              ...x,
              stage: 'completed',
              jobStatus: job.status,
              documentStatus: job.document_status,
              progress: 100,
            } : x))
            onJobCompleted?.()
          } else if (job.status === 'FAILED') {
            setStaged(curr => curr.map(x => x.id === item.id ? {
              ...x,
              stage: 'failed',
              jobStatus: job.status,
              documentStatus: job.document_status,
              progress: job.progress,
              error: job.error_message || job.error_code || 'Processing failed',
            } : x))
          } else {
            setStaged(curr => curr.map(x => x.id === item.id ? {
              ...x,
              jobStatus: job.status,
              documentStatus: job.document_status,
              progress: job.progress,
            } : x))
          }
        } catch {
          // Keep polling on transient network errors
        }
      }
    }

    const timer = window.setInterval(() => { void poll() }, 1200)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [token, activeJobs.map(j => `${j.id}:${j.jobId}`).join(','), onJobCompleted])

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
    const batch = staged.filter(item => item.stage === 'staged' || item.stage === 'failed')
    if (!batch.length || busy) return
    setBusy(true)
    setStaged(current => current.map(item => batch.some(b => b.id === item.id) ? { ...item, stage: 'intake', error: undefined } : item))
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (!reduced) await new Promise(resolve => window.setTimeout(resolve, 650))

    try {
      setStaged(current => current.map(x => batch.some(b => b.id === x.id) ? { ...x, stage: 'uploading' } : x))
      const payload = await api.uploadDocuments(token, batch.map(b => b.file), allowDuplicate)
      let queuedCount = 0
      let failedCount = 0
      setStaged(current => current.map(item => {
        const batchIdx = batch.findIndex(b => b.id === item.id)
        if (batchIdx === -1) return item
        const entry = payload.items[batchIdx]
        if (entry?.status === 'QUEUED' && entry.job_id) {
          queuedCount++
          return {
            ...item,
            stage: 'processing',
            documentId: entry.document_id,
            jobId: entry.job_id,
            jobStatus: entry.status,
            progress: 5,
            error: entry.duplicate_warning ? 'Duplicate warning (accepted)' : undefined,
          }
        }
        failedCount++
        return {
          ...item,
          stage: 'failed',
          error: entry?.error_message || 'Upload rejected',
        }
      }))
      if (queuedCount && !failedCount) {
        onNotice?.(`${queuedCount} file${queuedCount === 1 ? '' : 's'} queued for OCR and classification.`)
      } else if (queuedCount && failedCount) {
        onNotice?.(`${queuedCount} queued, ${failedCount} rejected.`)
      } else {
        onNotice?.('Upload rejected by server.')
      }
    } catch (error) {
      const msg = error instanceof ApiError ? error.message : 'Could not upload the batch.'
      setStaged(current => current.map(x => batch.some(b => b.id === x.id) ? { ...x, stage: 'failed', error: msg } : x))
      onNotice?.(msg)
    } finally {
      setBusy(false)
    }
  }

  async function handleRetryJob(item: Staged) {
    if (!item.jobId) return
    try {
      const job = await api.retryJob(token, item.jobId)
      setStaged(curr => curr.map(x => x.id === item.id ? {
        ...x,
        stage: 'processing',
        jobStatus: job.status,
        progress: job.progress,
        error: undefined,
      } : x))
      onNotice?.(`Retrying ${item.file.name}...`)
    } catch (err) {
      onNotice?.(err instanceof ApiError ? err.message : 'Could not retry job.')
    }
  }

  const readyToSubmitCount = staged.filter(x => x.stage === 'staged' || (x.stage === 'failed' && !x.jobId)).length
  const processingCount = staged.filter(x => ['intake', 'uploading', 'processing'].includes(x.stage)).length
  const completedCount = staged.filter(x => x.stage === 'completed').length
  const failedCount = staged.filter(x => x.stage === 'failed').length

  function stageLabel(item: Staged) {
    if (item.stage === 'completed') return `${item.documentStatus === 'NEEDS_REVIEW' ? 'Needs review' : 'Ready'} · 100%`
    if (item.stage === 'processing') return `${item.jobStatus || 'QUEUED'} · ${item.progress ?? 0}%`
    if (item.stage === 'uploading') return 'Uploading'
    if (item.stage === 'intake') return 'Entering intake'
    if (item.stage === 'failed') return item.error || 'Failed — retry available'
    return 'Ready to submit'
  }

  return <>
    <div className="page-heading compact">
      <div><div className="eyebrow">DOCUMENT PROCESSING</div><h1>Upload lab</h1><p>Bring documents in. Follow each file from intake through scanning, categorization, and indexing.</p></div>
      <div><div className="eyebrow">DOCUMENT PROCESSING</div><h1>Upload lab</h1><p>Upload and track documents through automated extraction, categorization, and archive indexing.</p></div>
    </div>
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
        <label className="checkbox-inline" style={{ marginTop: 14 }}>
          <input type="checkbox" checked={allowDuplicate} onChange={e => setAllowDuplicate(e.target.checked)} />
          <span>Allow duplicate content uploads</span>
        </label>
        <div className="manifest-head"><strong>Batch manifest</strong><span>{staged.length} files</span></div>
        <div className="manifest">
          {staged.length ? staged.map(item => (
            <div className="manifest-item" key={item.id}>
              <span className="file-icon">{/\.(png|jpe?g|webp|tiff?)$/i.test(item.file.name) ? <FileImage size={20} /> : <FileText size={20} />}</span>
              <span className="manifest-name">
                <strong title={item.file.name}>{item.file.name}</strong>
                <small>{formatBytes(item.file.size)} · {stageLabel(item)}</small>
              </span>
              {item.stage === 'completed' && item.documentId && onOpenDocument && (
                <button className="text-button" onClick={() => onOpenDocument(item.documentId!)}>Open</button>
              )}
              {item.stage === 'failed' && item.jobId && (
                <button className="small-icon" aria-label={`Retry ${item.file.name}`} title="Retry processing job" onClick={() => void handleRetryJob(item)}><RotateCcw size={16} /></button>
              )}
              {(item.stage === 'staged' || item.stage === 'failed') ? (
                <button className="small-icon" aria-label={`Remove ${item.file.name}`} onClick={() => setStaged(current => current.filter(x => x.id !== item.id))}><X size={17} /></button>
              ) : (
                <span className={`status-dot ${item.stage === 'processing' ? 'uploading' : item.stage}`} />
              )}
            </div>
          )) : <div className="empty-manifest">Selected files will appear here.</div>}
        </div>
        <button className="primary-button dump-button" disabled={!staged.some(x => x.stage === 'staged' || (x.stage === 'failed' && !x.jobId)) || busy} onClick={() => void dumpDocuments()}>
          <CloudUpload size={18} /> {busy ? 'Uploading batch…' : `Upload ${readyToSubmitCount} document${readyToSubmitCount === 1 ? '' : 's'}`}
        </button>
      </section>
      <section className="panel funnel-panel">
        <div className="funnel-head"><div><span className="eyebrow">LIVE WORKSPACE</span><h2>Processing flow</h2></div><span className="scene-mode">{processingCount ? 'Processing' : 'Ready'}</span></div>
        <div className="flow-stage">
          <div className="flow-dots"><span /><span /><span /><span /><span /></div>
          {(busy || processingCount > 0) && staged.filter(x => x.stage === 'intake' || x.stage === 'processing').slice(0, 3).map((item, index) => <span className="flying-document" style={{ animationDelay: `${index * 110}ms` }} key={item.id}><FileText size={16} /></span>)}
          <div className="flow-step step-staged"><span className="step-icon"><FileText size={20} /></span><span><strong>Staged documents</strong><small>{readyToSubmitCount} ready</small></span></div>
          <div className="flow-line" />
          <div className={`intake-vessel ${busy || processingCount > 0 ? 'active' : ''}`}><div className="vessel-mouth" /><div className="vessel-body"><span className="vessel-ring ring-one" /><span className="vessel-ring ring-two" /><span className="vessel-core">{busy || processingCount > 0 ? <span className="processing-pulse" /> : <CloudUpload size={28} strokeWidth={1.3} />}</span></div><div className="vessel-neck" /></div>
          <div className="flow-line short" />
          <div className="flow-step step-intake"><span className="step-icon"><Sparkles size={20} /></span><span><strong>Intake & processing</strong><small>{processingCount} running · {completedCount} finished</small></span></div>
          <div className="branch-lines"><span /><span /><span /></div>
          <div className="destination-grid"><div><span className="destination-symbol rose">F</span><strong>Faculty</strong><small>Verified results</small></div><div><span className="destination-symbol olive">D</span><strong>Department</strong><small>Verified results</small></div><div><span className="destination-symbol blue">S</span><strong>Students</strong><small>Verified results</small></div></div>
        </div>
        <div className="flow-foot"><LockKeyhole size={16} /><span>Files are routed automatically once text extraction and categorization complete.</span></div>
      </section>
      <section className="panel upload-right">
        <div className="section-title"><div><h2>Batch status</h2><p>Current upload progress.</p></div></div>
        <div className="batch-status-list">
          <StatusRow label="Ready to upload" count={readyToSubmitCount} tone="neutral" />
          <StatusRow label="Processing" count={processingCount} tone="blue" />
          <StatusRow label="Completed" count={completedCount} tone="green" />
          <StatusRow label="Action required" count={failedCount} tone="amber" />
        </div>
        <div className="inspector-note"><span><ShieldCheck size={19} /></span><strong>Automatic processing</strong><p>Uploaded files are scanned, categorized, and queued for review if any details need verification.</p></div>
        <button className="text-button inspector-link" onClick={onBrowseArchive}>Browse archive <ChevronRight size={16} /></button>
      </section>
    </div>
  </>
}

function StatusRow({ label, count, tone }: { label: string; count: number; tone: string }) { return <div className="status-row"><span className={`status-indicator ${tone}`} /><span>{label}</span><strong>{count}</strong></div> }
