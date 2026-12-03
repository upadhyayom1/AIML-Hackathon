import { useEffect, useRef, useState } from 'react'
import {
  Archive,
  ArchiveRestore,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  FileText,
  History,
  Link2,
  LockKeyhole,
  PencilLine,
  ShieldCheck,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import {
  api,
  ApiError,
  triggerBlobDownload,
  type AuthUser,
  type DocumentOut,
  type PageOut,
  type RelatedDocumentOut,
  type VersionOut,
} from './api'

const CATEGORIES = [
  'INTERNSHIP',
  'SCHOLARSHIP',
  'BT_PROJECT',
  'RESEARCH_PAPER',
  'PATENT',
  'GRANT_SANCTION',
  'OFFICIAL_NOTICE',
  'UFM',
  'UNKNOWN',
]

const SENSITIVITIES = ['PUBLIC', 'INTERNAL', 'RESTRICTED', 'CONFIDENTIAL', 'UNKNOWN']

type Tab = 'overview' | 'pages' | 'versions' | 'related' | 'manage'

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
  const canApproveStudent = user.role === 'ADMIN' || user.role === 'STAFF'
  const [tab, setTab] = useState<Tab>(initialTab)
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

  // Page viewer state
  const [pageNumber, setPageNumber] = useState(Math.max(1, initialPage))
  const [pageData, setPageData] = useState<PageOut | null>(null)
  const [pageError, setPageError] = useState('')
  const [pageLoading, setPageLoading] = useState(false)

  // Versions & related
  const [versions, setVersions] = useState<VersionOut[]>([])
  const [related, setRelated] = useState<RelatedDocumentOut[]>([])
  const versionFileRef = useRef<HTMLInputElement>(null)

  // Metadata edit form (Admin)
  const [metaTitle, setMetaTitle] = useState('')
  const [metaCategory, setMetaCategory] = useState('UNKNOWN')
  const [metaRoll, setMetaRoll] = useState('')
  const [metaDate, setMetaDate] = useState('')
  const [metaAmount, setMetaAmount] = useState('')
  const [metaRef, setMetaRef] = useState('')
  const [metaReason, setMetaReason] = useState('')

  // Review form (Admin)
  const [revStatus, setRevStatus] = useState<'READY' | 'NEEDS_REVIEW'>('READY')
  const [revCategory, setRevCategory] = useState('UNKNOWN')
  const [revRoll, setRevRoll] = useState('')
  const [revSensitivity, setRevSensitivity] = useState('INTERNAL')
  const [revClearFlags, setRevClearFlags] = useState(false)
  const [revStudentVisible, setRevStudentVisible] = useState(false)
  const [revReason, setRevReason] = useState('')

  // Delete confirmation (Admin)
  const [deleteReason, setDeleteReason] = useState('')
  const [confirmDeleteDoc, setConfirmDeleteDoc] = useState(false)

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

  async function loadAll(targetId: string) {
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
      setPageNumber(Math.max(1, initialPage))
      setTab(initialTab)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to load document details.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    setTab('overview')
    setPageData(null)
    setPageError('')
    void loadAll(docId)
  }, [docId, token])

  useEffect(() => {
    if (tab !== 'pages' || !doc) return
    let cancelled = false
    setPageLoading(true)
    setPageError('')
    api.getDocumentPage(token, doc.id, pageNumber)
      .then(p => { if (!cancelled) setPageData(p) })
      .catch(err => {
        if (!cancelled) {
          setPageData(null)
          setPageError(err instanceof ApiError ? err.message : 'Page not available.')
        }
      })
      .finally(() => { if (!cancelled) setPageLoading(false) })
    return () => { cancelled = true }
  }, [tab, doc?.id, pageNumber, token])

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
      onChanged()
      onNotice('Metadata updated.')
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
      onNotice(`Revision v${res.version_number} uploaded for processing.`)
      await loadAll(doc.id)
      onChanged()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Revision upload failed.')
    } finally {
      setBusy(false)
    }
  }

  async function handleDeleteVersion(versionId: string) {
    if (!doc || busy) return
    setBusy(true)
    try {
      await api.deleteVersion(token, doc.id, versionId)
      onNotice('Historical revision deleted.')
      await loadAll(doc.id)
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
    if (!deleteReason.trim()) {
      onNotice('Please provide a deletion reason.')
      return
    }
    setBusy(true)
    try {
      await api.deleteDocument(token, doc.id, deleteReason.trim())
      onNotice('Document permanently deleted from database and storage.')
      setConfirmDeleteDoc(false)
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

  return (
    <div className="drawer-backdrop" onMouseDown={onClose}>
      <aside className="detail-drawer wide" onMouseDown={e => e.stopPropagation()} aria-label="Document details">
        <div className="drawer-top">
          <span>DOCUMENT INSPECTOR</span>
          <button className="icon-button" aria-label="Close details" onClick={onClose}><X size={20}/></button>
        </div>

        {loading ? (
          <div className="drawer-empty">Loading document details…</div>
        ) : error || !doc ? (
          <div className="drawer-empty">{error || 'Document not found.'}</div>
        ) : (
          <>
            <div className="detail-file">
              <span className="file-icon large"><FileText size={27}/></span>
              <h2>{doc.title}</h2>
              <p>
                {doc.active_version?.original_filename || 'Pending processing'} · {doc.status}
                {doc.archived_at ? ' · ARCHIVED' : ''}
              </p>
              <div className="drawer-actions">
                {doc.active_version_id && (
                  <>
                    <button className="secondary-button compact-btn" onClick={() => void openOrDownloadFile(false)}>
                      <ExternalLink size={14}/> View file
                    </button>
                    <button className="secondary-button compact-btn" onClick={() => void openOrDownloadFile(true)}>
                      <Download size={14}/> Download
                    </button>
                  </>
                )}
              </div>
            </div>

            <div className="drawer-tabs" role="tablist">
              <button className={tab === 'overview' ? 'active' : ''} onClick={() => setTab('overview')}>Details</button>
              <button className={tab === 'pages' ? 'active' : ''} onClick={() => setTab('pages')}>Pages &amp; OCR</button>
              <button className={tab === 'versions' ? 'active' : ''} onClick={() => setTab('versions')}>Versions ({versions.length})</button>
              <button className={tab === 'related' ? 'active' : ''} onClick={() => setTab('related')}>Related ({related.length})</button>
              {canEdit && <button className={tab === 'manage' ? 'active' : ''} onClick={() => setTab('manage')}>Review &amp; Edit</button>}
            </div>

            <div className="drawer-body">
              {tab === 'overview' && (
                <div className="detail-section">
                  <h3>Classification &amp; Metadata</h3>
                  {[
                    ['Category', doc.category],
                    ['Group', doc.group],
                    ['Sensitivity', doc.sensitivity],
                    ['Status', doc.status],
                    ['Document date', doc.document_date || '—'],
                    ['Student roll', doc.student_roll || '—'],
                    ['Reference #', doc.reference_number || '—'],
                    ['Amount', doc.amount || '—'],
                    ['Student visible', doc.student_visible ? 'Approved' : 'Hidden'],
                    ['Confidence', doc.classification_score !== null ? `${Math.round(doc.classification_score * 100)}%` : '—'],
                  ].map(([label, value]) => (
                    <div className="detail-row" key={label}><span>{label}</span><strong>{value}</strong></div>
                  ))}
                  {doc.review_reasons.length > 0 && (
                    <div className="detail-box">
                      <strong>Review reasons</strong>
                      <ul>{doc.review_reasons.map((r, i) => <li key={i}>{String(r)}</li>)}</ul>
                    </div>
                  )}
                  <div className="detail-message">
                    <LockKeyhole size={18}/>
                    <span>Access is restricted based on your account permissions.</span>
                  </div>
                </div>
              )}

              {tab === 'pages' && (
                <div className="detail-section">
                  <div className="page-nav">
                    <button className="secondary-button compact-btn" disabled={pageNumber <= 1 || pageLoading} onClick={() => setPageNumber(p => Math.max(1, p - 1))}>
                      <ChevronLeft size={14}/> Prev
                    </button>
                    <span>Page {pageNumber}</span>
                    <button className="secondary-button compact-btn" disabled={pageLoading} onClick={() => setPageNumber(p => p + 1)}>
                      Next <ChevronRight size={14}/>
                    </button>
                  </div>
                  {pageLoading ? (
                    <p className="muted-copy">Loading page text…</p>
                  ) : pageError ? (
                    <p className="muted-copy">{pageError}</p>
                  ) : pageData ? (
                    <>
                      <div className="detail-row"><span>Method</span><strong>{pageData.method}</strong></div>
                      <div className="detail-row"><span>OCR confidence</span><strong>{pageData.ocr_confidence !== null ? `${Math.round(pageData.ocr_confidence * 100)}%` : '—'}</strong></div>
                      <pre className="page-text-box">{pageData.text || '(No extracted text on this page)'}</pre>
                      {pageData.entities.length > 0 && (
                        <div className="detail-box">
                          <strong>Extracted entities ({pageData.entities.length})</strong>
                          <ul>
                            {pageData.entities.map(ent => (
                              <li key={`${ent.entity_id}-${ent.label}`}>{ent.type}: {ent.label} ({Math.round(ent.confidence * 100)}%)</li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </>
                  ) : null}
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
                      <button className="secondary-button compact-btn" disabled={busy} onClick={() => versionFileRef.current?.click()}>
                        <Upload size={14}/> Upload new revision
                      </button>
                    </div>
                  )}
                  {versions.length ? versions.map(v => {
                    const isActive = v.id === doc.active_version_id
                    const isPending = v.id === doc.pending_version_id
                    return (
                      <div className="version-card" key={v.id}>
                        <div>
                          <strong>v{v.version_number} · {v.original_filename}</strong>
                          <small>{Math.max(1, Math.round(v.size_bytes / 1024))} KB · {v.job_status || 'READY'} {isActive ? '· ACTIVE' : isPending ? '· PENDING' : ''}</small>
                        </div>
                        <div className="version-actions">
                          <button className="icon-button" title="Download revision" onClick={() => void openOrDownloadFile(true, v.id)}><Download size={15}/></button>
                          {isAdmin && !isActive && !isPending && (
                            <button className="icon-button" title="Delete historical revision" disabled={busy} onClick={() => void handleDeleteVersion(v.id)}><Trash2 size={15}/></button>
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
                    <button key={rel.document_id} className="related-doc-card" onClick={() => onSelectDocId(rel.document_id)}>
                      <Link2 size={16}/>
                      <span>
                        <strong>{rel.title}</strong>
                        <small>{rel.category} · {rel.shared_entities.map(e => e.label).slice(0, 3).join(', ')}</small>
                      </span>
                      <ChevronRight size={15}/>
                    </button>
                  )) : <p className="muted-copy">No related documents sharing entities yet.</p>}
                </div>
              )}

              {tab === 'manage' && canEdit && (
                <div className="detail-section drawer-forms">
                  <div className="drawer-form-card">
                    <h4><ShieldCheck size={15}/> Review &amp; Approval</h4>
                    <label>Status
                      <select value={revStatus} onChange={e => setRevStatus(e.target.value as 'READY' | 'NEEDS_REVIEW')}>
                        <option value="READY">READY</option>
                        <option value="NEEDS_REVIEW">NEEDS_REVIEW</option>
                      </select>
                    </label>
                    <label>Category
                      <select value={revCategory} onChange={e => setRevCategory(e.target.value)}>
                        {CATEGORIES.map(c => <option key={c} value={c}>{c}</option>)}
                      </select>
                    </label>
                    <label>Sensitivity
                      <select value={revSensitivity} onChange={e => setRevSensitivity(e.target.value)}>
                        {SENSITIVITIES.map(s => <option key={s} value={s}>{s}</option>)}
                      </select>
                    </label>
                    <label>Student roll
                      <input value={revRoll} onChange={e => setRevRoll(e.target.value)} placeholder="e.g. 22BTCS088"/>
                    </label>
                    {isAdmin && (
                      <label className="checkbox-inline">
                        <input type="checkbox" checked={revClearFlags} onChange={e => setRevClearFlags(e.target.checked)}/>
                        <span>Clear sensitivity flags</span>
                      </label>
                    )}
                    {canApproveStudent && (
                      <label className="checkbox-inline">
                        <input type="checkbox" checked={revStudentVisible} onChange={e => setRevStudentVisible(e.target.checked)}/>
                        <span>Approve for student visibility</span>
                      </label>
                    )}
                    <label>Review reason
                      <input value={revReason} onChange={e => setRevReason(e.target.value)} placeholder="Reason for audit log"/>
                    </label>
                    <button className="primary-button compact-btn" disabled={busy} onClick={() => void handleReview()}>Submit review</button>
                  </div>

                  <div className="drawer-form-card">
                    <h4><PencilLine size={15}/> Edit Metadata</h4>
                    <label>Title
                      <input value={metaTitle} onChange={e => setMetaTitle(e.target.value)}/>
                    </label>
                    <label>Category
                      <select value={metaCategory} onChange={e => setMetaCategory(e.target.value)}>
                        {CATEGORIES.map(c => <option key={c} value={c}>{c}</option>)}
                      </select>
                    </label>
                    <label>Student roll
                      <input value={metaRoll} onChange={e => setMetaRoll(e.target.value)} placeholder="Optional"/>
                    </label>
                    <label>Document date
                      <input type="date" value={metaDate} onChange={e => setMetaDate(e.target.value)}/>
                    </label>
                    <label>Amount
                      <input value={metaAmount} onChange={e => setMetaAmount(e.target.value)} placeholder="e.g. 250000.00"/>
                    </label>
                    <label>Reference number
                      <input value={metaRef} onChange={e => setMetaRef(e.target.value)} placeholder="e.g. REF-2026-01"/>
                    </label>
                    <label>Change reason
                      <input value={metaReason} onChange={e => setMetaReason(e.target.value)} placeholder="Reason for audit log"/>
                    </label>
                    <button className="secondary-button compact-btn" disabled={busy} onClick={() => void handleSaveMetadata()}>Save metadata</button>
                  </div>

                  <div className="drawer-form-card danger-zone">
                    <h4>Lifecycle</h4>
                    <button className="secondary-button compact-btn" disabled={busy} onClick={() => void handleArchiveToggle()}>
                      {doc.archived_at ? <><ArchiveRestore size={14}/> Restore document</> : <><Archive size={14}/> Archive document</>}
                    </button>
                    {isAdmin && (
                      <>
                        <label>Permanent deletion reason
                          <input
                            value={deleteReason}
                            onChange={e => { setDeleteReason(e.target.value); setConfirmDeleteDoc(false) }}
                            placeholder="Required to permanently delete"
                          />
                        </label>
                        {!confirmDeleteDoc ? (
                          <button
                            className="danger-button compact-btn"
                            disabled={busy || !deleteReason.trim()}
                            onClick={() => setConfirmDeleteDoc(true)}
                          >
                            <Trash2 size={14}/> Permanently delete
                          </button>
                        ) : (
                          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                            <button
                              className="danger-button compact-btn"
                              disabled={busy}
                              onClick={() => void handlePermanentDelete()}
                            >
                              <Trash2 size={14}/> {busy ? 'Deleting…' : 'Confirm permanent delete'}
                            </button>
                            <button
                              className="secondary-button compact-btn"
                              disabled={busy}
                              onClick={() => setConfirmDeleteDoc(false)}
                            >
                              Cancel
                            </button>
                          </div>
                        )}
                      </>
                    )}
                  </div>
                </div>
              )}
            </div>
          </>
        )}
      </aside>
    </div>
  )
}
