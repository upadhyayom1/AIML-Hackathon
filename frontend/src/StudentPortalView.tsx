import { useEffect, useMemo, useState, type ChangeEvent, type FormEvent } from 'react'
import {
  AlertCircle,
  Bell,
  Check,
  CheckCheck,
  CloudUpload,
  Download,
  Eye,
  FileText,
  FolderClosed,
  History,
  RefreshCw,
  Send,
  Sparkles,
} from 'lucide-react'
import {
  api,
  ApiError,
  type AuthUser,
  type NotificationItem,
  type RoutingDocumentOut,
  type StudentSubmissionOut,
  type StudentSummaryOut,
} from './api'

type Tab = 'documents' | 'submissions' | 'notifications'

type StudentPortalViewProps = {
  token: string
  user: AuthUser
  initialTab?: Tab
  dataTick: number
  onOpenDocument: (docId: string) => void
  onChanged: () => void
  onNotice: (message: string) => void
}

const CATEGORY_TABS = [
  { key: '', label: 'All' },
  { key: 'INTERNSHIP', label: 'Internship' },
  { key: 'SCHOLARSHIP', label: 'Scholarship' },
  { key: 'BT_PROJECT', label: 'B.Tech Projects' },
  { key: 'MBA_RECORD', label: 'Academic Documents' },
  { key: 'OFFICIAL_NOTICE', label: 'Official Notices' },
]

function formatCat(cat: string) {
  return cat.replace(/_/g, ' ').toLowerCase().replace(/\b\w/g, c => c.toUpperCase())
}

function statusTone(status: string) {
  if (status === 'APPROVED' || status === 'STUDENT_VISIBLE') return 'classified'
  if (status === 'REJECTED' || status === 'NEEDS_CORRECTION') return 'review'
  return 'processing'
}

export default function StudentPortalView({
  token,
  user,
  initialTab = 'documents',
  dataTick,
  onOpenDocument,
  onChanged,
  onNotice,
}: StudentPortalViewProps) {
  const [tab, setTab] = useState<Tab>(initialTab)
  const [summary, setSummary] = useState<StudentSummaryOut | null>(null)
  const [myDocs, setMyDocs] = useState<RoutingDocumentOut[]>([])
  const [submissions, setSubmissions] = useState<StudentSubmissionOut[]>([])
  const [notifications, setNotifications] = useState<NotificationItem[]>([])
  const [unreadCount, setUnreadCount] = useState(0)
  const [catFilter, setCatFilter] = useState('')
  const [loading, setLoading] = useState(false)

  // Upload new submission state
  const [subFile, setSubFile] = useState<File | null>(null)
  const [subCategory, setSubCategory] = useState('')
  const [subTitle, setSubTitle] = useState('')
  const [subNotes, setSubNotes] = useState('')
  const [submitting, setSubmitting] = useState(false)

  // Correction re-upload state
  const [resubmitDocId, setResubmitDocId] = useState<string | null>(null)
  const [resubmitFile, setResubmitFile] = useState<File | null>(null)
  const [resubmitNotes, setResubmitNotes] = useState('')
  const [resubmitting, setResubmitting] = useState(false)
  const [expandedHistoryId, setExpandedHistoryId] = useState<string | null>(null)

  async function refreshAll() {
    setLoading(true)
    try {
      const [sum, docsRes, subsRes, notifRes] = await Promise.all([
        api.getStudentSummary(token),
        api.listStudentDocuments(token, catFilter || undefined),
        api.listStudentSubmissions(token),
        api.listNotifications(token),
      ])
      setSummary(sum)
      setMyDocs(docsRes)
      setSubmissions(subsRes)
      setNotifications(notifRes.items)
      setUnreadCount(notifRes.unread_count)
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Failed to load student portal data.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    setTab(initialTab)
  }, [initialTab])

  useEffect(() => {
    void refreshAll()
  }, [token, dataTick, catFilter])

  const groupedCounts = useMemo(() => {
    const counts: Record<string, number> = {}
    for (const d of myDocs) {
      counts[d.category] = (counts[d.category] || 0) + 1
    }
    return counts
  }, [myDocs])

  async function handleCreateSubmission(e: FormEvent) {
    e.preventDefault()
    if (!subFile) {
      onNotice('Please select a PDF or image file to submit.')
      return
    }
    setSubmitting(true)
    try {
      await api.submitStudentDocument(token, {
        file: subFile,
        category: subCategory || undefined,
        intended_recipient: 'DEPARTMENT',
        title: subTitle.trim() || undefined,
        notes: subNotes.trim() || undefined,
      })
      onNotice('Document submitted to the department review queue.')
      setSubFile(null)
      setSubTitle('')
      setSubNotes('')
      setSubCategory('')
      onChanged()
      await refreshAll()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Submission failed.')
    } finally {
      setSubmitting(false)
    }
  }

  async function handleResubmit(docId: string) {
    if (!resubmitFile) {
      onNotice('Choose a corrected file to upload.')
      return
    }
    setResubmitting(true)
    try {
      await api.resubmitStudentCorrection(token, docId, resubmitFile, resubmitNotes.trim() || undefined)
      onNotice('Corrected version uploaded and routed to the department.')
      setResubmitDocId(null)
      setResubmitFile(null)
      setResubmitNotes('')
      onChanged()
      await refreshAll()
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Could not upload correction.')
    } finally {
      setResubmitting(false)
    }
  }

  async function handleDownloadApproved(doc: RoutingDocumentOut) {
    try {
      const { blob, filename } = await api.fetchDocumentFile(token, doc.id, { download: true })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename || doc.filename || `${doc.title}.pdf`
      a.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Download failed.')
    }
  }

  async function handleDownloadOwnSubmission(sub: StudentSubmissionOut, versionId?: string) {
    try {
      const { blob, filename } = await api.fetchStudentSubmissionFile(token, sub.id, versionId)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename || sub.filename || `${sub.title}.pdf`
      a.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Could not download file.')
    }
  }

  async function handleMarkRead(id: string) {
    try {
      await api.markNotificationRead(token, id)
      await refreshAll()
    } catch {
      // ignore
    }
  }

  async function handleMarkAllRead() {
    try {
      await api.markAllNotificationsRead(token)
      await refreshAll()
    } catch {
      // ignore
    }
  }

  return (
    <div className="student-portal-view">
      <div className="page-heading compact">
        <div>
          <div className="eyebrow">STUDENT PORTAL · {user.roll_number || user.username.toUpperCase()}</div>
          <h1>Student Document Hub</h1>
          <p>Access approved official records, submit documents to your department, and track review updates.</p>
        </div>
        <button className="secondary-button" onClick={() => void refreshAll()} disabled={loading}>
          <RefreshCw size={15} /> {loading ? 'Refreshing…' : 'Refresh'}
        </button>
      </div>

      {!user.identity_verified && (
        <div className="search-error-banner" role="status" style={{ marginBottom: 16 }}>
          Identity verification pending: an administrator must verify your roll number ({user.roll_number || 'unassigned'}) before official department-published documents appear in My Documents.
        </div>
      )}

      <div className="stats-grid" style={{ marginBottom: 20 }}>
        <div className="metric-card clickable" onClick={() => setTab('documents')}>
          <span className="metric-icon blue"><FolderClosed size={19} /></span>
          <span className="metric-label">My Documents</span>
          <strong className="metric-value">{summary ? summary.my_documents : '—'}</strong>
          <span className="metric-caption">Approved official records</span>
        </div>
        <div className="metric-card clickable" onClick={() => setTab('submissions')}>
          <span className="metric-icon olive"><Send size={19} /></span>
          <span className="metric-label">My Submissions</span>
          <strong className="metric-value">{summary ? summary.my_submissions : '—'}</strong>
          <span className="metric-caption">Sent to department</span>
        </div>
        <div className="metric-card clickable" onClick={() => setTab('submissions')}>
          <span className="metric-icon amber"><AlertCircle size={19} /></span>
          <span className="metric-label">Pending Corrections</span>
          <strong className="metric-value">{summary ? summary.pending_corrections : '—'}</strong>
          <span className="metric-caption">Action required</span>
        </div>
        <div className="metric-card clickable" onClick={() => setTab('documents')}>
          <span className="metric-icon rose"><Sparkles size={19} /></span>
          <span className="metric-label">New Documents</span>
          <strong className="metric-value">{summary ? summary.new_documents : '—'}</strong>
          <span className="metric-caption">Published recently</span>
        </div>
      </div>

      <div className="tab-strip" role="tablist" style={{ display: 'flex', gap: 8, marginBottom: 16, flexWrap: 'wrap' }}>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'documents'}
          className={tab === 'documents' ? 'primary-button' : 'secondary-button'}
          onClick={() => setTab('documents')}
        >
          <FolderClosed size={15} /> My Documents ({myDocs.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'submissions'}
          className={tab === 'submissions' ? 'primary-button' : 'secondary-button'}
          onClick={() => setTab('submissions')}
        >
          <Send size={15} /> My Submissions ({submissions.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'notifications'}
          className={tab === 'notifications' ? 'primary-button' : 'secondary-button'}
          onClick={() => setTab('notifications')}
        >
          <Bell size={15} /> Notifications {unreadCount > 0 ? `(${unreadCount})` : ''}
        </button>
      </div>

      {tab === 'documents' && (
        <section className="panel documents-panel">
          <div className="table-heading" style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
            <div>
              <strong>My Official Documents</strong>
              <span>Documents verified and published to your roll number ({user.roll_number || 'N/A'})</span>
            </div>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {CATEGORY_TABS.map(c => (
                <button
                  key={c.key || 'ALL'}
                  type="button"
                  className={catFilter === c.key ? 'primary-button' : 'secondary-button'}
                  style={{ padding: '6px 10px', fontSize: 12 }}
                  onClick={() => setCatFilter(c.key)}
                >
                  {c.label}{c.key && groupedCounts[c.key] ? ` (${groupedCounts[c.key]})` : ''}
                </button>
              ))}
            </div>
          </div>

          {myDocs.length === 0 ? (
            <div className="empty-results">
              <FileText size={28} />
              <strong>No approved documents yet</strong>
              <p>Documents uploaded and approved for your roll number by the department will appear here.</p>
            </div>
          ) : (
            <div className="table-scroll">
              <table className="doc-table">
                <thead>
                  <tr>
                    <th>DOCUMENT</th>
                    <th>CATEGORY</th>
                    <th>PUBLISHED DATE</th>
                    <th>UPLOADED BY</th>
                    <th>AVAILABILITY</th>
                    <th>ACTIONS</th>
                  </tr>
                </thead>
                <tbody>
                  {myDocs.map(doc => (
                    <tr key={doc.id} style={doc.is_new ? { background: 'rgba(37, 99, 235, 0.04)' } : undefined}>
                      <td>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <strong>{doc.title}</strong>
                          {doc.is_new && (
                            <span className="table-status classified" style={{ fontSize: 11, padding: '2px 7px' }}>NEW</span>
                          )}
                        </div>
                        <small>{doc.filename}</small>
                      </td>
                      <td><span className="table-category">{formatCat(doc.category)}</span></td>
                      <td>{new Date(doc.published_at || doc.updated_at).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' })}</td>
                      <td>{doc.uploader_name || 'Department'}</td>
                      <td><span className="table-status classified"><span />Available</span></td>
                      <td>
                        <div style={{ display: 'flex', gap: 6 }}>
                          <button type="button" className="secondary-button" onClick={() => onOpenDocument(doc.id)}>
                            <Eye size={14} /> View
                          </button>
                          <button type="button" className="primary-button" onClick={() => void handleDownloadApproved(doc)}>
                            <Download size={14} /> Download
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

      {tab === 'submissions' && (
        <div style={{ display: 'grid', gap: 16 }}>
          <section className="panel" style={{ padding: 18 }}>
            <div className="section-title">
              <div>
                <h2>Submit a Document to the Department</h2>
                <p>Uploads are automatically linked to your verified roll number ({user.roll_number || 'N/A'}) and routed to the Department Incoming Submissions queue.</p>
              </div>
            </div>
            <form onSubmit={e => void handleCreateSubmission(e)} style={{ display: 'grid', gap: 10 }}>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                <input
                  type="text"
                  placeholder="Document title (optional)…"
                  value={subTitle}
                  onChange={e => setSubTitle(e.target.value)}
                  style={{ flex: '1 1 200px', padding: '8px 10px' }}
                />
                <select
                  value={subCategory}
                  onChange={e => setSubCategory(e.target.value)}
                  style={{ flex: '1 1 180px', padding: '8px 10px' }}
                  aria-label="Document category"
                >
                  <option value="">Let AI suggest category</option>
                  <option value="INTERNSHIP">Internship Certificate</option>
                  <option value="SCHOLARSHIP">Scholarship Document</option>
                  <option value="BT_PROJECT">B.Tech Project Report</option>
                  <option value="MBA_RECORD">Academic Application / Record</option>
                </select>
                <input
                  type="file"
                  accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp"
                  onChange={(e: ChangeEvent<HTMLInputElement>) => setSubFile(e.target.files?.[0] || null)}
                  style={{ flex: '1 1 220px' }}
                />
              </div>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                <input
                  type="text"
                  placeholder="Optional note for department reviewer…"
                  value={subNotes}
                  onChange={e => setSubNotes(e.target.value)}
                  style={{ flex: '1 1 300px', padding: '8px 10px' }}
                />
                <button type="submit" className="primary-button" disabled={submitting}>
                  <CloudUpload size={15} /> {submitting ? 'Submitting…' : 'Submit to Department'}
                </button>
              </div>
            </form>
          </section>

          <section className="panel documents-panel">
            <div className="table-heading">
              <strong>My Submissions</strong>
              <span>Track department review status, read remarks, and upload corrections if requested</span>
            </div>
            {submissions.length === 0 ? (
              <div className="empty-results">
                <Send size={28} />
                <strong>No submissions yet</strong>
                <p>Use the form above to submit an internship certificate, scholarship form, or project report.</p>
              </div>
            ) : (
              <div className="table-scroll">
                <table className="doc-table">
                  <thead>
                    <tr>
                      <th>SUBMISSION</th>
                      <th>CATEGORY</th>
                      <th>STATUS</th>
                      <th>REMARKS</th>
                      <th>ACTIONS</th>
                    </tr>
                  </thead>
                  <tbody>
                    {submissions.map(sub => (
                      <>
                        <tr key={sub.id}>
                          <td>
                            <strong>{sub.title}</strong>
                            <div><small>{sub.filename} · v{sub.versions[0]?.version_number || 1}</small></div>
                          </td>
                          <td><span className="table-category">{formatCat(sub.category)}</span></td>
                          <td>
                            <span className={`table-status ${statusTone(sub.review_status)}`}>
                              <span />{sub.review_status.replace(/_/g, ' ')}
                            </span>
                          </td>
                          <td>
                            {sub.review_remarks ? (
                              <span style={{ fontSize: 13 }}>{sub.review_remarks}</span>
                            ) : (
                              <small>—</small>
                            )}
                          </td>
                          <td>
                            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                              <button type="button" className="secondary-button" onClick={() => void handleDownloadOwnSubmission(sub)}>
                                <Download size={14} /> Download
                              </button>
                              <button
                                type="button"
                                className="secondary-button"
                                onClick={() => setExpandedHistoryId(expandedHistoryId === sub.id ? null : sub.id)}
                              >
                                <History size={14} /> Versions ({sub.versions.length})
                              </button>
                              {sub.review_status === 'NEEDS_CORRECTION' && (
                                <button
                                  type="button"
                                  className="primary-button"
                                  onClick={() => setResubmitDocId(resubmitDocId === sub.id ? null : sub.id)}
                                >
                                  <CloudUpload size={14} /> Upload Correction
                                </button>
                              )}
                            </div>
                          </td>
                        </tr>
                        {resubmitDocId === sub.id && (
                          <tr key={`${sub.id}-resubmit`}>
                            <td colSpan={5} style={{ background: 'rgba(245, 158, 11, 0.08)', padding: 14 }}>
                              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                                <input
                                  type="file"
                                  accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp"
                                  onChange={e => setResubmitFile(e.target.files?.[0] || null)}
                                />
                                <input
                                  type="text"
                                  placeholder="Note describing your correction…"
                                  value={resubmitNotes}
                                  onChange={e => setResubmitNotes(e.target.value)}
                                  style={{ flex: '1 1 220px', padding: '8px 10px' }}
                                />
                                <button
                                  type="button"
                                  className="primary-button"
                                  disabled={resubmitting}
                                  onClick={() => void handleResubmit(sub.id)}
                                >
                                  {resubmitting ? 'Uploading…' : 'Submit Corrected Version'}
                                </button>
                              </div>
                            </td>
                          </tr>
                        )}
                        {expandedHistoryId === sub.id && (
                          <tr key={`${sub.id}-history`}>
                            <td colSpan={5} style={{ background: 'rgba(15, 23, 42, 0.02)', padding: 12 }}>
                              <strong style={{ fontSize: 12 }}>Version History (preserved)</strong>
                              <div style={{ display: 'grid', gap: 6, marginTop: 8 }}>
                                {sub.versions.map(v => (
                                  <div key={v.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 13 }}>
                                    <span>
                                      <strong>v{v.version_number}</strong> · {v.original_filename} · {new Date(v.created_at).toLocaleString()}
                                    </span>
                                    <button
                                      type="button"
                                      className="secondary-button"
                                      style={{ padding: '4px 8px', fontSize: 12 }}
                                      onClick={() => void handleDownloadOwnSubmission(sub, v.id)}
                                    >
                                      Download v{v.version_number}
                                    </button>
                                  </div>
                                ))}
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
        </div>
      )}

      {tab === 'notifications' && (
        <section className="panel documents-panel">
          <div className="table-heading" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <div>
              <strong>Notifications</strong>
              <span>Updates on published documents and submission reviews</span>
            </div>
            {unreadCount > 0 && (
              <button type="button" className="secondary-button" onClick={() => void handleMarkAllRead()}>
                <CheckCheck size={15} /> Mark all read
              </button>
            )}
          </div>
          {notifications.length === 0 ? (
            <div className="empty-results">
              <Bell size={28} />
              <strong>No notifications</strong>
              <p>You will be notified when the department publishes a document or reviews your submission.</p>
            </div>
          ) : (
            <div style={{ display: 'grid', gap: 8 }}>
              {notifications.map(n => (
                <div
                  key={n.id}
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: 12,
                    padding: '12px 14px',
                    borderRadius: 10,
                    border: '1px solid rgba(15, 23, 42, 0.08)',
                    background: n.is_read ? 'transparent' : 'rgba(37, 99, 235, 0.05)',
                  }}
                >
                  <div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <strong>{n.title}</strong>
                      {!n.is_read && <span className="table-status classified" style={{ fontSize: 11, padding: '2px 6px' }}>Unread</span>}
                    </div>
                    <div style={{ fontSize: 13, marginTop: 2 }}>{n.message}</div>
                    <small style={{ opacity: 0.7 }}>{new Date(n.created_at).toLocaleString()}</small>
                  </div>
                  {!n.is_read && (
                    <button type="button" className="secondary-button" onClick={() => void handleMarkRead(n.id)}>
                      <Check size={14} /> Mark read
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  )
}
