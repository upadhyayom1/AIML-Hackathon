import { useEffect, useRef, useState } from 'react'
import {
  Activity,
  Archive,
  ArchiveRestore,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  Eye,
  FileText,
  History,
  Link2,
  LockKeyhole,
  PencilLine,
  RotateCcw,
  ShieldCheck,
  Trash2,
  Upload,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import {
  api,
  ApiError,
  triggerBlobDownload,
  type AuditLogOut,
  type AuthUser,
  type DocumentOut,
  type JobOut,
  type PageOut,
  type RelatedDocumentOut,
  type VersionOut,
} from './api'

const CATEGORIES = [
  'INTERNSHIP',
  'SCHOLARSHIP',
  'BT_PROJECT',
  'MBA_RECORD',
  'RESEARCH_PAPER',
  'PATENT',
  'GRANT_SANCTION',
  'PROJECT_PROPOSAL',
  'GRANT_UTILIZATION',
  'SUPERVISION_REGISTER',
  'PHD_PROGRESS',
  'OFFICIAL_NOTICE',
  'RECURRING_GRANT',
  'UFM',
  'UNKNOWN',
]

const SENSITIVITIES = ['PUBLIC', 'INTERNAL', 'RESTRICTED', 'CONFIDENTIAL', 'UNKNOWN']

type Tab = 'overview' | 'pages' | 'versions' | 'related' | 'audit' | 'manage'

type DocumentDrawerProps = {
  token: string
  user: AuthUser
  docId: string
  includeArchived?: boolean
  initialTab?: Tab
  initialPage?: number
  highlightExcerpt?: string
  onClose: () => void
  onSelectDocId: (docId: string) => void
  onChanged: () => void
  onDeleted?: (docId: string) => void
  onNotice: (message: string) => void
}

function renderHighlightedPageText(text: string, excerpt?: string) {
  if (!text) return '(No extracted text on this page)'
  const needle = (excerpt || '').trim().replace(/^\.{3}|\.{3}$/g, '').trim()
  if (!needle || needle.length < 4) return text
  const lowerText = text.toLowerCase()
  const lowerNeedle = needle.toLowerCase()
  let idx = lowerText.indexOf(lowerNeedle)
  let matchLen = needle.length
  if (idx < 0 && needle.length > 24) {
    const sub = needle.slice(0, 24)
    idx = lowerText.indexOf(sub.toLowerCase())
    matchLen = sub.length
  }
  if (idx < 0) return text
  return (
    <>
      {text.slice(0, idx)}
      <mark className="search-match">{text.slice(idx, idx + matchLen)}</mark>
      {text.slice(idx + matchLen)}
    </>
  )
}

function formatDiffVal(val: unknown): string {
  if (val === null || val === undefined || val === '') return '—'
  if (typeof val === 'boolean') return val ? 'true' : 'false'
  if (typeof val === 'object') return JSON.stringify(val)
  return String(val)
}

function formatLabel(value: string): string {
  return value.replace(/_/g, ' ').toLowerCase().replace(/\b\w/g, c => c.toUpperCase())
}

export default function DocumentDrawer({
  token,
  user,
  docId,
  includeArchived = false,
  initialTab = 'overview',
  initialPage = 1,
  highlightExcerpt,
  onClose,
  onSelectDocId,
  onChanged,
  onDeleted,
  onNotice,
}: DocumentDrawerProps) {
  const isAdmin = user.role === 'ADMIN'
  const canViewAudit = user.role === 'ADMIN' || user.role === 'STAFF'
  const canApproveStudent = user.role === 'ADMIN' || user.role === 'STAFF'
  const [tab, setTab] = useState<Tab>(initialTab === 'manage' ? 'overview' : initialTab)
  const [doc, setDoc] = useState<DocumentOut | null>(null)
  const canEdit = Boolean(
    doc && (
      user.role === 'ADMIN'
      || user.role === 'STAFF'
      || (user.role === 'FACULTY' && doc.owner_id === user.id && doc.group === 'FACULTY')
    ),
  )
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  // Page & scan viewer state
  const [pageNumber, setPageNumber] = useState(Math.max(1, initialPage))
  const [previewVersionId, setPreviewVersionId] = useState<string | undefined>(undefined)
  const [pageData, setPageData] = useState<PageOut | null>(null)
  const [pageError, setPageError] = useState('')
  const [pageLoading, setPageLoading] = useState(false)
  const [scanUrl, setScanUrl] = useState<string | null>(null)
  const [scanError, setScanError] = useState('')
  const [scanLoading, setScanLoading] = useState(false)
  const [scanZoomed, setScanZoomed] = useState(false)

  // Versions, related & audit
  const [versions, setVersions] = useState<VersionOut[]>([])
  const [related, setRelated] = useState<RelatedDocumentOut[]>([])
  const [docAudit, setDocAudit] = useState<AuditLogOut[]>([])
  const [pendingJob, setPendingJob] = useState<{ jobId: string; versionNumber: number; job: JobOut | null } | null>(null)
  const versionFileRef = useRef<HTMLInputElement>(null)

  // Metadata edit form
  const [metaTitle, setMetaTitle] = useState('')
  const [metaCategory, setMetaCategory] = useState('UNKNOWN')
  const [metaRoll, setMetaRoll] = useState('')
  const [metaDate, setMetaDate] = useState('')
  const [metaAmount, setMetaAmount] = useState('')
  const [metaRef, setMetaRef] = useState('')
  const [metaReason, setMetaReason] = useState('')

  // Review form
  const [revStatus, setRevStatus] = useState<'READY' | 'NEEDS_REVIEW'>('READY')
  const [revCategory, setRevCategory] = useState('UNKNOWN')
  const [revRoll, setRevRoll] = useState('')
  const [revSensitivity, setRevSensitivity] = useState('INTERNAL')
  const [revClearFlags, setRevClearFlags] = useState(false)
  const [revStudentVisible, setRevStudentVisible] = useState(false)
  const [revReason, setRevReason] = useState('')

  // Delete confirmation (Admin)
  const [deleteConfirm, setDeleteConfirm] = useState(false)
  const [deleteReason, setDeleteReason] = useState('')
  const dialogRef = useRef<HTMLDialogElement>(null)
  const pressedOutsideRef = useRef(false)

  useEffect(() => {
    const dialog = dialogRef.current
    if (dialog && !dialog.open) {
      dialog.showModal()
    }
  }, [])

  function syncForms(d: DocumentOut) {
    setMetaTitle(d.title)
    setMetaCategory(d.category)
    setMetaRoll(d.student_roll || '')
    setMetaDate(d.document_date || '')
    setMetaAmount(d.amount || '')
    setMetaRef(d.reference_number || '')
    setRevStatus(d.status === 'NEEDS_REVIEW' ? 'NEEDS_REVIEW' : 'READY')
    setRevCategory(d.category)
    setRevRoll(d.student_roll || '')
    setRevSensitivity(d.sensitivity)
    setRevStudentVisible(d.student_visible)
    setRevClearFlags(false)
  }

  async function refreshDocAudit(targetId: string) {
    if (!canViewAudit) return
    try {
      const res = await api.listAuditLogs(token, { document_id: targetId, limit: 50 })
      setDocAudit(res.items)
    } catch {
      setDocAudit([])
    }
  }

  async function loadAll(targetId: string, preserveTab = false) {
    setLoading(true)
    setError('')
    try {
      const [detail, vers, rels] = await Promise.all([
        api.getDocument(token, targetId, isAdmin || includeArchived),
        api.listVersions(token, targetId),
        api.getRelatedDocuments(token, targetId, 12).catch(() => []),
      ])
      setDoc(detail)
      syncForms(detail)
      setVersions(vers)
      setRelated(rels)
      setPreviewVersionId(undefined)
      if (!preserveTab) {
        setPageNumber(Math.max(1, initialPage))
        setTab(initialTab === 'manage' ? 'overview' : initialTab)
      }
      if (detail.pending_version_id) {
        const pendingVer = vers.find(v => v.id === detail.pending_version_id)
        if (pendingVer?.job_id && pendingVer.job_status !== 'COMPLETED' && pendingVer.job_status !== 'FAILED') {
          setPendingJob({ jobId: pendingVer.job_id, versionNumber: pendingVer.version_number, job: null })
        }
      } else {
        setPendingJob(null)
      }
      void refreshDocAudit(targetId)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to load document details.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    setTab(initialTab === 'manage' ? 'overview' : initialTab)
    setPageData(null)
    setPageError('')
    setPreviewVersionId(undefined)
    setDeleteConfirm(false)
    setDeleteReason('')
    void loadAll(docId)
  }, [docId, token])

  // Load OCR page text & scan image side-by-side whenever doc, pageNumber, or previewVersionId changes
  useEffect(() => {
    if (!doc) return
    const targetVerId = previewVersionId || doc.active_version_id || (isAdmin ? doc.pending_version_id : null)
    if (!targetVerId) {
      setPageData(null)
      setScanUrl(prev => {
        if (prev) URL.revokeObjectURL(prev)
        return null
      })
      return
    }

    let cancelled = false
    setPageLoading(true)
    setPageError('')
    api.getDocumentPage(token, doc.id, pageNumber, previewVersionId)
      .then(p => { if (!cancelled) setPageData(p) })
      .catch(err => {
        if (!cancelled) {
          setPageData(null)
          setPageError(err instanceof ApiError ? err.message : 'OCR text not available for this page.')
        }
      })
      .finally(() => { if (!cancelled) setPageLoading(false) })

    setScanLoading(true)
    setScanError('')
    let createdUrl: string | null = null
    api.fetchDocumentPageImage(token, doc.id, pageNumber, previewVersionId)
      .then(({ blob }) => {
        if (cancelled) return
        createdUrl = URL.createObjectURL(blob)
        setScanUrl(prev => {
          if (prev) URL.revokeObjectURL(prev)
          return createdUrl
        })
      })
      .catch(err => {
        if (!cancelled) {
          setScanUrl(prev => {
            if (prev) URL.revokeObjectURL(prev)
            return null
          })
          setScanError(err instanceof ApiError ? err.message : 'Scan preview unavailable.')
        }
      })
      .finally(() => { if (!cancelled) setScanLoading(false) })

    return () => {
      cancelled = true
      if (createdUrl) URL.revokeObjectURL(createdUrl)
    }
  }, [doc?.id, doc?.active_version_id, doc?.pending_version_id, pageNumber, previewVersionId, token])

  // Poll active v2 revision job until promoted or failed
  useEffect(() => {
    if (!pendingJob || !doc) return
    let cancelled = false

    const poll = async () => {
      try {
        const job = await api.getJob(token, pendingJob.jobId)
        if (cancelled) return
        if (job.status === 'COMPLETED') {
          setPendingJob(null)
          onNotice(`Revision v${pendingJob.versionNumber} processed and promoted to active.`)
          await loadAll(doc.id, true)
          onChanged()
        } else if (job.status === 'FAILED') {
          setPendingJob({ ...pendingJob, job })
          onNotice(`Revision v${pendingJob.versionNumber} failed (${job.error_message || job.error_code || 'error'}); previous version remains active.`)
          await loadAll(doc.id, true)
          onChanged()
        } else {
          setPendingJob(curr => (curr && curr.jobId === pendingJob.jobId ? { ...curr, job } : curr))
        }
      } catch {
        // Keep polling on transient errors
      }
    }

    void poll()
    const timer = window.setInterval(() => { void poll() }, 1000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [pendingJob?.jobId, doc?.id, token])

  async function openOrDownloadFile(download: boolean, versionId?: string) {
    if (!doc) return
    try {
      const { blob, filename } = await api.fetchDocumentFile(token, doc.id, { version_id: versionId, download })
      if (download) {
        triggerBlobDownload(blob, filename || doc.active_version?.original_filename || `${doc.title}.pdf`)
      } else {
        const url = URL.createObjectURL(blob)
        window.open(url, '_blank', 'noopener,noreferrer')
        window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
      }
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Could not fetch document file.')
    }
  }

  async function handleSaveMetadata() {
    if (!doc || busy) return
    if (!metaReason.trim()) {
      onNotice('Please enter a reason for the metadata update.')
      return
    }
    setBusy(true)
    try {
      const updated = await api.updateMetadata(token, doc.id, {
        expected_updated_at: doc.updated_at,
        reason: metaReason.trim(),
        title: metaTitle.trim() || undefined,
        category: metaCategory,
        student_roll: metaRoll.trim() || null,
        document_date: metaDate || null,
        amount: metaAmount.trim() || null,
        reference_number: metaRef.trim() || null,
      })
      setDoc(updated)
      syncForms(updated)
      setMetaReason('')
      void refreshDocAudit(doc.id)
      onChanged()
      onNotice('Metadata updated and recorded in audit log.')
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Metadata update failed.')
    } finally {
      setBusy(false)
    }
  }

  async function handleReview() {
    if (!doc || busy) return
    if (!revReason.trim()) {
      onNotice('Please enter a review reason.')
      return
    }
    setBusy(true)
    try {
      const updated = await api.reviewDocument(token, doc.id, {
        expected_updated_at: doc.updated_at,
        reason: revReason.trim(),
        status: revStatus,
        category: revCategory,
        student_roll: revRoll.trim() || null,
        sensitivity: revSensitivity,
        clear_sensitivity_flags: revClearFlags,
        student_visible: revStudentVisible,
      })
      setDoc(updated)
      syncForms(updated)
      setRevReason('')
      void refreshDocAudit(doc.id)
      onChanged()
      onNotice('Document review saved.')
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Review failed.')
    } finally {
      setBusy(false)
    }
  }

  async function handleUploadRevision(file: File) {
    if (!doc || busy) return
    setBusy(true)
    try {
      const res = await api.uploadVersion(token, doc.id, file)
      onNotice(`Revision v${res.version_number} queued for OCR & promotion.`)
      setPendingJob({ jobId: res.job_id, versionNumber: res.version_number, job: null })
      await loadAll(doc.id, true)
      onChanged()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Revision upload failed.')
    } finally {
      setBusy(false)
    }
  }

  async function handleRetryVersionJob(jobId: string, versionNumber: number) {
    if (!doc || busy) return
    setBusy(true)
    try {
      const job = await api.retryJob(token, jobId)
      setPendingJob({ jobId: job.id, versionNumber, job })
      onNotice(`Retrying v${versionNumber}...`)
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Retry failed.')
    } finally {
      setBusy(false)
    }
  }

  async function handleDeleteVersion(versionId: string) {
    if (!doc || busy) return
    setBusy(true)
    try {
      await api.deleteVersion(token, doc.id, versionId)
      if (previewVersionId === versionId) setPreviewVersionId(undefined)
      onNotice('Historical revision deleted.')
      await loadAll(doc.id, true)
      onChanged()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Could not delete revision.')
    } finally {
      setBusy(false)
    }
  }

  async function handleArchiveToggle() {
    if (!doc || busy) return
    setBusy(true)
    try {
      const updated = doc.archived_at
        ? await api.restoreDocument(token, doc.id)
        : await api.archiveDocument(token, doc.id)
      setDoc(updated)
      void refreshDocAudit(doc.id)
      onChanged()
      onNotice(updated.archived_at ? 'Document archived.' : 'Document restored.')
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Action failed.')
    } finally {
      setBusy(false)
    }
  }

  async function handlePermanentDelete() {
    if (!doc || busy) return
    if (!deleteConfirm) {
      onNotice('Check the permanent deletion confirmation box first.')
      return
    }
    if (!deleteReason.trim()) {
      onNotice('Please provide a deletion reason.')
      return
    }
    setBusy(true)
    try {
      await api.deleteDocument(token, doc.id, deleteReason.trim())
      onNotice('Document permanently deleted from database and storage; audit record preserved.')
      setDeleteConfirm(false)
      setDeleteReason('')
      if (onDeleted) {
        onDeleted(doc.id)
      } else {
        onChanged()
      }
      onClose()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Deletion failed.')
    } finally {
      setBusy(false)
    }
  }

  const activePreviewVer = versions.find(v => v.id === (previewVersionId || doc?.active_version_id))
  const isWorkspaceTab = tab === 'overview' || tab === 'pages' || tab === 'manage'

  const metaObj = (doc?.metadata || {}) as Record<string, unknown>
  const extractedPairs: [string, string][] = [
    ['Student name', typeof metaObj.student_name === 'string' ? metaObj.student_name : '—'],
    ['Student roll', doc?.student_roll || '—'],
    ['Faculty / PI', typeof metaObj.faculty_name === 'string' ? metaObj.faculty_name : '—'],
    ['Document date', doc?.document_date || (typeof metaObj.document_date_partial === 'string' ? `${metaObj.document_date_partial} (month)` : '—')],
    ['Reference #', doc?.reference_number || '—'],
    ['Amount', doc?.amount ? `${typeof metaObj.currency === 'string' ? `${metaObj.currency} ` : ''}${doc.amount}` : '—'],
    ['Organization', typeof metaObj.organization === 'string' ? metaObj.organization : '—'],
    ['Doc / Project ref', [metaObj.document_reference, metaObj.project_reference].filter(x => typeof x === 'string').join(' · ') || '—'],
  ]

  const visibleExtractedPairs = extractedPairs.filter(([, value]) => value !== '—')

  function isOutsideDialog(e: React.PointerEvent<HTMLDialogElement>) {
    const dialog = dialogRef.current
    if (!dialog) return false
    const r = dialog.getBoundingClientRect()
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom
  }

  return (
    <dialog
      ref={dialogRef}
      className="detail-drawer inspector-wide inspector-dialog"
      aria-label={doc ? doc.title : 'Document details'}
      {...({ closedby: 'any' } as Record<string, string>)}
      onClose={onClose}
      onPointerDown={e => { pressedOutsideRef.current = isOutsideDialog(e) }}
      onPointerUp={e => {
        if (pressedOutsideRef.current && isOutsideDialog(e)) {
          pressedOutsideRef.current = false
          dialogRef.current?.close()
        } else {
          pressedOutsideRef.current = false
        }
      }}
    >
      {loading ? (
        <>
          <div className="inspector-header minimal">
            <span className="muted-copy">Loading document…</span>
            <button type="button" className="icon-button" aria-label="Close details" onClick={onClose}><X size={19}/></button>
          </div>
          <div className="drawer-empty">Loading document details…</div>
        </>
      ) : error || !doc ? (
        <>
          <div className="inspector-header minimal">
            <span className="muted-copy">Document unavailable</span>
            <button type="button" className="icon-button" aria-label="Close details" onClick={onClose}><X size={19}/></button>
          </div>
          <div className="drawer-empty">{error || 'Document not found.'}</div>
        </>
      ) : (
        <>
          <div className="inspector-header">
            <div className="inspector-title-wrap">
              <span className="file-icon inspector-icon"><FileText size={20}/></span>
              <div style={{ minWidth: 0 }}>
                <h2>{doc.title}</h2>
                <p>
                  {doc.active_version?.original_filename || 'Pending processing'}
                  {doc.active_version ? ` · v${doc.active_version.version_number}` : ''}
                  {' · '}{formatLabel(doc.category)}
                  {' · '}{doc.status === 'READY' ? 'Classified' : formatLabel(doc.status)}
                  {doc.archived_at ? ' · Archived' : ''}
                </p>
              </div>
            </div>
            <div className="inspector-header-actions">
              {doc.active_version_id && (
                <>
                  <button type="button" className="secondary-button compact-btn" onClick={() => void openOrDownloadFile(false, previewVersionId)}>
                    <ExternalLink size={14}/> Open
                  </button>
                  <button type="button" className="secondary-button compact-btn" onClick={() => void openOrDownloadFile(true, previewVersionId)}>
                    <Download size={14}/> Download
                  </button>
                </>
              )}
              <button type="button" className="icon-button" aria-label="Close details" onClick={onClose}><X size={19}/></button>
            </div>
          </div>

          {pendingJob && (
            <div className="revision-progress-banner" role="status">
              <span>
                Revision v{pendingJob.versionNumber}: {pendingJob.job ? `${pendingJob.job.status} (${pendingJob.job.progress}%)` : 'QUEUED'}
              </span>
              {pendingJob.job?.status === 'FAILED' && (
                <button type="button" className="secondary-button compact-btn" onClick={() => void handleRetryVersionJob(pendingJob.jobId, pendingJob.versionNumber)}>
                  <RotateCcw size={13}/> Retry v{pendingJob.versionNumber}
                </button>
              )}
            </div>
          )}

          <div className="drawer-tabs" role="tablist">
            <button type="button" className={isWorkspaceTab ? 'active' : ''} onClick={() => setTab('overview')}>
              Overview
            </button>
            <button type="button" className={tab === 'versions' ? 'active' : ''} onClick={() => setTab('versions')}>
              Versions ({versions.length})
            </button>
            <button type="button" className={tab === 'related' ? 'active' : ''} onClick={() => setTab('related')}>
              Related ({related.length})
            </button>
            {canViewAudit && (
              <button type="button" className={tab === 'audit' ? 'active' : ''} onClick={() => setTab('audit')}>
                Audit ({docAudit.length})
              </button>
            )}
          </div>

          <div className="drawer-body">
            {isWorkspaceTab && (
              <div className="inspector-grid">
                {/* Column 1: Scan Preview */}
                <section className="inspector-pane" aria-label="Scan preview">
                  <div className="inspector-pane-head">
                    <h3>Scan{activePreviewVer ? ` · v${activePreviewVer.version_number}` : ''}</h3>
                    <div className="inspector-pane-controls">
                      {versions.length > 1 && (
                        <select
                          aria-label="Preview version"
                          value={previewVersionId || doc.active_version_id || ''}
                          onChange={e => {
                            const val = e.target.value
                            setPreviewVersionId(val && val !== doc.active_version_id ? val : undefined)
                            setPageNumber(1)
                          }}
                          className="inspector-mini-select"
                        >
                          {versions.map(v => (
                            <option key={v.id} value={v.id}>
                              v{v.version_number}{v.id === doc.active_version_id ? ' (active)' : v.id === doc.pending_version_id ? ' (pending)' : ''}
                            </option>
                          ))}
                        </select>
                      )}
                      <div className="page-nav-inline">
                        <button type="button" className="icon-button compact-icon-btn" aria-label="Previous page" disabled={pageNumber <= 1 || scanLoading} onClick={() => setPageNumber(p => Math.max(1, p - 1))}>
                          <ChevronLeft size={14}/>
                        </button>
                        <span>p.{pageNumber}</span>
                        <button type="button" className="icon-button compact-icon-btn" aria-label="Next page" disabled={scanLoading} onClick={() => setPageNumber(p => p + 1)}>
                          <ChevronRight size={14}/>
                        </button>
                      </div>
                      <button
                        type="button"
                        className="icon-button compact-icon-btn"
                        aria-label={scanZoomed ? 'Fit to width' : 'Zoom in'}
                        title={scanZoomed ? 'Fit to width' : 'Zoom in'}
                        onClick={() => setScanZoomed(z => !z)}
                      >
                        {scanZoomed ? <ZoomOut size={14}/> : <ZoomIn size={14}/>}
                      </button>
                    </div>
                  </div>

                  <div className="scan-frame">
                    {scanLoading ? (
                      <p className="muted-copy" style={{ margin: 'auto' }}>Rendering scan…</p>
                    ) : scanError ? (
                      <p className="muted-copy" style={{ margin: 'auto' }}>{scanError}</p>
                    ) : scanUrl ? (
                      <img
                        src={scanUrl}
                        alt={`Document page ${pageNumber} scan`}
                        className={`scan-image ${scanZoomed ? 'zoomed' : ''}`}
                      />
                    ) : (
                      <p className="muted-copy" style={{ margin: 'auto' }}>No rendered scan available yet.</p>
                    )}
                  </div>
                </section>

                {/* Column 2: OCR Text & Extracted Fields */}
                <section className="inspector-pane" aria-label="OCR text and extracted fields">
                  <div className="inspector-pane-head">
                    <h3>OCR &amp; Extracted Data</h3>
                    <span className="table-category" style={{ fontSize: 11 }}>
                      {pageData ? `${pageData.method}${pageData.ocr_confidence !== null ? ` · ${Math.round(pageData.ocr_confidence * 100)}%` : ''}` : 'Pending'}
                    </span>
                  </div>

                  {visibleExtractedPairs.length > 0 && (
                    <div className="extracted-kv-grid">
                      {visibleExtractedPairs.map(([label, value]) => (
                        <div className="extracted-kv-item" key={label}>
                          <span>{label}</span>
                          <strong>{value}</strong>
                        </div>
                      ))}
                    </div>
                  )}

                  {doc.review_reasons.length > 0 && (
                    <div className="detail-box" style={{ marginTop: 0 }}>
                      <strong>Review flags ({doc.review_reasons.length})</strong>
                      <ul>{doc.review_reasons.map((r, i) => <li key={i}>{String(r)}</li>)}</ul>
                    </div>
                  )}

                  {pageLoading ? (
                    <p className="muted-copy">Loading OCR text…</p>
                  ) : pageError ? (
                    <p className="muted-copy">{pageError}</p>
                  ) : pageData ? (
                    <>
                      <pre className="page-text-box tall">{renderHighlightedPageText(pageData.text, highlightExcerpt)}</pre>
                      {pageData.entities.length > 0 && (
                        <div className="entity-chip-section">
                          <span className="entity-chip-heading">Entities ({pageData.entities.length})</span>
                          <div className="entity-chip-list">
                            {pageData.entities.map(ent => (
                              <span className="entity-chip" key={`${ent.entity_id}-${ent.label}`}>
                                <small>{ent.type}</small> {ent.label}
                              </span>
                            ))}
                          </div>
                        </div>
                      )}
                    </>
                  ) : null}
                </section>

                {/* Column 3: Editable Fields & Review (or Read-only Summary) */}
                <section className="inspector-pane" aria-label="Editable fields and review">
                  {canEdit ? (
                    <div className="drawer-forms">
                      <div className="drawer-form-section">
                        <h4><PencilLine size={14}/> Metadata</h4>
                        <label>Title
                          <input value={metaTitle} onChange={e => setMetaTitle(e.target.value)}/>
                        </label>
                        <div className="drawer-form-row">
                          <label>Category
                            <select value={metaCategory} onChange={e => setMetaCategory(e.target.value)}>
                              {CATEGORIES.map(c => <option key={c} value={c}>{formatLabel(c)}</option>)}
                            </select>
                          </label>
                          <label>Student roll
                            <input value={metaRoll} onChange={e => setMetaRoll(e.target.value)} placeholder="e.g. 22BTCS088"/>
                          </label>
                        </div>
                        <div className="drawer-form-row">
                          <label>Date
                            <input type="date" value={metaDate} onChange={e => setMetaDate(e.target.value)} />
                          </label>
                          <label>Amount
                            <input value={metaAmount} onChange={e => setMetaAmount(e.target.value)} placeholder="e.g. 175000.00" />
                          </label>
                        </div>
                        <label>Reference #
                          <input value={metaRef} onChange={e => setMetaRef(e.target.value)} placeholder="e.g. GRT-001"/>
                        </label>
                        <div className="drawer-action-row">
                          <input value={metaReason} onChange={e => setMetaReason(e.target.value)} placeholder="Reason for change" aria-label="Change reason"/>
                          <button type="button" className="secondary-button compact-btn" disabled={busy} onClick={() => void handleSaveMetadata()}>Save</button>
                        </div>
                      </div>

                      <div className="drawer-form-section">
                        <h4><ShieldCheck size={14}/> Review &amp; Approval</h4>
                        <div className="drawer-form-row">
                          <label>Status
                            <select value={revStatus} onChange={e => setRevStatus(e.target.value as 'READY' | 'NEEDS_REVIEW')}>
                              <option value="READY">Classified</option>
                              <option value="NEEDS_REVIEW">Needs review</option>
                            </select>
                          </label>
                          <label>Sensitivity
                            <select value={revSensitivity} onChange={e => setRevSensitivity(e.target.value)}>
                              {SENSITIVITIES.map(s => <option key={s} value={s}>{formatLabel(s)}</option>)}
                            </select>
                          </label>
                        </div>
                        <div className="drawer-form-row">
                          <label>Category
                            <select value={revCategory} onChange={e => setRevCategory(e.target.value)}>
                              {CATEGORIES.map(c => <option key={c} value={c}>{formatLabel(c)}</option>)}
                            </select>
                          </label>
                          <label>Student roll
                            <input value={revRoll} onChange={e => setRevRoll(e.target.value)} placeholder="e.g. 22BTCS088"/>
                          </label>
                        </div>
                        {(isAdmin || canApproveStudent) && (
                          <div className="drawer-checkbox-row">
                            {isAdmin && (
                              <label className="checkbox-inline">
                                <input type="checkbox" checked={revClearFlags} onChange={e => setRevClearFlags(e.target.checked)}/>
                                <span>Clear flags</span>
                              </label>
                            )}
                            {canApproveStudent && (
                              <label className="checkbox-inline">
                                <input type="checkbox" checked={revStudentVisible} onChange={e => setRevStudentVisible(e.target.checked)}/>
                                <span>Student visible</span>
                              </label>
                            )}
                          </div>
                        )}
                        <div className="drawer-action-row">
                          <input value={revReason} onChange={e => setRevReason(e.target.value)} placeholder="Review reason" aria-label="Review reason"/>
                          <button type="button" className="primary-button compact-btn" disabled={busy} onClick={() => void handleReview()}>Submit</button>
                        </div>
                      </div>

                      <div className="drawer-form-section danger-zone">
                        <div className="drawer-lifecycle-head">
                          <h4>Lifecycle</h4>
                          <button type="button" className="secondary-button compact-btn" disabled={busy} onClick={() => void handleArchiveToggle()}>
                            {doc.archived_at ? <><ArchiveRestore size={14}/> Restore</> : <><Archive size={14}/> Archive</>}
                          </button>
                        </div>
                        {isAdmin && (
                          <>
                            <label className="checkbox-inline">
                              <input type="checkbox" checked={deleteConfirm} onChange={e => setDeleteConfirm(e.target.checked)}/>
                              <span>Confirm permanent deletion (audit kept)</span>
                            </label>
                            <div className="drawer-action-row">
                              <input value={deleteReason} onChange={e => setDeleteReason(e.target.value)} placeholder="Deletion reason" aria-label="Permanent deletion reason"/>
                              <button type="button" className="danger-button compact-btn" disabled={busy} onClick={() => void handlePermanentDelete()}>
                                <Trash2 size={14}/> Delete
                              </button>
                            </div>
                          </>
                        )}
                      </div>
                    </div>
                  ) : (
                    <div className="detail-section" style={{ paddingTop: 0 }}>
                      <h3>Details</h3>
                      {[
                        ['Category', formatLabel(doc.category)],
                        ['Group', formatLabel(doc.group)],
                        ['Sensitivity', formatLabel(doc.sensitivity)],
                        ['Status', doc.status === 'READY' ? 'Classified' : formatLabel(doc.status)],
                        ['Document date', doc.document_date || '—'],
                        ['Student roll', doc.student_roll || '—'],
                        ['Reference #', doc.reference_number || '—'],
                        ['Amount', doc.amount || '—'],
                        ['Student visible', doc.student_visible ? 'Approved' : 'Hidden'],
                        ['Confidence', doc.classification_score !== null ? `${Math.round(doc.classification_score * 100)}%` : '—'],
                      ].map(([label, value]) => (
                        <div className="detail-row" key={label}><span>{label}</span><strong>{value}</strong></div>
                      ))}
                      <div className="detail-message">
                        <LockKeyhole size={18}/>
                        <span>Access is restricted based on your account permissions.</span>
                      </div>
                    </div>
                  )}
                </section>
              </div>
            )}

            {tab === 'versions' && (
              <div className="detail-section">
                {canEdit && (
                  <div className="revision-upload-bar">
                    <input
                      ref={versionFileRef}
                      type="file"
                      className="visually-hidden"
                      accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp"
                      onChange={e => { const f = e.target.files?.[0]; if (f) void handleUploadRevision(f); e.target.value = '' }}
                    />
                    <button type="button" className="primary-button compact-btn" disabled={busy || Boolean(pendingJob)} onClick={() => versionFileRef.current?.click()}>
                      <Upload size={14}/> Upload new revision (v{versions.length + 1})
                    </button>
                  </div>
                )}
                {versions.length ? versions.map(v => {
                  const isActive = v.id === doc.active_version_id
                  const isPending = v.id === doc.pending_version_id
                  const isPreviewing = (previewVersionId || doc.active_version_id) === v.id
                  return (
                    <div className="version-card" key={v.id}>
                      <div>
                        <strong>v{v.version_number} · {v.original_filename}</strong>
                        <small>
                          {Math.max(1, Math.round(v.size_bytes / 1024))} KB · {v.job_status || 'READY'}
                          {isActive ? ' · ACTIVE' : isPending ? ' · PENDING' : ' · HISTORICAL'}
                          {isPreviewing ? ' · VIEWING' : ''}
                        </small>
                      </div>
                      <div className="version-actions">
                        <button
                          type="button"
                          className="secondary-button compact-btn"
                          title="Inspect this revision side-by-side"
                          onClick={() => {
                            setPreviewVersionId(v.id === doc.active_version_id ? undefined : v.id)
                            setPageNumber(1)
                            setTab('overview')
                          }}
                        >
                          <Eye size={13}/> Inspect
                        </button>
                        {v.job_id && v.job_status === 'FAILED' && canEdit && (
                          <button
                            type="button"
                            className="secondary-button compact-btn"
                            disabled={busy}
                            onClick={() => void handleRetryVersionJob(v.job_id!, v.version_number)}
                          >
                            <RotateCcw size={13}/> Retry
                          </button>
                        )}
                        <button type="button" className="icon-button" title="Download revision" onClick={() => void openOrDownloadFile(true, v.id)}><Download size={15}/></button>
                        {isAdmin && !isActive && !isPending && (
                          <button type="button" className="icon-button" title="Delete historical revision" disabled={busy} onClick={() => void handleDeleteVersion(v.id)}><Trash2 size={15}/></button>
                        )}
                      </div>
                    </div>
                  )
                }) : <p className="muted-copy"><History size={15}/> No revisions found.</p>}
              </div>
            )}

            {tab === 'related' && (
              <div className="detail-section">
                {related.length ? related.map(rel => (
                  <button type="button" key={rel.document_id} className="related-doc-card" onClick={() => onSelectDocId(rel.document_id)}>
                    <Link2 size={16}/>
                    <span>
                      <strong>{rel.title}</strong>
                      <small>{formatLabel(rel.category)} · {rel.shared_entities.map(e => e.label).slice(0, 3).join(', ')}</small>
                    </span>
                    <ChevronRight size={15}/>
                  </button>
                )) : <p className="muted-copy">No related documents sharing entities yet.</p>}
              </div>
            )}

            {tab === 'audit' && canViewAudit && (
              <div className="detail-section">
                {docAudit.length ? docAudit.map(entry => {
                  const details = entry.details || {}
                  const changes = (details.changes && typeof details.changes === 'object' && !Array.isArray(details.changes))
                    ? Object.entries(details.changes as Record<string, { old?: unknown; new?: unknown }>)
                    : []
                  return (
                    <div className="version-card" key={entry.id} style={{ alignItems: 'flex-start' }}>
                      <div style={{ flex: 1 }}>
                        <strong>{entry.action} · {entry.actor_label}</strong>
                        <small>
                          {new Date(entry.created_at).toLocaleString()}
                          {typeof details.reason === 'string' ? ` · reason: ${details.reason}` : ''}
                          {details.version_number !== undefined ? ` · v${String(details.version_number)}` : ''}
                          {typeof details.category === 'string' ? ` · ${details.category}` : ''}
                        </small>
                        {changes.length > 0 && (
                          <div className="audit-diff-list">
                            {changes.map(([field, diff]) => (
                              <span className="audit-diff-chip" key={field}>
                                <span>{field}:</span>
                                <em>{formatDiffVal(diff?.old)}</em>
                                <span>→</span>
                                <strong>{formatDiffVal(diff?.new)}</strong>
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>
                  )
                }) : <p className="muted-copy"><Activity size={15}/> No audit events recorded yet.</p>}
              </div>
            )}
          </div>
        </>
      )}
    </dialog>
  )
}
