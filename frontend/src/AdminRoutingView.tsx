import { useEffect, useMemo, useState, type ChangeEvent, type FormEvent } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  CloudUpload,
  Eye,
  FileCheck2,
  FileSearch,
  Inbox,
  RefreshCw,
  Send,
  UserCheck,
  XCircle,
} from 'lucide-react'
import {
  api,
  ApiError,
  type AuthUser,
  type RoutingDocumentOut,
  type RoutingSummaryOut,
  type StudentDirectoryItem,
} from './api'

type Tab = 'incoming' | 'distribution' | 'unassigned'

type AdminRoutingViewProps = {
  token: string
  user: AuthUser
  initialTab?: Tab
  dataTick: number
  onOpenDocument: (docId: string) => void
  onChanged: () => void
  onNotice: (message: string) => void
}

function formatStatusBadge(status: string) {
  return status.replace(/_/g, ' ')
}

function badgeTone(status: string): string {
  if (status === 'APPROVED' || status === 'STUDENT_VISIBLE') return 'classified'
  if (status === 'REJECTED' || status === 'NEEDS_CORRECTION' || status === 'UNASSIGNED') return 'review'
  return 'processing'
}

export default function AdminRoutingView({
  token,
  initialTab = 'incoming',
  dataTick,
  onOpenDocument,
  onChanged,
  onNotice,
}: AdminRoutingViewProps) {
  const [tab, setTab] = useState<Tab>(initialTab)
  const [summary, setSummary] = useState<RoutingSummaryOut | null>(null)
  const [incoming, setIncoming] = useState<RoutingDocumentOut[]>([])
  const [distribution, setDistribution] = useState<RoutingDocumentOut[]>([])
  const [unassigned, setUnassigned] = useState<RoutingDocumentOut[]>([])
  const [students, setStudents] = useState<StudentDirectoryItem[]>([])
  const [loading, setLoading] = useState(false)
  const [busyId, setBusyId] = useState<string | null>(null)

  // Filters for Incoming Submissions
  const [reviewFilter, setReviewFilter] = useState('')
  const [categoryFilter, setCategoryFilter] = useState('')

  // Inline review panel state
  const [activeReviewDocId, setActiveReviewDocId] = useState<string | null>(null)
  const [reviewRemarks, setReviewRemarks] = useState('')
  const [internalRemarks, setInternalRemarks] = useState('')
  const [publishOnApprove, setPublishOnApprove] = useState(false)

  // Student assignment state (for Unassigned & Distribution)
  const [assignStudentMap, setAssignStudentMap] = useState<Record<string, string>>({})
  const [assignReasonMap, setAssignReasonMap] = useState<Record<string, string>>({})

  // Direct Admin-to-Student Upload state
  const [uploadStudentQuery, setUploadStudentQuery] = useState('')
  const [uploadStudentId, setUploadStudentId] = useState('')
  const [uploadFiles, setUploadFiles] = useState<File[]>([])
  const [uploading, setUploading] = useState(false)

  async function refreshAll() {
    setLoading(true)
    try {
      const [sum, inc, dist, unas, stuList] = await Promise.all([
        api.getRoutingSummary(token),
        api.listIncomingSubmissions(token, {
          review_status: reviewFilter || undefined,
          category: categoryFilter || undefined,
        }),
        api.listStudentDistribution(token),
        api.listUnassignedDocuments(token),
        api.searchStudents(token),
      ])
      setSummary(sum)
      setIncoming(inc)
      setDistribution(dist)
      setUnassigned(unas)
      setStudents(stuList)
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Failed to load student routing data.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void refreshAll()
  }, [token, dataTick, reviewFilter, categoryFilter])

  const filteredStudentsForUpload = useMemo(() => {
    const q = uploadStudentQuery.trim().toLowerCase()
    if (!q) return students
    return students.filter(
      s =>
        s.display_name.toLowerCase().includes(q) ||
        s.username.toLowerCase().includes(q) ||
        (s.roll_number || '').toLowerCase().includes(q),
    )
  }, [students, uploadStudentQuery])

  async function handleSubmissionReview(
    doc: RoutingDocumentOut,
    action: 'APPROVE' | 'REJECT' | 'REQUEST_CORRECTION' | 'UNDER_REVIEW',
  ) {
    if ((action === 'REJECT' || action === 'REQUEST_CORRECTION') && !reviewRemarks.trim()) {
      onNotice('Please enter remarks explaining the rejection or requested correction.')
      return
    }
    setBusyId(doc.id)
    try {
      await api.reviewStudentSubmission(token, doc.id, {
        action,
        remarks: reviewRemarks.trim() || undefined,
        internal_remarks: internalRemarks.trim() || undefined,
        publish_to_student: action === 'APPROVE' ? publishOnApprove : false,
      })
      onNotice(`Submission '${doc.title}' updated (${action.replace(/_/g, ' ').toLowerCase()}).`)
      setActiveReviewDocId(null)
      setReviewRemarks('')
      setInternalRemarks('')
      setPublishOnApprove(false)
      onChanged()
      await refreshAll()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Review action failed.')
    } finally {
      setBusyId(null)
    }
  }

  async function handleAssignStudent(doc: RoutingDocumentOut, approvePublication: boolean) {
    const selectedId = assignStudentMap[doc.id] || doc.recipient_student_id || doc.owner_student_id || ''
    const reason = (assignReasonMap[doc.id] || '').trim() || 'Verified student roll number and assigned owner'
    if (!selectedId) {
      onNotice('Select a verified student account first.')
      return
    }
    setBusyId(doc.id)
    try {
      await api.assignDocumentStudent(token, doc.id, {
        student_id: selectedId,
        reason,
        approve_publication: approvePublication,
      })
      onNotice(
        approvePublication
          ? `Assigned and published '${doc.title}' to student portal.`
          : `Assigned '${doc.title}' to student.`,
      )
      onChanged()
      await refreshAll()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Could not assign student.')
    } finally {
      setBusyId(null)
    }
  }

  async function handlePublish(doc: RoutingDocumentOut) {
    setBusyId(doc.id)
    try {
      await api.publishDocumentToStudent(token, doc.id, {
        reason: 'Approved by department for student portal visibility',
        student_id: assignStudentMap[doc.id] || doc.recipient_student_id || undefined,
      })
      onNotice(`Published '${doc.title}' to student portal and sent notification.`)
      onChanged()
      await refreshAll()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Could not publish document.')
    } finally {
      setBusyId(null)
    }
  }

  async function handleWithdraw(doc: RoutingDocumentOut) {
    setBusyId(doc.id)
    try {
      await api.withdrawDocumentFromStudent(token, doc.id, 'Withdrawn by department administrator')
      onNotice(`Withdrew '${doc.title}' from student portal.`)
      onChanged()
      await refreshAll()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Could not withdraw document.')
    } finally {
      setBusyId(null)
    }
  }

  async function handleDirectUpload(e: FormEvent) {
    e.preventDefault()
    if (!uploadFiles.length) {
      onNotice('Choose at least one PDF or image file to upload.')
      return
    }
    setUploading(true)
    try {
      const res = await api.uploadDocumentsForStudent(token, uploadFiles, {
        recipient_student_id: uploadStudentId || undefined,
      })
      const okCount = res.items.filter(i => i.status !== 'REJECTED').length
      onNotice(`Uploaded ${okCount} document(s) for student distribution. OCR/AI processing queued.`)
      setUploadFiles([])
      onChanged()
      await refreshAll()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Upload failed.')
    } finally {
      setUploading(false)
    }
  }

  function onFilePick(e: ChangeEvent<HTMLInputElement>) {
    setUploadFiles(Array.from(e.target.files || []))
  }

  return (
    <div className="routing-view">
      <div className="page-heading compact">
        <div>
          <div className="eyebrow">TWO-WAY STUDENT &amp; DEPARTMENT EXCHANGE</div>
          <h1>Student Document Routing</h1>
          <p>Review incoming student submissions, distribute official student records, and resolve unassigned files.</p>
        </div>
        <button className="secondary-button" onClick={() => void refreshAll()} disabled={loading}>
          <RefreshCw size={15} /> {loading ? 'Refreshing…' : 'Refresh'}
        </button>
      </div>

      <div className="stats-grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(175px, 1fr))', marginBottom: 20 }}>
        <div className="metric-card clickable" onClick={() => setTab('incoming')}>
          <span className="metric-icon blue"><Inbox size={19} /></span>
          <span className="metric-label">Incoming Submissions</span>
          <strong className="metric-value">{summary ? summary.incoming_submissions : '—'}</strong>
          <span className="metric-caption">Submitted by students</span>
        </div>
        <div className="metric-card clickable" onClick={() => setTab('incoming')}>
          <span className="metric-icon amber"><FileSearch size={19} /></span>
          <span className="metric-label">Pending Reviews</span>
          <strong className="metric-value">{summary ? summary.pending_reviews : '—'}</strong>
          <span className="metric-caption">Awaiting staff action</span>
        </div>
        <div className="metric-card clickable" onClick={() => setTab('distribution')}>
          <span className="metric-icon olive"><FileCheck2 size={19} /></span>
          <span className="metric-label">Published Student Docs</span>
          <strong className="metric-value">{summary ? summary.published_student_documents : '—'}</strong>
          <span className="metric-caption">Visible in student portals</span>
        </div>
        <div className="metric-card clickable" onClick={() => setTab('unassigned')}>
          <span className="metric-icon rose"><AlertTriangle size={19} /></span>
          <span className="metric-label">Unassigned Documents</span>
          <strong className="metric-value">{summary ? summary.unassigned_documents : '—'}</strong>
          <span className="metric-caption">Needs owner verification</span>
        </div>
        <div className="metric-card clickable" onClick={() => { setTab('incoming'); setReviewFilter('NEEDS_CORRECTION') }}>
          <span className="metric-icon amber"><RefreshCw size={19} /></span>
          <span className="metric-label">Correction Requests</span>
          <strong className="metric-value">{summary ? summary.correction_requests : '—'}</strong>
          <span className="metric-caption">Awaiting student re-upload</span>
        </div>
      </div>

      <div className="tab-strip" role="tablist" style={{ display: 'flex', gap: 8, marginBottom: 16, flexWrap: 'wrap' }}>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'incoming'}
          className={tab === 'incoming' ? 'primary-button' : 'secondary-button'}
          onClick={() => setTab('incoming')}
        >
          Incoming Student Submissions ({incoming.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'distribution'}
          className={tab === 'distribution' ? 'primary-button' : 'secondary-button'}
          onClick={() => setTab('distribution')}
        >
          Student Document Distribution ({distribution.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'unassigned'}
          className={tab === 'unassigned' ? 'primary-button' : 'secondary-button'}
          onClick={() => setTab('unassigned')}
        >
          Unassigned Documents ({unassigned.length})
        </button>
      </div>

      {tab === 'incoming' && (
        <section className="panel documents-panel">
          <div className="table-heading" style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
            <div>
              <strong>Incoming Student Submissions</strong>
              <span>Documents submitted by students for department review</span>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <select value={reviewFilter} onChange={e => setReviewFilter(e.target.value)} aria-label="Filter by review status">
                <option value="">All review statuses</option>
                <option value="SUBMITTED">Submitted</option>
                <option value="PROCESSING">Processing</option>
                <option value="UNDER_REVIEW">Under Review</option>
                <option value="NEEDS_CORRECTION">Needs Correction</option>
                <option value="APPROVED">Approved</option>
                <option value="REJECTED">Rejected</option>
              </select>
              <select value={categoryFilter} onChange={e => setCategoryFilter(e.target.value)} aria-label="Filter by category">
                <option value="">All categories</option>
                <option value="INTERNSHIP">Internship</option>
                <option value="SCHOLARSHIP">Scholarship</option>
                <option value="BT_PROJECT">B.Tech Project</option>
                <option value="MBA_RECORD">Academic Record</option>
              </select>
            </div>
          </div>

          {incoming.length === 0 ? (
            <div className="empty-results">
              <Inbox size={28} />
              <strong>No incoming student submissions</strong>
              <p>Documents uploaded by students in their Student Portal will appear here automatically.</p>
            </div>
          ) : (
            <div className="table-scroll">
              <table className="doc-table">
                <thead>
                  <tr>
                    <th>STUDENT</th>
                    <th>DOCUMENT</th>
                    <th>CATEGORY</th>
                    <th>AI STATUS</th>
                    <th>REVIEW STATUS</th>
                    <th>ACTIONS</th>
                  </tr>
                </thead>
                <tbody>
                  {incoming.map(doc => (
                    <>
                      <tr key={doc.id}>
                        <td>
                          <strong>{doc.student_name || 'Student'}</strong>
                          <div><small>{doc.student_roll || 'No roll'}</small></div>
                        </td>
                        <td>
                          <strong>{doc.title}</strong>
                          <div><small>{doc.filename} · v{doc.version_count}</small></div>
                        </td>
                        <td><span className="table-category">{formatStatusBadge(doc.category)}</span></td>
                        <td><span className={`table-status ${doc.status === 'READY' ? 'classified' : 'review'}`}><span />{doc.status}</span></td>
                        <td><span className={`table-status ${badgeTone(doc.review_status)}`}><span />{formatStatusBadge(doc.review_status)}</span></td>
                        <td>
                          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                            <button type="button" className="secondary-button" onClick={() => onOpenDocument(doc.id)}>
                              <Eye size={14} /> Open
                            </button>
                            <button
                              type="button"
                              className="primary-button"
                              onClick={() => {
                                setActiveReviewDocId(activeReviewDocId === doc.id ? null : doc.id)
                                setReviewRemarks(doc.review_remarks || '')
                                setInternalRemarks(doc.internal_remarks || '')
                              }}
                            >
                              Review
                            </button>
                          </div>
                        </td>
                      </tr>
                      {activeReviewDocId === doc.id && (
                        <tr key={`${doc.id}-review`}>
                          <td colSpan={6} style={{ background: 'rgba(15, 23, 42, 0.03)', padding: 14 }}>
                            <div style={{ display: 'grid', gap: 10 }}>
                              <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
                                <input
                                  type="text"
                                  placeholder="Remarks for student (required for Reject / Request Correction)…"
                                  value={reviewRemarks}
                                  onChange={e => setReviewRemarks(e.target.value)}
                                  style={{ flex: '2 1 260px', padding: '8px 10px' }}
                                />
                                <input
                                  type="text"
                                  placeholder="Internal department remarks (hidden from student)…"
                                  value={internalRemarks}
                                  onChange={e => setInternalRemarks(e.target.value)}
                                  style={{ flex: '1 1 220px', padding: '8px 10px' }}
                                />
                              </div>
                              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
                                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                                  <input
                                    type="checkbox"
                                    checked={publishOnApprove}
                                    onChange={e => setPublishOnApprove(e.target.checked)}
                                  />
                                  Also publish approved record to student&apos;s My Documents
                                </label>
                                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                                  <button
                                    type="button"
                                    className="primary-button"
                                    disabled={busyId === doc.id}
                                    onClick={() => void handleSubmissionReview(doc, 'APPROVE')}
                                  >
                                    <CheckCircle2 size={14} /> Approve
                                  </button>
                                  <button
                                    type="button"
                                    className="secondary-button"
                                    disabled={busyId === doc.id}
                                    onClick={() => void handleSubmissionReview(doc, 'REQUEST_CORRECTION')}
                                  >
                                    <RefreshCw size={14} /> Request Correction
                                  </button>
                                  <button
                                    type="button"
                                    className="secondary-button"
                                    disabled={busyId === doc.id}
                                    onClick={() => void handleSubmissionReview(doc, 'REJECT')}
                                  >
                                    <XCircle size={14} /> Reject
                                  </button>
                                </div>
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {tab === 'distribution' && (
        <div style={{ display: 'grid', gap: 16 }}>
          <section className="panel" style={{ padding: 18 }}>
            <div className="section-title">
              <div>
                <h2>Upload Student-Specific Document</h2>
                <p>Upload a certificate, scholarship letter, or notice. AI will extract the roll number if not pre-selected; publication still requires approval.</p>
              </div>
            </div>
            <form onSubmit={e => void handleDirectUpload(e)} style={{ display: 'grid', gap: 12 }}>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                <input
                  type="text"
                  placeholder="Search student by name or roll number…"
                  value={uploadStudentQuery}
                  onChange={e => setUploadStudentQuery(e.target.value)}
                  style={{ flex: '1 1 220px', padding: '8px 10px' }}
                />
                <select
                  value={uploadStudentId}
                  onChange={e => setUploadStudentId(e.target.value)}
                  style={{ flex: '1 1 260px', padding: '8px 10px' }}
                  aria-label="Target student recipient"
                >
                  <option value="">Auto-detect student via OCR/AI</option>
                  {filteredStudentsForUpload.map(s => (
                    <option key={s.id} value={s.id}>
                      {s.display_name} ({s.roll_number || s.username})
                    </option>
                  ))}
                </select>
                <input
                  type="file"
                  multiple
                  accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp"
                  onChange={onFilePick}
                  style={{ flex: '1 1 220px' }}
                />
                <button type="submit" className="primary-button" disabled={uploading}>
                  <CloudUpload size={15} /> {uploading ? 'Uploading…' : 'Upload & Process'}
                </button>
              </div>
            </form>
          </section>

          <section className="panel documents-panel">
            <div className="table-heading">
              <strong>Student Document Distribution</strong>
              <span>Confirm AI-detected student ownership and approve visibility in the student&apos;s portal</span>
            </div>
            {distribution.length === 0 ? (
              <div className="empty-results">
                <Send size={28} />
                <strong>No student distribution records yet</strong>
                <p>Upload a student-targeted document above to start the verification and publication workflow.</p>
              </div>
            ) : (
              <div className="table-scroll">
                <table className="doc-table">
                  <thead>
                    <tr>
                      <th>DOCUMENT</th>
                      <th>PROPOSED RECIPIENT</th>
                      <th>CATEGORY / SENSITIVITY</th>
                      <th>ROUTING STATUS</th>
                      <th>ACTIONS</th>
                    </tr>
                  </thead>
                  <tbody>
                    {distribution.map(doc => (
                      <tr key={doc.id}>
                        <td>
                          <strong>{doc.title}</strong>
                          <div><small>{doc.filename}</small></div>
                        </td>
                        <td>
                          <select
                            value={assignStudentMap[doc.id] ?? doc.recipient_student_id ?? doc.owner_student_id ?? ''}
                            onChange={e => setAssignStudentMap(m => ({ ...m, [doc.id]: e.target.value }))}
                            aria-label={`Recipient for ${doc.title}`}
                            style={{ maxWidth: 220 }}
                          >
                            <option value="">Select student…</option>
                            {students.map(s => (
                              <option key={s.id} value={s.id}>
                                {s.display_name} ({s.roll_number || s.username})
                              </option>
                            ))}
                          </select>
                          {doc.detected_student_rolls.length > 0 && (
                            <div><small>AI detected: {doc.detected_student_rolls.join(', ')}</small></div>
                          )}
                        </td>
                        <td>
                          <span className="table-category">{formatStatusBadge(doc.category)}</span>
                          <div><small>{doc.sensitivity}</small></div>
                        </td>
                        <td>
                          <span className={`table-status ${badgeTone(doc.routing_status)}`}>
                            <span />{doc.student_visible ? 'STUDENT VISIBLE' : formatStatusBadge(doc.routing_status)}
                          </span>
                        </td>
                        <td>
                          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                            <button type="button" className="secondary-button" onClick={() => onOpenDocument(doc.id)}>
                              <Eye size={14} /> Open
                            </button>
                            {!doc.student_visible ? (
                              <button
                                type="button"
                                className="primary-button"
                                disabled={busyId === doc.id || doc.category === 'UFM' || doc.sensitivity === 'CONFIDENTIAL'}
                                onClick={() => void handlePublish(doc)}
                                title={doc.sensitivity === 'CONFIDENTIAL' ? 'Confidential documents cannot be published to students' : 'Confirm recipient and publish'}
                              >
                                <UserCheck size={14} /> Confirm &amp; Publish
                              </button>
                            ) : (
                              <button
                                type="button"
                                className="secondary-button"
                                disabled={busyId === doc.id}
                                onClick={() => void handleWithdraw(doc)}
                              >
                                Withdraw
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {tab === 'unassigned' && (
        <section className="panel documents-panel">
          <div className="table-heading">
            <strong>Unassigned &amp; Ambiguous Documents</strong>
            <span>Documents with missing, unrecognized, or multiple conflicting roll numbers</span>
          </div>
          {unassigned.length === 0 ? (
            <div className="empty-results">
              <CheckCircle2 size={28} />
              <strong>No unassigned documents</strong>
              <p>All student-related documents have verified student ownership.</p>
            </div>
          ) : (
            <div className="table-scroll">
              <table className="doc-table">
                <thead>
                  <tr>
                    <th>DOCUMENT</th>
                    <th>DETECTED ROLLS / REASON</th>
                    <th>ASSIGN STUDENT</th>
                    <th>REASON</th>
                    <th>ACTIONS</th>
                  </tr>
                </thead>
                <tbody>
                  {unassigned.map(doc => (
                    <tr key={doc.id}>
                      <td>
                        <strong>{doc.title}</strong>
                        <div><small>{doc.filename} · {doc.category}</small></div>
                      </td>
                      <td>
                        <small>{doc.detected_student_rolls.length ? `Detected: ${doc.detected_student_rolls.join(', ')}` : 'No roll detected'}</small>
                        {doc.review_reasons.length > 0 && (
                          <div><small>{String(doc.review_reasons[0])}</small></div>
                        )}
                      </td>
                      <td>
                        <select
                          value={assignStudentMap[doc.id] || ''}
                          onChange={e => setAssignStudentMap(m => ({ ...m, [doc.id]: e.target.value }))}
                          aria-label={`Assign student for ${doc.title}`}
                        >
                          <option value="">Select verified student…</option>
                          {students.map(s => (
                            <option key={s.id} value={s.id}>
                              {s.display_name} ({s.roll_number || s.username})
                            </option>
                          ))}
                        </select>
                      </td>
                      <td>
                        <input
                          type="text"
                          placeholder="Verification reason…"
                          value={assignReasonMap[doc.id] || ''}
                          onChange={e => setAssignReasonMap(m => ({ ...m, [doc.id]: e.target.value }))}
                          style={{ padding: '6px 8px', width: 170 }}
                        />
                      </td>
                      <td>
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                          <button type="button" className="secondary-button" onClick={() => onOpenDocument(doc.id)}>
                            Open
                          </button>
                          <button
                            type="button"
                            className="secondary-button"
                            disabled={busyId === doc.id}
                            onClick={() => void handleAssignStudent(doc, false)}
                          >
                            Assign
                          </button>
                          <button
                            type="button"
                            className="primary-button"
                            disabled={busyId === doc.id || doc.category === 'UFM' || doc.sensitivity === 'CONFIDENTIAL'}
                            onClick={() => void handleAssignStudent(doc, true)}
                          >
                            Assign &amp; Publish
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  )
}
