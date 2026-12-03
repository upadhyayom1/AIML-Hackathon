import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowDownToLine,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  FileImage,
  FileSearch,
  FileText,
  Filter,
  MoreHorizontal,
  Plus,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { api, ApiError, triggerBlobDownload, type AuthUser, type DocumentOut, type SearchResponse, type SearchResultItem } from './api'

const PAGE_SIZE = 20

const ALL_CATEGORIES = [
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

const STUDENT_CATEGORIES = ['INTERNSHIP', 'SCHOLARSHIP', 'BT_PROJECT', 'MBA_RECORD']

function formatGroup(group: string) {
  if (group === 'FACULTY') return 'Faculty'
  if (group === 'DEPARTMENT') return 'Department'
  if (group === 'STUDENT') return 'Students'
  return 'Needs review'
}

function toBackendGroup(label: string): string | undefined {
  if (label === 'Faculty') return 'FACULTY'
  if (label === 'Department') return 'DEPARTMENT'
  if (label === 'Students') return 'STUDENT'
  if (label === 'Needs review') return 'UNKNOWN'
  return undefined
}

function formatStatus(status: string) {
  if (status === 'READY') return 'Classified'
  if (status === 'NEEDS_REVIEW') return 'Needs review'
  if (status === 'PROCESSING') return 'Processing'
  return status
}

function formatCategory(category: string) {
  return category.replace(/_/g, ' ').toLowerCase().replace(/\b\w/g, c => c.toUpperCase())
}

function formatDate(raw: string | null) {
  if (!raw) return '—'
  return new Date(raw).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' })
}

function renderHighlightedSnippet(snippet: string) {
  const decoded = snippet.replaceAll('&lt;', '<').replaceAll('&gt;', '>')
  const parts = decoded.split(/(\[\[MATCH\]\].*?\[\[\/MATCH\]\])/g)
  return parts.map((part, idx) => {
    if (part.startsWith('[[MATCH]]') && part.endsWith('[[/MATCH]]')) {
      return <mark key={idx} className="search-match">{part.slice(9, -10)}</mark>
    }
    return <span key={idx}>{part}</span>
  })
}

type NormalizedRow = {
  id: string
  name: string
  category: string
  group: string
  date: string
  type: string
  owner: string
  status: string
  matchedPage: number | null
  snippet: string | null
  score: number | null
  archived: boolean
}

function fromSearchItem(item: SearchResultItem): NormalizedRow {
  const filename = item.original_filename || item.title || 'Untitled document'
  const extMatch = /\.([a-z0-9]+)$/i.exec(filename)
  return {
    id: item.document_id,
    name: filename,
    category: formatCategory(item.category || 'UNKNOWN'),
    group: item.status === 'NEEDS_REVIEW' ? 'Needs review' : formatGroup(item.group || 'UNKNOWN'),
    date: formatDate(item.document_date || item.created_at),
    type: extMatch ? extMatch[1].toUpperCase() : 'PDF',
    owner: item.student_roll || item.reference_number || 'Department archive',
    status: formatStatus(item.status || 'PROCESSING'),
    matchedPage: item.matched_page,
    snippet: item.snippet,
    score: item.score,
    archived: false,
  }
}

function fromDocItem(doc: DocumentOut, fallbackOwner: string): NormalizedRow {
  const filename = doc.active_version?.original_filename || doc.title || 'Untitled document'
  const mime = doc.active_version?.mime_type || ''
  const ext = mime.includes('png') ? 'PNG' : mime.includes('tiff') ? 'TIFF' : mime.includes('jpeg') || mime.includes('jpg') ? 'JPG' : 'PDF'
  const metaOwner = typeof doc.metadata?.author === 'string'
    ? doc.metadata.author
    : typeof doc.metadata?.student_name === 'string'
      ? doc.metadata.student_name
      : doc.student_roll || fallbackOwner
  return {
    id: doc.id,
    name: filename,
    category: formatCategory(doc.category || 'UNKNOWN'),
    group: doc.status === 'NEEDS_REVIEW' ? 'Needs review' : formatGroup(doc.group || 'UNKNOWN'),
    date: formatDate(doc.document_date || doc.created_at),
    type: ext,
    owner: metaOwner,
    status: formatStatus(doc.status || 'PROCESSING'),
    matchedPage: null,
    snippet: null,
    score: null,
    archived: Boolean(doc.archived_at),
  }
}

type DocumentsViewProps = {
  token: string
  user: AuthUser
  initialGroup: string
  dataTick: number
  onOpenUpload?: () => void
  onSelectDocId: (docId: string) => void
  onNotice: (message: string) => void
  selectedAssistantIds?: string[]
  onToggleAssistantDoc?: (docId: string) => void
  onOpenAssistant?: () => void
  onDocumentDeleted?: (docId: string) => void
}

export default function DocumentsView({
  token,
  user,
  initialGroup,
  dataTick,
  onOpenUpload,
  onSelectDocId,
  onNotice,
  selectedAssistantIds,
  onToggleAssistantDoc,
  onOpenAssistant,
  onDocumentDeleted,
}: DocumentsViewProps) {
  const student = user.role === 'STUDENT'
  const isViewer = user.role === 'VIEWER'
  const isFaculty = user.role === 'FACULTY'
  const isAdmin = user.role === 'ADMIN'
  const canUpload = ['ADMIN', 'STAFF', 'FACULTY'].includes(user.role)
  const groupOptions = student
    ? ['Students']
    : isViewer
      ? ['Faculty', 'Department']
      : isFaculty
        ? ['Faculty', 'Department', 'Needs review']
        : ['Faculty', 'Department', 'Students', 'Needs review']

  const [deleteTarget, setDeleteTarget] = useState<NormalizedRow | null>(null)
  const [deleteReason, setDeleteReason] = useState('')
  const [deleting, setDeleting] = useState(false)

  const [query, setQuery] = useState('')
  const [group, setGroup] = useState(initialGroup || 'All groups')
  const [category, setCategory] = useState('')
  const [status, setStatus] = useState('')
  const [sort, setSort] = useState('relevance')
  const [semantic, setSemantic] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)

  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')
  const [roll, setRoll] = useState('')
  const [referenceNumber, setReferenceNumber] = useState('')
  const [filename, setFilename] = useState('')
  const [amountMin, setAmountMin] = useState('')
  const [amountMax, setAmountMax] = useState('')
  const [includeArchived, setIncludeArchived] = useState(false)

  const [offset, setOffset] = useState(0)
  const [rows, setRows] = useState<NormalizedRow[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [searchMeta, setSearchMeta] = useState<Pick<SearchResponse, 'semantic_requested' | 'semantic_used' | 'semantic_fallback' | 'semantic_status' | 'semantic_message'> | null>(null)
  const [error, setError] = useState('')

  const searchInputRef = useRef<HTMLInputElement>(null)
  const seqRef = useRef(0)

  useEffect(() => {
    setGroup(initialGroup || 'All groups')
    setOffset(0)
  }, [initialGroup])

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return
      const tag = (e.target as HTMLElement | null)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
      e.preventDefault()
      searchInputRef.current?.focus()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const activeAdvancedCount = useMemo(() => {
    let count = 0
    if (category) count++
    if (status) count++
    if (dateFrom.trim()) count++
    if (dateTo.trim()) count++
    if (roll.trim()) count++
    if (referenceNumber.trim()) count++
    if (filename.trim()) count++
    if (amountMin.trim()) count++
    if (amountMax.trim()) count++
    if (includeArchived) count++
    return count
  }, [category, status, dateFrom, dateTo, roll, referenceNumber, filename, amountMin, amountMax, includeArchived])

  const effectiveStatus = group === 'Needs review' ? 'NEEDS_REVIEW' : (status || undefined)
  const effectiveGroup = group === 'Needs review' ? undefined : toBackendGroup(group)

  // Use /api/documents when browsing without text/metadata search filters so Overview and Document Vault
  // stay consistent and include PROCESSING/FAILED/archived documents.
  const useArchiveListing = (
    !query.trim()
    && !dateFrom.trim()
    && !dateTo.trim()
    && !amountMin.trim()
    && !amountMax.trim()
    && !referenceNumber.trim()
    && !filename.trim()
    && !semantic
    && (sort === 'relevance' || sort === 'created_desc')
  )

  async function runSearch(seq: number) {
    setLoading(true)
    setError('')
    try {
      if (useArchiveListing) {
        const res = await api.listDocuments(token, {
          category: category || undefined,
          group: effectiveGroup,
          status: effectiveStatus,
          student_roll: roll.trim() || undefined,
          include_archived: isAdmin && includeArchived,
          limit: PAGE_SIZE,
          offset,
        })
        if (seq !== seqRef.current) return
        setRows(res.items.map(d => fromDocItem(d, user.display_name)))
        setTotal(res.total)
        setSearchMeta(null)
      } else {
        const res = await api.search(token, {
          q: query.trim() || undefined,
          category: category || undefined,
          group: effectiveGroup,
          status: effectiveStatus,
          date_from: dateFrom.trim() || undefined,
          date_to: dateTo.trim() || undefined,
          amount_min: amountMin.trim() || undefined,
          amount_max: amountMax.trim() || undefined,
          roll: roll.trim() || undefined,
          filename: filename.trim() || undefined,
          reference_number: referenceNumber.trim() || undefined,
          semantic,
          sort,
          include_archived: isAdmin && includeArchived ? true : undefined,
          limit: PAGE_SIZE,
          offset,
        })
        if (seq !== seqRef.current) return
        setRows(res.items.map(fromSearchItem))
        setTotal(res.total)
        setSearchMeta({
          semantic_requested: res.semantic_requested,
          semantic_used: res.semantic_used,
          semantic_fallback: res.semantic_fallback,
          semantic_status: res.semantic_status,
          semantic_message: res.semantic_message,
        })
      }
    } catch (err) {
      if (seq !== seqRef.current) return
      const msg = err instanceof ApiError ? err.message : 'Search request failed.'
      setError(msg)
      setRows([])
      setTotal(0)
    } finally {
      if (seq === seqRef.current) setLoading(false)
    }
  }

  useEffect(() => {
    const seq = ++seqRef.current
    const delay = query.trim() || filename.trim() || referenceNumber.trim() || roll.trim() ? 220 : 0
    const timer = window.setTimeout(() => { void runSearch(seq) }, delay)
    return () => window.clearTimeout(timer)
  }, [
    token,
    query,
    group,
    category,
    status,
    sort,
    semantic,
    dateFrom,
    dateTo,
    roll,
    referenceNumber,
    filename,
    amountMin,
    amountMax,
    includeArchived,
    offset,
    dataTick,
  ])

  function resetAllFilters() {
    setQuery('')
    setGroup('All groups')
    setCategory('')
    setStatus('')
    setSort('relevance')
    setSemantic(false)
    setDateFrom('')
    setDateTo('')
    setRoll('')
    setReferenceNumber('')
    setFilename('')
    setAmountMin('')
    setAmountMax('')
    setIncludeArchived(false)
    setOffset(0)
  }

  async function handleExportCsv() {
    try {
      const { blob, filename: dlName } = await api.exportSearchCsv(token, {
        q: query.trim() || undefined,
        category: category || undefined,
        group: effectiveGroup,
        status: effectiveStatus,
        date_from: dateFrom.trim() || undefined,
        date_to: dateTo.trim() || undefined,
        amount_min: amountMin.trim() || undefined,
        amount_max: amountMax.trim() || undefined,
        roll: roll.trim() || undefined,
        filename: filename.trim() || undefined,
        reference_number: referenceNumber.trim() || undefined,
        semantic: semantic || undefined,
        sort,
        include_archived: isAdmin && includeArchived ? true : undefined,
      })
      triggerBlobDownload(blob, dlName || 'campusvault-search.csv')
    } catch (err) {
      onNotice(err instanceof ApiError ? err.message : 'Export failed.')
    }
  }

  const startIdx = total === 0 ? 0 : offset + 1
  const endIdx = Math.min(offset + rows.length, total)
  const hasQuery = Boolean(query.trim())

  const modeLabel = useArchiveListing
    ? (status === 'PROCESSING' || status === 'FAILED' ? 'Processing queue' : '')
    : searchMeta?.semantic_used
      ? 'Semantic search'
      : hasQuery
        ? 'Search results'
        : ''

  return (
    <>
      <div className="page-heading compact">
        <div>
          <div className="eyebrow">DOCUMENT ARCHIVE</div>
          <h1>Documents</h1>
          <p>Search documents by content, metadata, dates, or roll number.</p>
        </div>
        {canUpload && onOpenUpload && (
          <button className="primary-button" onClick={onOpenUpload}><Plus size={18} /> Upload documents</button>
        )}
      </div>

      {student && !user.identity_verified && (
        <div className="search-error-banner" role="status" style={{ marginBottom: 16 }}>
          Identity verification required: an administrator must verify your roll number ({user.roll_number || 'unassigned'}) in User Management before real records or CSV exports become available.
        </div>
      )}

      <section className="panel documents-panel">
        <div className="documents-toolbar">
          <div className="search-box wide-search">
            <Search size={19} />
            <input
              ref={searchInputRef}
              aria-label="Search documents"
              placeholder="Search text, title, roll no, ref #, or date (14/08/2025, Aug 2025)..."
              value={query}
              onChange={e => { setQuery(e.target.value); setOffset(0) }}
              onKeyDown={e => {
                if (e.key === 'Enter') {
                  const seq = ++seqRef.current
                  void runSearch(seq)
                }
              }}
            />
            {query ? (
              <button aria-label="Clear search" onClick={() => { setQuery(''); setOffset(0) }}><X size={16} /></button>
            ) : (
              <kbd className="search-kbd" title="Press / to focus">/</kbd>
            )}
          </div>

          <div className="toolbar-right">
            <label className="checkbox-inline semantic-pill" title="Search by meaning and related concepts">
              <input type="checkbox" checked={semantic} onChange={e => { setSemantic(e.target.checked); setOffset(0) }} />
              <Sparkles size={14} />
              <span>Semantic search</span>
            </label>

            <label className="select-wrap">
              <SlidersHorizontal size={16} />
              <select aria-label="Filter group" value={group} onChange={e => { setGroup(e.target.value); setOffset(0) }}>
                <option>All groups</option>
                {groupOptions.map(g => <option key={g}>{g}</option>)}
              </select>
              <ChevronDown size={15} />
            </label>

            <label className="select-wrap">
              <select aria-label="Sort results" value={sort} onChange={e => { setSort(e.target.value); setOffset(0) }}>
                <option value="relevance">Sort: Relevance</option>
                <option value="date_desc">Doc date: Newest</option>
                <option value="date_asc">Doc date: Oldest</option>
                <option value="created_desc">Recently uploaded</option>
              </select>
              <ChevronDown size={15} />
            </label>

            <button
              type="button"
              className={`secondary-button filter-toggle ${showAdvanced || activeAdvancedCount > 0 ? 'active' : ''}`}
              onClick={() => setShowAdvanced(v => !v)}
            >
              <Filter size={15} /> Filters{activeAdvancedCount > 0 ? ` (${activeAdvancedCount})` : ''}
            </button>

            <button className="secondary-button export-button" onClick={() => void handleExportCsv()}>
              <ArrowDownToLine size={17} /> Export CSV
            </button>

            {onOpenAssistant && (
              <button type="button" className="primary-button" onClick={onOpenAssistant}>
                <Sparkles size={16} /> Ask AI{selectedAssistantIds?.length ? ` (${selectedAssistantIds.length})` : ''}
              </button>
            )}
          </div>
        </div>

        {showAdvanced && (
          <div className="advanced-filters">
            <label>Category
              <select value={category} onChange={e => { setCategory(e.target.value); setOffset(0) }}>
                <option value="">All categories</option>
                {(student ? STUDENT_CATEGORIES : ALL_CATEGORIES).map(c => <option key={c} value={c}>{formatCategory(c)}</option>)}
              </select>
            </label>
            <label>Status
              <select value={status} onChange={e => { setStatus(e.target.value); setOffset(0) }}>
                <option value="">All active</option>
                <option value="READY">Classified</option>
                <option value="NEEDS_REVIEW">Needs review</option>
                <option value="PROCESSING">Processing</option>
                <option value="FAILED">Failed</option>
              </select>
            </label>
            <label>Date from
              <input placeholder="YYYY-MM-DD or DD/MM/YYYY" value={dateFrom} onChange={e => { setDateFrom(e.target.value); setOffset(0) }} />
            </label>
            <label>Date to
              <input placeholder="YYYY-MM-DD or Aug 2025" value={dateTo} onChange={e => { setDateTo(e.target.value); setOffset(0) }} />
            </label>
            {!student && (
              <label>Student roll
                <input placeholder="e.g. 22BTCS088" value={roll} onChange={e => { setRoll(e.target.value); setOffset(0) }} />
              </label>
            )}
            <label>Reference #
              <input placeholder="e.g. REF-2025" value={referenceNumber} onChange={e => { setReferenceNumber(e.target.value); setOffset(0) }} />
            </label>
            <label>Filename
              <input placeholder="e.g. grant.pdf" value={filename} onChange={e => { setFilename(e.target.value); setOffset(0) }} />
            </label>
            {!student && (
              <>
                <label>Min amount
                  <input type="number" step="any" placeholder="0" value={amountMin} onChange={e => { setAmountMin(e.target.value); setOffset(0) }} />
                </label>
                <label>Max amount
                  <input type="number" step="any" placeholder="Any" value={amountMax} onChange={e => { setAmountMax(e.target.value); setOffset(0) }} />
                </label>
              </>
            )}
            <div className="advanced-filters-actions">
              {isAdmin && (
                <label className="checkbox-inline">
                  <input type="checkbox" checked={includeArchived} onChange={e => { setIncludeArchived(e.target.checked); setOffset(0) }} />
                  <span>Include archived</span>
                </label>
              )}
              {(hasQuery || group !== 'All groups' || activeAdvancedCount > 0 || semantic) && (
                <button type="button" className="text-button" onClick={resetAllFilters}>
                  <RotateCcw size={14} /> Clear all filters
                </button>
              )}
            </div>
          </div>
        )}

        {searchMeta?.semantic_fallback && searchMeta.semantic_message && (
          <div className="preview-note" style={{ marginTop: 14, marginBottom: 0 }}>
            <Sparkles size={16} />
            <span>{searchMeta.semantic_message}</span>
          </div>
        )}

        {error && (
          <div className="search-error-banner" role="alert">{error}</div>
        )}

        <div className="table-heading">
          <strong>{loading ? 'Searching…' : `${total} document${total === 1 ? '' : 's'}`}</strong>
          <span>{modeLabel ? `${modeLabel} · ` : ''}{total > 0 ? `Showing ${startIdx}–${endIdx}` : '0 shown'}</span>
        </div>

        {isAdmin && deleteTarget && (
          <div
            className="drawer-form-card danger-zone"
            role="alertdialog"
            aria-label="Confirm permanent document deletion"
            style={{ marginBottom: 14, padding: 14, borderRadius: 12, border: '1px solid rgba(220, 38, 38, 0.35)', background: 'rgba(220, 38, 38, 0.06)' }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
              <div>
                <strong style={{ color: '#b91c1c' }}>Permanently delete “{deleteTarget.name}”?</strong>
                <p style={{ margin: '4px 0 0', fontSize: 13 }}>
                  This removes the PDF file, all versions, OCR pages, embeddings, and graph links from the database while keeping a <code>DOCUMENT_DELETED</code> audit record.
                </p>
              </div>
              <button
                type="button"
                className="icon-button"
                aria-label="Cancel deletion"
                disabled={deleting}
                onClick={() => { setDeleteTarget(null); setDeleteReason('') }}
              >
                <X size={16} />
              </button>
            </div>
            <div style={{ display: 'flex', gap: 10, marginTop: 10, flexWrap: 'wrap', alignItems: 'center' }}>
              <input
                type="text"
                value={deleteReason}
                onChange={e => setDeleteReason(e.target.value)}
                placeholder="Deletion reason (required for audit log)"
                disabled={deleting}
                style={{ flex: '1 1 260px', minWidth: 200 }}
              />
              <button
                type="button"
                className="danger-button compact-btn"
                disabled={deleting || !deleteReason.trim()}
                onClick={async () => {
                  if (!deleteTarget || !deleteReason.trim()) return
                  setDeleting(true)
                  try {
                    await api.deleteDocument(token, deleteTarget.id, deleteReason.trim())
                    onNotice(`Permanently deleted “${deleteTarget.name}” from database and storage.`)
                    const deletedId = deleteTarget.id
                    setDeleteTarget(null)
                    setDeleteReason('')
                    onDocumentDeleted?.(deletedId)
                  } catch (err) {
                    onNotice(err instanceof ApiError ? err.message : 'Permanent deletion failed.')
                  } finally {
                    setDeleting(false)
                  }
                }}
              >
                <Trash2 size={14} /> {deleting ? 'Deleting…' : 'Confirm permanent delete'}
              </button>
              <button
                type="button"
                className="secondary-button compact-btn"
                disabled={deleting}
                onClick={() => { setDeleteTarget(null); setDeleteReason('') }}
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        <div className="table-scroll" tabIndex={0} role="region" aria-label="Documents table">
          <table className="doc-table">
            <thead>
              <tr>
                {onToggleAssistantDoc && <th className="table-check-col" aria-label="Select for AI" />}
                <th>DOCUMENT</th>
                <th>CATEGORY</th>
                <th>DATE ADDED</th>
                <th>STATUS</th>
                <th className="table-actions-col" aria-label="Open" />
              </tr>
            </thead>
            <tbody>
              {rows.map(item => (
                <tr key={item.id} onClick={() => onSelectDocId(item.id)} tabIndex={0} onKeyDown={e => { if (e.key === 'Enter') onSelectDocId(item.id) }}>
                  {onToggleAssistantDoc && (
                    <td className="table-check-cell" onClick={e => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        aria-label={`Select ${item.name} for AI assistant`}
                        checked={Boolean(selectedAssistantIds?.includes(item.id))}
                        onChange={() => onToggleAssistantDoc(item.id)}
                      />
                    </td>
                  )}
                  <td>
                    <div className="table-doc-cell">
                      <span className="table-file-icon">{item.type === 'PNG' || item.type === 'TIFF' ? <FileImage size={19} /> : <FileText size={19} />}</span>
                      <div className="table-filename">
                        <div className="table-title-row">
                          <strong title={item.name}>
                            {item.name}
                            {item.archived ? ' (Archived)' : ''}
                          </strong>
                          {item.matchedPage ? <span className="page-hit-badge">Page {item.matchedPage}</span> : null}
                        </div>
                        <small>{item.type} · {item.owner}</small>
                        {item.snippet && (
                          <div className="search-snippet">{renderHighlightedSnippet(item.snippet)}</div>
                        )}
                      </div>
                    </div>
                  </td>
                  <td><span className="table-category">{item.category}</span></td>
                  <td className="table-date">{item.date}</td>
                  <td><span className={`table-status ${item.status === 'Classified' ? 'classified' : 'review'}`}><span/>{item.status}</span></td>
                  <td className="table-actions-cell" onClick={e => e.stopPropagation()}>
                    <div className="table-actions">
                      {isAdmin && (
                        <button
                          type="button"
                          className="icon-button danger-icon-btn"
                          aria-label={`Delete ${item.name}`}
                          title="Permanently delete PDF (Admin only)"
                          onClick={() => { setDeleteTarget(item); setDeleteReason('') }}
                        >
                          <Trash2 size={16} />
                        </button>
                      )}
                      <button
                        type="button"
                        className="icon-button"
                        aria-label={`Open ${item.name}`}
                        onClick={() => onSelectDocId(item.id)}
                      >
                        <MoreHorizontal size={19}/>
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {!loading && !rows.length && (
          <div className="empty-results">
            <FileSearch size={28} />
            <strong>No matching documents</strong>
            <p>Try another keyword, enable semantic search, or clear active filters.</p>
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
              <ChevronLeft size={15} /> Previous
            </button>
            <span>Page {Math.floor(offset / PAGE_SIZE) + 1} of {Math.ceil(total / PAGE_SIZE)}</span>
            <button
              type="button"
              className="secondary-button compact-btn"
              disabled={offset + rows.length >= total || loading}
              onClick={() => setOffset(o => o + PAGE_SIZE)}
            >
              Next <ChevronRight size={15} />
            </button>
          </div>
        )}
      </section>
    </>
  )
}
