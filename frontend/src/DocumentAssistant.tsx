import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Bot,
  Check,
  Copy,
  FileText,
  GitBranch,
  Layers,
  Loader2,
  Minimize2,
  RotateCcw,
  Search,
  Send,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import {
  api,
  ApiError,
  type AssistantCitation,
  type AssistantDocumentRef,
  type AssistantStructuredComparison,
  type AssistantStructuredExtraction,
  type AssistantStructuredSummary,
  type AssistantToolStep,
  type AuthUser,
  type DocumentOut,
} from './api'
import MarkdownRenderer from './MarkdownRenderer'
import './assistant.css'

export const MAX_ASSISTANT_DOCS = 10
const MAX_VISIBLE_CHIPS = 2

const ACTIVITY_STEPS = [
  'Reading selected PDFs…',
  'Searching document evidence…',
  'Checking extracted metadata & graph links…',
  'Preparing answer…',
]

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function docDisplayName(doc: DocumentOut | undefined, fallbackId: string): string {
  if (!doc) return `PDF ${fallbackId.slice(0, 8)}`
  const fname = (doc.active_version?.original_filename || '').trim()
  const title = (doc.title || '').trim()
  if (title && !UUID_RE.test(title)) return title
  if (fname) return fname
  return `PDF ${fallbackId.slice(0, 8)}`
}

function docShortFilename(doc: DocumentOut | undefined, fallbackId: string): string {
  if (!doc) return `${fallbackId.slice(0, 8)}.pdf`
  return (doc.active_version?.original_filename || '').trim() || docDisplayName(doc, fallbackId)
}

function sameDocSet(a: string[] | undefined, b: string[]): boolean {
  if (!a || a.length !== b.length) return false
  const setA = new Set(a)
  return b.every(id => setA.has(id))
}

export type ChatMessageItem = {
  id: string
  role: 'user' | 'assistant'
  content: string
  intent?: string
  answerType?: string
  verificationStatus?: string
  insufficientEvidence?: boolean
  citations?: AssistantCitation[]
  toolTrace?: AssistantToolStep[]
  scopedDocuments?: AssistantDocumentRef[]
  scopedDocIds?: string[]
  structured?: AssistantStructuredComparison | AssistantStructuredSummary | AssistantStructuredExtraction | Record<string, unknown> | null
  limitations?: string[]
  provider?: string
  error?: boolean
  retryQuestion?: string
}

type DocumentAssistantProps = {
  token: string
  user: AuthUser
  availableDocs: DocumentOut[]
  selectedDocIds: string[]
  onChangeSelectedDocIds: (ids: string[]) => void
  open: boolean
  minimized: boolean
  onSetOpen: (open: boolean) => void
  onSetMinimized: (minimized: boolean) => void
  includeConnected: boolean
  onChangeIncludeConnected: (val: boolean) => void
  messages: ChatMessageItem[]
  onChangeMessages: (updater: (prev: ChatMessageItem[]) => ChatMessageItem[]) => void
  onOpenCitation: (citation: AssistantCitation) => void
  onNotice?: (msg: string) => void
}

export default function DocumentAssistant({
  token,
  user,
  availableDocs,
  selectedDocIds,
  onChangeSelectedDocIds,
  open,
  minimized,
  onSetOpen,
  onSetMinimized,
  includeConnected,
  onChangeIncludeConnected,
  messages,
  onChangeMessages,
  onOpenCitation,
  onNotice,
}: DocumentAssistantProps) {
  const [selectorOpen, setSelectorOpen] = useState(false)
  const [docSearch, setDocSearch] = useState('')
  const [catFilter, setCatFilter] = useState('ALL')
  const [groupFilter, setGroupFilter] = useState('ALL')
  const [dateFilter, setDateFilter] = useState('')
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [activityIdx, setActivityIdx] = useState(0)
  const [copiedId, setCopiedId] = useState<string | null>(null)
  const messagesEndRef = useRef<HTMLDivElement>(null)

  const docsById = useMemo(
    () => new Map(availableDocs.map(d => [d.id, d])),
    [availableDocs],
  )

  const categories = useMemo(
    () => Array.from(new Set(availableDocs.map(d => d.category))).sort(),
    [availableDocs],
  )

  const filteredDocs = useMemo(() => {
    const q = docSearch.trim().toLowerCase()
    return availableDocs.filter(d => {
      if (catFilter !== 'ALL' && d.category !== catFilter) return false
      if (groupFilter !== 'ALL' && d.group !== groupFilter) return false
      if (dateFilter && !(d.document_date || '').includes(dateFilter.trim())) return false
      if (!q) return true
      const fname = (d.active_version?.original_filename || '').toLowerCase()
      return (
        d.title.toLowerCase().includes(q)
        || fname.includes(q)
        || d.id.toLowerCase().includes(q)
      )
    })
  }, [availableDocs, docSearch, catFilter, groupFilter, dateFilter])

  const contextTrustLabel = useMemo(() => {
    if (user.role === 'STUDENT') return 'Student RBAC'
    if (selectedDocIds.length === 0) return 'Source-backed'
    const selectedDocs = selectedDocIds.map(id => docsById.get(id)).filter((d): d is DocumentOut => Boolean(d))
    if (selectedDocs.some(d => d.status === 'NEEDS_REVIEW' || d.category === 'UNKNOWN')) {
      return 'Needs verification'
    }
    if (selectedDocs.length > 0 && selectedDocs.every(d => d.status === 'READY')) {
      return 'Source-backed · Ready'
    }
    return 'AI-extracted evidence'
  }, [user.role, selectedDocIds, docsById])

  useEffect(() => {
    if (!busy) {
      setActivityIdx(0)
      return
    }
    const timer = window.setInterval(() => {
      setActivityIdx(i => (i + 1) % ACTIVITY_STEPS.length)
    }, 1600)
    return () => window.clearInterval(timer)
  }, [busy])

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length, busy])

  function toggleDoc(id: string) {
    if (selectedDocIds.includes(id)) {
      onChangeSelectedDocIds(selectedDocIds.filter(x => x !== id))
      return
    }
    if (selectedDocIds.length >= MAX_ASSISTANT_DOCS) {
      onNotice?.(`Maximum ${MAX_ASSISTANT_DOCS} documents can be selected per query.`)
      return
    }
    onChangeSelectedDocIds([...selectedDocIds, id])
  }

  async function submitQuestion(text: string) {
    const q = text.trim()
    if (!q || busy) return
    if (!selectedDocIds.length) {
      onNotice?.('Select at least one document before asking a question.')
      setSelectorOpen(true)
      return
    }

    const activeSnapshot = [...selectedDocIds]
    const userMsg: ChatMessageItem = {
      id: `u-${Date.now()}`,
      role: 'user',
      content: q,
      scopedDocIds: activeSnapshot,
    }
    // Only send history turns from the exact same selected document set
    const historyPayload = messages
      .filter(m => !m.error && sameDocSet(m.scopedDocIds, activeSnapshot))
      .slice(-8)
      .map(m => ({ role: m.role, content: m.content, document_ids: activeSnapshot }))

    onChangeMessages(prev => [...prev, userMsg])
    setInput('')
    setBusy(true)

    try {
      const res = await api.queryAssistant(token, {
        question: q,
        document_ids: activeSnapshot,
        include_connected_documents: includeConnected,
        history: historyPayload,
      })
      const assistantMsg: ChatMessageItem = {
        id: `a-${Date.now()}`,
        role: 'assistant',
        content: res.answer,
        intent: res.intent,
        answerType: res.answer_type,
        verificationStatus: res.verification_status,
        insufficientEvidence: res.insufficient_evidence,
        citations: res.citations,
        scopedDocuments: res.scoped_documents,
        scopedDocIds: activeSnapshot,
        structured: res.structured,
        limitations: res.limitations,
        provider: res.provider,
      }
      onChangeMessages(prev => [...prev, assistantMsg])
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Unable to query document assistant.'
      onChangeMessages(prev => [
        ...prev,
        {
          id: `e-${Date.now()}`,
          role: 'assistant',
          content: msg,
          scopedDocIds: activeSnapshot,
          error: true,
          retryQuestion: q,
        },
      ])
    } finally {
      setBusy(false)
    }
  }

  function handleCopy(msgId: string, text: string) {
    navigator.clipboard?.writeText(text).then(() => {
      setCopiedId(msgId)
      setTimeout(() => setCopiedId(prev => (prev === msgId ? null : prev)), 1500)
    }).catch(() => undefined)
  }

  const visibleChips = selectedDocIds.slice(0, MAX_VISIBLE_CHIPS)
  const hiddenChipCount = Math.max(0, selectedDocIds.length - MAX_VISIBLE_CHIPS)

  return (
    <>
      <button
        type="button"
        className={`assistant-fab ${open && !minimized ? 'is-open' : ''}`}
        aria-label="Open CampusVault AI Assistant"
        title="Ask CampusVault AI about selected documents"
        onClick={() => {
          if (open && !minimized) {
            onSetMinimized(true)
          } else {
            onSetOpen(true)
            onSetMinimized(false)
          }
        }}
      >
        <Sparkles size={20} />
        {selectedDocIds.length > 0 && <span className="assistant-fab-badge">{selectedDocIds.length}</span>}
      </button>

      {open && !minimized && (
        <aside className="assistant-drawer" aria-label="CampusVault AI Document Assistant">
          <header className="assistant-header">
            <div className="assistant-title-wrap">
              <span className="assistant-avatar"><Bot size={18} /></span>
              <div>
                <div className="assistant-title-row">
                  <h2>CampusVault AI</h2>
                  <span className="assistant-trust-pill">{contextTrustLabel}</span>
                </div>
                <small>
                  Document Research Assistant · {selectedDocIds.length} selected
                </small>
              </div>
            </div>
            <div className="assistant-header-actions">
              <button
                type="button"
                className="assistant-icon-btn"
                title="Clear conversation"
                aria-label="Clear conversation"
                onClick={() => onChangeMessages(() => [])}
              >
                <Trash2 size={15} />
              </button>
              <button
                type="button"
                className="assistant-icon-btn"
                title="Minimize assistant"
                aria-label="Minimize assistant"
                onClick={() => onSetMinimized(true)}
              >
                <Minimize2 size={15} />
              </button>
              <button
                type="button"
                className="assistant-icon-btn"
                title="Close assistant"
                aria-label="Close assistant"
                onClick={() => onSetOpen(false)}
              >
                <X size={16} />
              </button>
            </div>
          </header>

          {/* Compact collapsible context summary bar */}
          <section className="assistant-context-bar" aria-label="Selected PDF context">
            <div className="assistant-context-summary">
              <span className="assistant-context-count">
                <Layers size={13} />
                {selectedDocIds.length === 0
                  ? 'No PDFs selected'
                  : `${selectedDocIds.length} selected document${selectedDocIds.length === 1 ? '' : 's'}`}
              </span>
              <div className="assistant-context-actions">
                {selectedDocIds.length > 0 && (
                  <button
                    type="button"
                    className="assistant-clear-btn"
                    onClick={() => onChangeSelectedDocIds([])}
                  >
                    Clear
                  </button>
                )}
                <button
                  type="button"
                  className="assistant-manage-btn"
                  onClick={() => setSelectorOpen(true)}
                >
                  <SlidersHorizontal size={12} />
                  Manage Context
                </button>
              </div>
            </div>

            {selectedDocIds.length > 0 && (
              <div className="assistant-chip-row">
                {visibleChips.map(id => {
                  const d = docsById.get(id)
                  const label = docShortFilename(d, id)
                  return (
                    <span key={id} className="assistant-chip" title={label}>
                      <FileText size={12} />
                      <span>{label}</span>
                      <button
                        type="button"
                        aria-label={`Remove ${label}`}
                        onClick={() => toggleDoc(id)}
                      >
                        <X size={12} />
                      </button>
                    </span>
                  )
                })}
                {hiddenChipCount > 0 && (
                  <button
                    type="button"
                    className="assistant-more-chip"
                    onClick={() => setSelectorOpen(true)}
                  >
                    +{hiddenChipCount} more
                  </button>
                )}
              </div>
            )}
          </section>

          {/* Main scrollable chat area */}
          <div className="assistant-messages">
            {messages.length === 0 ? (
              <div className="assistant-empty">
                <Sparkles size={22} />
                <strong>Ask about your selected PDFs</strong>
                <p>
                  Answers are strictly scoped to the selected documents above using OCR text, extracted metadata, and graph evidence.
                </p>
                <div className="assistant-prompts">
                  {[
                    'Summarize the selected document(s)',
                    'Compare dates, amounts, and references',
                    'What faculty, project, or grant connections exist?',
                  ].map(prompt => (
                    <button
                      key={prompt}
                      type="button"
                      className="assistant-prompt-pill"
                      onClick={() => void submitQuestion(prompt)}
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map(msg => (
                <div key={msg.id} className={`assistant-msg is-${msg.role} ${msg.error ? 'is-error' : ''}`}>
                  <div className="assistant-msg-head">
                    <span>{msg.role === 'user' ? 'You' : 'CampusVault AI'}</span>
                    <div className="assistant-msg-meta">
                      {msg.role === 'assistant' && !msg.error && msg.verificationStatus === 'needs_verification' && (
                        <span className="assistant-status-tag is-warn">Needs verification</span>
                      )}
                      {msg.role === 'assistant' && !msg.error && (
                        <button
                          type="button"
                          className="assistant-copy-btn"
                          title="Copy answer"
                          onClick={() => handleCopy(msg.id, msg.content)}
                        >
                          {copiedId === msg.id ? <Check size={12} /> : <Copy size={12} />}
                        </button>
                      )}
                    </div>
                  </div>

                  {msg.role === 'user' ? (
                    <div className="assistant-user-text">{msg.content}</div>
                  ) : (
                    <AssistantStructuredBody
                      msg={msg}
                      onOpenCitation={onOpenCitation}
                    />
                  )}

                  {msg.scopedDocuments && msg.scopedDocuments.some(d => d.source === 'graph_connected') && (
                    <div className="assistant-scope-note">
                      <GitBranch size={12} />
                      <span>
                        Included via graph:{' '}
                        {msg.scopedDocuments
                          .filter(d => d.source === 'graph_connected')
                          .map(d => d.filename)
                          .join(', ')}
                      </span>
                    </div>
                  )}

                  {msg.limitations && msg.limitations.length > 0 && !msg.error && (
                    <div className="assistant-limitation-note">
                      <AlertTriangle size={12} />
                      <span>{msg.limitations[0]}</span>
                    </div>
                  )}

                  {msg.citations && msg.citations.length > 0 && (
                    <div className="assistant-citations">
                      <strong>Sources ({msg.citations.length})</strong>
                      <div className="assistant-cite-list">
                        {msg.citations.map((cite, idx) => (
                          <button
                            key={`${cite.document_id}:${cite.page_number}:${idx}`}
                            type="button"
                            className="assistant-cite-card"
                            onClick={() => onOpenCitation(cite)}
                          >
                            <div className="assistant-cite-top">
                              <span className="assistant-cite-file">
                                <FileText size={13} />
                                <strong>{cite.filename}</strong>
                                <span className="assistant-cite-id">#{cite.document_id.slice(0, 6)}</span>
                              </span>
                              <span className="assistant-cite-page">Page {cite.page_number}</span>
                            </div>
                            <small>{cite.excerpt}</small>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {msg.error && msg.retryQuestion && (
                    <button
                      type="button"
                      className="assistant-retry-btn"
                      onClick={() => void submitQuestion(msg.retryQuestion!)}
                    >
                      <RotateCcw size={13} /> Retry
                    </button>
                  )}
                </div>
              ))
            )}

            {busy && (
              <div className="assistant-thinking" role="status" aria-live="polite">
                <Loader2 size={15} className="spin" />
                <span>{ACTIVITY_STEPS[activityIdx]}</span>
              </div>
            )}
            <div ref={messagesEndRef} />
          </div>

          {/* Sticky bottom input */}
          <form
            className="assistant-input-bar"
            onSubmit={e => {
              e.preventDefault()
              void submitQuestion(input)
            }}
          >
            <input
              aria-label="Ask a question about selected documents"
              placeholder={selectedDocIds.length ? 'Ask about these PDFs…' : 'Select a PDF in Manage Context first…'}
              value={input}
              disabled={busy}
              onChange={e => setInput(e.target.value)}
            />
            <button type="submit" disabled={busy || !input.trim()} aria-label="Send question">
              <Send size={16} />
            </button>
          </form>

          {/* Dedicated Manage Context modal overlay */}
          {selectorOpen && (
            <div className="assistant-modal-backdrop" role="dialog" aria-modal="true" aria-label="Manage document context">
              <div className="assistant-modal">
                <header className="assistant-modal-head">
                  <div>
                    <h3>Manage Context ({selectedDocIds.length}/{MAX_ASSISTANT_DOCS})</h3>
                    <small>Only checked PDFs are searched for answers.</small>
                  </div>
                  <button
                    type="button"
                    className="assistant-icon-btn"
                    aria-label="Close context selector"
                    onClick={() => setSelectorOpen(false)}
                  >
                    <X size={16} />
                  </button>
                </header>

                {selectedDocIds.length > 0 && (
                  <div className="assistant-modal-chips">
                    {selectedDocIds.map(id => {
                      const d = docsById.get(id)
                      const label = docShortFilename(d, id)
                      return (
                        <span key={id} className="assistant-chip">
                          <FileText size={12} />
                          <span>{label}</span>
                          <button type="button" aria-label={`Remove ${label}`} onClick={() => toggleDoc(id)}>
                            <X size={12} />
                          </button>
                        </span>
                      )
                    })}
                    <button
                      type="button"
                      className="assistant-clear-btn"
                      onClick={() => onChangeSelectedDocIds([])}
                    >
                      Clear all
                    </button>
                  </div>
                )}

                <label className="assistant-graph-toggle">
                  <input
                    type="checkbox"
                    checked={includeConnected}
                    onChange={e => onChangeIncludeConnected(e.target.checked)}
                  />
                  <GitBranch size={13} />
                  <span>Include connected graph documents (off by default)</span>
                </label>

                <div className="assistant-search-row">
                  <Search size={14} />
                  <input
                    aria-label="Filter assistant documents"
                    placeholder="Search filename, title, or ID…"
                    value={docSearch}
                    onChange={e => setDocSearch(e.target.value)}
                  />
                </div>

                <div className="assistant-filter-row">
                  <select aria-label="Filter category" value={catFilter} onChange={e => setCatFilter(e.target.value)}>
                    <option value="ALL">All categories</option>
                    {categories.map(c => <option key={c} value={c}>{c}</option>)}
                  </select>
                  <select aria-label="Filter department group" value={groupFilter} onChange={e => setGroupFilter(e.target.value)}>
                    <option value="ALL">All groups</option>
                    <option value="FACULTY">Faculty</option>
                    <option value="DEPARTMENT">Department</option>
                    <option value="STUDENT">Student</option>
                  </select>
                  <input
                    aria-label="Filter date"
                    placeholder="YYYY-MM"
                    value={dateFilter}
                    onChange={e => setDateFilter(e.target.value)}
                  />
                </div>

                <div className="assistant-doc-list">
                  {filteredDocs.length === 0 ? (
                    <div className="assistant-doc-empty">No accessible documents match.</div>
                  ) : filteredDocs.slice(0, 50).map(doc => {
                    const checked = selectedDocIds.includes(doc.id)
                    const displayTitle = docDisplayName(doc, doc.id)
                    const fname = docShortFilename(doc, doc.id)
                    return (
                      <label key={doc.id} className={`assistant-doc-item ${checked ? 'is-selected' : ''}`}>
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleDoc(doc.id)}
                        />
                        <div className="assistant-doc-meta">
                          <strong title={displayTitle}>{displayTitle}</strong>
                          <small>
                            {fname !== displayTitle ? `${fname} · ` : ''}
                            #{doc.id.slice(0, 6)}
                            <span className="assistant-badge">{doc.category}</span>
                            {user.role === 'ADMIN' && <span className="assistant-badge sens">{doc.sensitivity}</span>}
                            <span className="assistant-badge">{doc.status}</span>
                          </small>
                        </div>
                      </label>
                    )
                  })}
                </div>

                <footer className="assistant-modal-foot">
                  <button type="button" className="assistant-done-btn" onClick={() => setSelectorOpen(false)}>
                    Done ({selectedDocIds.length} selected)
                  </button>
                </footer>
              </div>
            </div>
          )}
        </aside>
      )}
    </>
  )
}

function AssistantStructuredBody({
  msg,
  onOpenCitation,
}: {
  msg: ChatMessageItem
  onOpenCitation: (cite: AssistantCitation) => void
}) {
  const s = msg.structured as Record<string, unknown> | null | undefined

  if (msg.answerType === 'comparison' && s && Array.isArray(s.documents) && Array.isArray(s.fields)) {
    const comp = s as AssistantStructuredComparison
    return (
      <div className="assistant-structured">
        <div className="assistant-comp-head">Document Comparison</div>
        <div className="assistant-comp-table-wrap">
          <table className="assistant-comp-table">
            <thead>
              <tr>
                <th>Field</th>
                {comp.documents.map(d => (
                  <th key={d.document_id} title={d.filename}>{d.filename}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {comp.fields.map(row => (
                <tr key={row.name} className={row.has_conflict ? 'has-conflict' : ''}>
                  <td>
                    <span>{row.name}</span>
                    {row.has_conflict && <span className="assistant-conflict-pill">Differs</span>}
                  </td>
                  {row.values.map(cell => (
                    <td key={cell.document_id}>
                      {cell.value ? (
                        <div className="assistant-comp-val">
                          <span>{cell.value}</span>
                          {cell.citations?.[0] && (
                            <button
                              type="button"
                              className="assistant-inline-cite"
                              onClick={() =>
                                onOpenCitation({
                                  document_id: cell.citations![0].document_id,
                                  filename: cell.citations![0].filename,
                                  title: cell.citations![0].filename,
                                  page_number: cell.citations![0].page_number,
                                  excerpt: cell.citations![0].excerpt,
                                  source_type: 'metadata',
                                })
                              }
                            >
                              p.{cell.citations[0].page_number}
                            </button>
                          )}
                        </div>
                      ) : (
                        <span className="assistant-missing-val">Not found</span>
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {/* Mobile responsive comparison cards */}
        <div className="assistant-comp-cards">
          {comp.fields.map(row => (
            <div key={row.name} className="assistant-comp-card">
              <div className="assistant-comp-card-title">
                <strong>{row.name}</strong>
                {row.has_conflict && <span className="assistant-conflict-pill">Differs</span>}
              </div>
              {row.values.map(cell => {
                const docCol = comp.documents.find(d => d.document_id === cell.document_id)
                return (
                  <div key={cell.document_id} className="assistant-comp-card-row">
                    <small>{docCol?.filename || cell.document_id.slice(0, 6)}</small>
                    <span>{cell.value || <em className="assistant-missing-val">Not found</em>}</span>
                  </div>
                )
              })}
            </div>
          ))}
        </div>
      </div>
    )
  }

  if (msg.answerType === 'summary' && s && Array.isArray(s.documents) && s.documents.length > 0) {
    const sum = s as AssistantStructuredSummary
    return (
      <div className="assistant-structured">
        {sum.documents.map(doc => (
          <div key={doc.document_id} className="assistant-summary-card">
            <div className="assistant-summary-head">
              <strong>{doc.title && !UUID_RE.test(doc.title) ? doc.title : doc.filename}</strong>
              <span className="assistant-badge">{doc.category}</span>
            </div>
            {doc.overview && <p className="assistant-summary-overview">{doc.overview}</p>}
            {doc.key_findings && doc.key_findings.length > 0 && (
              <div className="assistant-summary-section">
                <small>Key findings</small>
                <ul>
                  {doc.key_findings.map((f, i) => <li key={i}>{f}</li>)}
                </ul>
              </div>
            )}
            {doc.methodology && (
              <div className="assistant-summary-section">
                <small>Methodology</small>
                <p>{doc.methodology}</p>
              </div>
            )}
            {doc.metadata && doc.metadata.length > 0 && (
              <div className="assistant-kv-grid">
                {doc.metadata.map((m, i) => (
                  <div key={i} className="assistant-kv-item">
                    <span>{m.label}</span>
                    <strong>{m.value}</strong>
                  </div>
                ))}
              </div>
            )}
          </div>
        ))}
        {msg.provider && msg.provider !== 'extractive_offline' && (
          <div className="assistant-msg-body">
            <MarkdownRenderer content={msg.content} />
          </div>
        )}
      </div>
    )
  }

  if (msg.answerType === 'extraction' && s && Array.isArray(s.items) && s.items.length > 0) {
    const ext = s as AssistantStructuredExtraction
    return (
      <div className="assistant-structured">
        {ext.items.map(item => (
          <div key={item.document_id} className="assistant-extract-card">
            <div className="assistant-extract-title">{item.filename}</div>
            <div className="assistant-kv-grid">
              {item.fields.map((f, idx) => (
                <div key={idx} className="assistant-kv-item">
                  <span>{f.label} · p.{f.page_number}</span>
                  <strong>{f.value}</strong>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    )
  }

  return (
    <div className="assistant-msg-body">
      <MarkdownRenderer content={msg.content} />
    </div>
  )
}
