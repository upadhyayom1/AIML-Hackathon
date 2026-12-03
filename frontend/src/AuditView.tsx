import { useEffect, useState } from 'react'
import { Activity, ArrowDownToLine, ChevronLeft, ChevronRight, RefreshCw, RotateCcw } from 'lucide-react'
import { api, ApiError, triggerBlobDownload, type AuditLogOut } from './api'

const PAGE_SIZE = 50

const AUDIT_ACTIONS = [
  'DOCUMENT_UPLOADED',
  'OCR_STARTED',
  'OCR_COMPLETED',
  'OCR_FAILED',
  'DOCUMENT_CLASSIFIED',
  'METADATA_UPDATED',
  'REVIEWED',
  'VERSION_CREATED',
  'VERSION_PROMOTED',
  'VERSION_DELETED',
  'DOCUMENT_ARCHIVED',
  'DOCUMENT_RESTORED',
  'DOCUMENT_DELETED',
  'USER_CREATED',
  'ROLE_CHANGED',
]

function formatDiffValue(val: unknown): string {
  if (val === null || val === undefined || val === '') return '—'
  if (typeof val === 'boolean') return val ? 'true' : 'false'
  if (typeof val === 'object') return JSON.stringify(val)
  return String(val)
}

function renderDetailSummary(log: AuditLogOut) {
  const details = log.details || {}
  const parts: string[] = []
  if (typeof details.title === 'string') parts.push(`"${details.title}"`)
  if (typeof details.filename === 'string') parts.push(details.filename)
  if (details.version_number !== undefined) parts.push(`v${String(details.version_number)}`)
  if (typeof details.category === 'string') parts.push(`category: ${details.category}`)
  if (typeof details.status === 'string') parts.push(`status: ${details.status}`)
  if (details.deleted_version_count !== undefined) parts.push(`${String(details.deleted_version_count)} version(s) removed`)
  if (typeof details.reason === 'string') parts.push(`reason: ${details.reason}`)
  if (typeof details.username === 'string') parts.push(`user: ${details.username}`)
  if (typeof details.new_role === 'string' && details.new_role !== details.old_role) {
    parts.push(`role: ${formatDiffValue(details.old_role)} → ${details.new_role}`)
  }
  if (details.new_identity_verified !== undefined && details.new_identity_verified !== details.old_identity_verified) {
    parts.push(`identity_verified: ${formatDiffValue(details.old_identity_verified)} → ${formatDiffValue(details.new_identity_verified)}`)
  }
  if (details.new_active !== undefined && details.new_active !== details.old_active) {
    parts.push(`active: ${formatDiffValue(details.old_active)} → ${formatDiffValue(details.new_active)}`)
  }

  const changesObj = (details.changes && typeof details.changes === 'object' && !Array.isArray(details.changes))
    ? (details.changes as Record<string, { old?: unknown; new?: unknown }>)
    : null
  const changeEntries = changesObj ? Object.entries(changesObj) : []

  const headline = parts.length
    ? parts.join(' · ')
    : (JSON.stringify(details) === '{}' ? '—' : JSON.stringify(details).slice(0, 110))

  return (
    <div>
      <div>{headline}</div>
      {changeEntries.length > 0 && (
        <div className="audit-diff-list">
          {changeEntries.map(([field, diff]) => (
            <span className="audit-diff-chip" key={field}>
              <span>{field}:</span>
              <em>{formatDiffValue(diff?.old)}</em>
              <span>→</span>
              <strong>{formatDiffValue(diff?.new)}</strong>
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

type AuditViewProps = {
  token: string
  onOpenDocumentId: (docId: string) => void
  onNotice: (message: string) => void
}

export default function AuditView({ token, onOpenDocumentId, onNotice }: AuditViewProps) {
  const [logs, setLogs] = useState<AuditLogOut[]>([])
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [action, setAction] = useState('')
  const [documentId, setDocumentId] = useState('')
  const [actorId, setActorId] = useState('')
  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')
  const [reloadTick, setReloadTick] = useState(0)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError('')
    const timer = window.setTimeout(() => {
      api.listAuditLogs(token, {
        action: action || undefined,
        document_id: documentId.trim() || undefined,
        actor_id: actorId.trim() || undefined,
        date_from: dateFrom.trim() || undefined,
        date_to: dateTo.trim() || undefined,
        limit: PAGE_SIZE,
        offset,
      })
        .then(res => {
          if (cancelled) return
          setLogs(res.items)
          setTotal(res.total)
        })
        .catch(err => {
          if (cancelled) return
          const msg = err instanceof ApiError ? err.message : 'Failed to load audit logs.'
          setError(msg)
          setLogs([])
          setTotal(0)
        })
        .finally(() => {
          if (!cancelled) setLoading(false)
        })
    }, documentId.trim() || actorId.trim() ? 220 : 0)

    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [token, action, documentId, actorId, dateFrom, dateTo, offset, reloadTick])

  function resetFilters() {
    setAction('')
    setDocumentId('')
    setActorId('')
    setDateFrom('')
    setDateTo('')
    setOffset(0)
  }

  async function handleExport() {
    try {
      const { blob, filename } = await api.exportAuditCsv(token, {
        action: action || undefined,
        document_id: documentId.trim() || undefined,
        actor_id: actorId.trim() || undefined,
        date_from: dateFrom.trim() || undefined,
        date_to: dateTo.trim() || undefined,
      })
      triggerBlobDownload(blob, filename || 'campusvault-audit.csv')
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Audit CSV export failed.')
    }
  }

  const hasFilters = Boolean(action || documentId.trim() || actorId.trim() || dateFrom.trim() || dateTo.trim())
  const startIdx = total === 0 ? 0 : offset + 1
  const endIdx = Math.min(offset + logs.length, total)

  return (
    <>
      <div className="page-heading compact">
        <div>
          <div className="eyebrow">SECURITY &amp; COMPLIANCE</div>
          <h1>Audit log</h1>
          <p>History of uploads, reviews, edits, deletions, and account changes.</p>
        </div>
        <div className="toolbar-right">
          <button type="button" className="secondary-button" onClick={() => setReloadTick(t => t + 1)}>
            <RefreshCw size={15}/> Refresh
          </button>
          <button type="button" className="secondary-button export-button" onClick={() => void handleExport()}>
            <ArrowDownToLine size={17}/> Export audit CSV
          </button>
        </div>
      </div>

      <section className="panel documents-panel">
        <div className="advanced-filters" style={{ marginTop: 0 }}>
          <label>Action
            <select aria-label="Filter audit action" value={action} onChange={e => { setAction(e.target.value); setOffset(0) }}>
              <option value="">All actions</option>
              {AUDIT_ACTIONS.map(a => <option key={a} value={a}>{a}</option>)}
            </select>
          </label>
          <label>Document ID
            <input placeholder="UUID" value={documentId} onChange={e => { setDocumentId(e.target.value); setOffset(0) }}/>
          </label>
          <label>Actor ID
            <input placeholder="User UUID" value={actorId} onChange={e => { setActorId(e.target.value); setOffset(0) }}/>
          </label>
          <label>Date from
            <input placeholder="YYYY-MM-DD or DD/MM/YYYY" value={dateFrom} onChange={e => { setDateFrom(e.target.value); setOffset(0) }}/>
          </label>
          <label>Date to
            <input placeholder="YYYY-MM-DD or Aug 2025" value={dateTo} onChange={e => { setDateTo(e.target.value); setOffset(0) }}/>
          </label>
          {hasFilters && (
            <div className="advanced-filters-actions">
              <button type="button" className="text-button" onClick={resetFilters}>
                <RotateCcw size={14}/> Clear filters
              </button>
            </div>
          )}
        </div>

        {error && <div className="search-error-banner" role="alert">{error}</div>}

        <div className="table-heading">
          <strong>{loading ? 'Loading audit logs…' : `${total} event${total === 1 ? '' : 's'}`}</strong>
          <span>{total > 0 ? `Showing ${startIdx}–${endIdx}` : '0 shown'}</span>
        </div>

        <div className="table-scroll">
          <table className="doc-table">
            <thead>
              <tr>
                <th>ACTION</th>
                <th>ACTOR</th>
                <th>DETAILS</th>
                <th>SENSITIVITY</th>
                <th>TIMESTAMP</th>
                <th>DOCUMENT</th>
              </tr>
            </thead>
            <tbody>
              {logs.map(log => {
                const isDeletedDoc = log.action === 'DOCUMENT_DELETED'
                const canOpenDoc = Boolean(log.document_id) && !isDeletedDoc
                return (
                  <tr
                    key={log.id}
                    onClick={() => {
                      if (canOpenDoc && log.document_id) onOpenDocumentId(log.document_id)
                      else if (isDeletedDoc) onNotice('This document was permanently deleted; its audit record is preserved.')
                    }}
                    style={{ cursor: log.document_id ? 'pointer' : 'default' }}
                  >
                    <td><span className="table-category">{log.action}</span></td>
                    <td>
                      <span className="table-filename">
                        <strong>{log.actor_label}</strong>
                        {log.actor_id && <small>{log.actor_id.slice(0, 8)}…</small>}
                      </span>
                    </td>
                    <td style={{ maxWidth: 380, whiteSpace: 'normal' }}>{renderDetailSummary(log)}</td>
                    <td>{log.sensitivity_snapshot || '—'}</td>
                    <td className="table-date">{new Date(log.created_at).toLocaleString()}</td>
                    <td>
                      {log.document_id ? (
                        <span>
                          <code>{log.document_id.slice(0, 8)}…</code>
                          {isDeletedDoc && <small style={{ display: 'block', color: '#9b3b2e' }}>Deleted</small>}
                        </span>
                      ) : '—'}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>

        {!loading && !logs.length && (
          <div className="empty-results">
            <Activity size={28}/>
            <strong>No audit events found</strong>
            <p>Try clearing filters or perform an action in the workspace.</p>
          </div>
        )}

        {total > PAGE_SIZE && (
          <div className="pagination-bar">
            <button
              type="button"
              className="secondary-button compact-btn"
              disabled={offset === 0 || loading}
              onClick={() => setOffset(o => Math.max(0, o - PAGE_SIZE))}
            >
              <ChevronLeft size={15}/> Previous
            </button>
            <span>Page {Math.floor(offset / PAGE_SIZE) + 1} of {Math.ceil(total / PAGE_SIZE)}</span>
            <button
              type="button"
              className="secondary-button compact-btn"
              disabled={offset + logs.length >= total || loading}
              onClick={() => setOffset(o => o + PAGE_SIZE)}
            >
              Next <ChevronRight size={15}/>
            </button>
          </div>
        )}
      </section>
    </>
  )
}
