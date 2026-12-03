import { useMemo, useState } from 'react'
import {
  Bot,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  FileText,
  GitBranch,
  Loader2,
  Minimize2,
  RotateCcw,
  Search,
  Send,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import {
  api,
  ApiError,
  type AssistantCitation,
  type AssistantDocumentRef,
  type AssistantToolStep,
  type AuthUser,
  type DocumentOut,
} from './api'
import './assistant.css'

export const MAX_ASSISTANT_DOCS = 10

export type ChatMessageItem = {
  id: string
  role: 'user' | 'assistant'
  content: string
  intent?: string
  insufficientEvidence?: boolean
  citations?: AssistantCitation[]
  toolTrace?: AssistantToolStep[]
  scopedDocuments?: AssistantDocumentRef[]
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
  const [selectorOpen, setSelectorOpen] = useState(true)
  const [docSearch, setDocSearch] = useState('')
  const [catFilter, setCatFilter] = useState('ALL')
  const [groupFilter, setGroupFilter] = useState('ALL')
  const [dateFilter, setDateFilter] = useState('')
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [copiedId, setCopiedId] = useState<string | null>(null)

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
      onNotice?.('Select at least one document in the assistant before asking a question.')
      setSelectorOpen(true)
      return
    }

    const userMsg: ChatMessageItem = {
      id: `u-${Date.now()}`,
      role: 'user',
      content: q,
    }
    const historyPayload = messages
      .filter(m => !m.error)
      .slice(-8)
      .map(m => ({ role: m.role, content: m.content }))

    onChangeMessages(prev => [...prev, userMsg])
    setInput('')
    setBusy(true)

    try {
      const res = await api.queryAssistant(token, {
        question: q,
        document_ids: selectedDocIds,
        include_connected_documents: includeConnected,
        history: historyPayload,
      })
      const assistantMsg: ChatMessageItem = {
        id: `a-${Date.now()}`,
        role: 'assistant',
        content: res.answer,
        intent: res.intent,
        insufficientEvidence: res.insufficient_evidence,
        citations: res.citations,
        toolTrace: res.tool_trace,
        scopedDocuments: res.scoped_documents,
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

  return (
    <>
      <button
        type="button"
        className={`assistant-fab ${open && !minimized ? 'is-open' : ''}`}
        aria-label="Open CampusVault AI Assistant"
        title="Ask AI about selected documents"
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
                <h2>Document AI Assistant</h2>
                <small>
                  {selectedDocIds.length} selected · {user.role === 'STUDENT' ? 'Student RBAC' : 'Verified Evidence'}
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

          <section className="assistant-context-panel">
            <div className="assistant-context-top">
              <button
                type="button"
                className="assistant-collapse-btn"
                onClick={() => setSelectorOpen(s => !s)}
              >
                <span>
                  Context PDFs ({selectedDocIds.length}/{MAX_ASSISTANT_DOCS})
                </span>
                {selectorOpen ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
              </button>
              {selectedDocIds.length > 0 && (
                <button
                  type="button"
                  className="assistant-clear-btn"
                  onClick={() => onChangeSelectedDocIds([])}
                >
                  Clear all
                </button>
              )}
            </div>

            {selectedDocIds.length > 0 && (
              <div className="assistant-chip-row">
                {selectedDocIds.map(id => {
                  const d = docsById.get(id)
                  const label = d ? (d.active_version?.original_filename || d.title) : id.slice(0, 8)
                  return (
                    <span key={id} className="assistant-chip" title={`${label} (${id})`}>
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
              </div>
            )}

            <label className="assistant-graph-toggle">
              <input
                type="checkbox"
                checked={includeConnected}
                onChange={e => onChangeIncludeConnected(e.target.checked)}
              />
              <GitBranch size={13} />
              <span>Include connected graph documents</span>
            </label>

            {selectorOpen && (
              <div className="assistant-selector">
                <div className="assistant-search-row">
                  <Search size={14} />
                  <input
                    aria-label="Filter assistant documents"
                    placeholder="Search filename, title, or ID..."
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
                    placeholder="Date (YYYY-MM)"
                    value={dateFilter}
                    onChange={e => setDateFilter(e.target.value)}
                  />
                </div>
                <div className="assistant-doc-list">
                  {filteredDocs.length === 0 ? (
                    <div className="assistant-doc-empty">No accessible documents match.</div>
                  ) : filteredDocs.slice(0, 40).map(doc => {
                    const checked = selectedDocIds.includes(doc.id)
                    const fname = doc.active_version?.original_filename || doc.title
                    return (
                      <label key={doc.id} className={`assistant-doc-item ${checked ? 'is-selected' : ''}`}>
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleDoc(doc.id)}
                        />
                        <div className="assistant-doc-meta">
                          <strong title={fname}>{doc.title || fname}</strong>
                          <small>
                            {fname} · {doc.id.slice(0, 8)} · <span className="assistant-badge">{doc.category}</span>
                            {user.role === 'ADMIN' && <span className="assistant-badge sens">{doc.sensitivity}</span>}
                            <span className="assistant-badge">{doc.status}</span>
                          </small>
                        </div>
                      </label>
                    )
                  })}
                </div>
              </div>
            )}
          </section>

          <div className="assistant-messages">
            {messages.length === 0 ? (
              <div className="assistant-empty">
                <Sparkles size={22} />
                <strong>Ask about your selected PDFs</strong>
                <p>Answers are grounded strictly in OCR text, extracted metadata, and verified knowledge graph edges.</p>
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

                  {msg.toolTrace && msg.toolTrace.length > 0 && (
                    <div className="assistant-tool-trace">
                      {msg.toolTrace.map((t, i) => (
                        <span key={`${t.tool}-${i}`} title={t.summary}>
                          {t.tool} ({t.result_count})
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="assistant-msg-body">
                    {msg.content.split('\n').map((line, i) => (
                      <p key={i}>{line}</p>
                    ))}
                  </div>

                  {msg.scopedDocuments && msg.scopedDocuments.some(d => d.source === 'graph_connected') && (
                    <div className="assistant-scope-note">
                      Included via graph:{' '}
                      {msg.scopedDocuments
                        .filter(d => d.source === 'graph_connected')
                        .map(d => d.filename)
                        .join(', ')}
                    </div>
                  )}

                  {msg.citations && msg.citations.length > 0 && (
                    <div className="assistant-citations">
                      <strong>Sources ({msg.citations.length})</strong>
                      {msg.citations.map((cite, idx) => (
                        <button
                          key={`${cite.document_id}:${cite.page_number}:${idx}`}
                          type="button"
                          className="assistant-cite-card"
                          onClick={() => onOpenCitation(cite)}
                        >
                          <div className="assistant-cite-top">
                            <span>{cite.filename} · Page {cite.page_number}</span>
                            <span className="assistant-cite-type">
                              {cite.source_type.toUpperCase()}
                              {cite.relationship_status ? ` · ${cite.relationship_status}` : ''}
                            </span>
                          </div>
                          <small>{cite.excerpt}</small>
                        </button>
                      ))}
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
              <div className="assistant-thinking">
                <Loader2 size={15} className="spin" />
                <span>Retrieving OCR evidence, metadata &amp; graph links…</span>
              </div>
            )}
          </div>

          <form
            className="assistant-input-bar"
            onSubmit={e => {
              e.preventDefault()
              void submitQuestion(input)
            }}
          >
            <input
              aria-label="Ask a question about selected documents"
              placeholder={selectedDocIds.length ? 'Ask about these PDFs…' : 'Select a PDF above first…'}
              value={input}
              disabled={busy}
              onChange={e => setInput(e.target.value)}
            />
            <button type="submit" disabled={busy || !input.trim()} aria-label="Send question">
              <Send size={16} />
            </button>
          </form>
        </aside>
      )}
    </>
  )
}
