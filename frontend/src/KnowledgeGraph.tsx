import { useEffect, useMemo, useState } from 'react'
import { ChevronRight, FileText, Focus, Minus, Plus, RefreshCw, Search, UserRound, Workflow, X } from 'lucide-react'
import { api, ApiError, type GraphEdgeOut, type GraphNodeOut } from './api'
import './knowledge-graph.css'

type Kind = 'document' | 'person' | 'project'
type LayoutNode = GraphNodeOut & { kind: Kind; x: number; y: number }

const kindLabel: Record<Kind, string> = { document: 'Artifact', person: 'Person', project: 'Entity' }

function classifyKind(entityType: string): Kind {
  const t = entityType.toUpperCase()
  if (t === 'STUDENT' || t === 'FACULTY' || t === 'PERSON') return 'person'
  if (t === 'PAPER' || t === 'PATENT' || t === 'GRANT') return 'document'
  return 'project'
}

function layoutNodes(rawNodes: GraphNodeOut[]): LayoutNode[] {
  const n = rawNodes.length
  if (!n) return []
  if (n === 1) {
    return [{ ...rawNodes[0], kind: classifyKind(rawNodes[0].type), x: 500, y: 300 }]
  }
  const cx = 500
  const cy = 300
  const rx = n <= 6 ? 290 : 370
  const ry = n <= 6 ? 175 : 215
  return rawNodes.map((node, index) => {
    const angle = (index / n) * Math.PI * 2 - Math.PI / 2
    const ringFactor = n > 10 && index % 2 === 1 ? 0.62 : 1
    return {
      ...node,
      kind: classifyKind(node.type),
      x: Math.round(cx + Math.cos(angle) * rx * ringFactor),
      y: Math.round(cy + Math.sin(angle) * ry * ringFactor),
    }
  })
}

function curve(a: LayoutNode, b: LayoutNode) {
  const middle = (a.x + b.x) / 2
  return `M ${a.x} ${a.y} C ${middle} ${a.y}, ${middle} ${b.y}, ${b.x} ${b.y}`
}

function cardPlacement(node: LayoutNode) {
  const horizontal = node.x > 620 ? 'place-left' : 'place-right'
  const vertical = node.y > 410 ? 'align-bottom' : node.y < 210 ? 'align-top' : 'align-mid'
  return `${horizontal} ${vertical}`
}

type KnowledgeGraphProps = {
  token: string
  onOpenDocumentId: (docId: string) => void
  onNotice?: (message: string) => void
}

export default function KnowledgeGraph({ token, onOpenDocumentId, onNotice }: KnowledgeGraphProps) {
  const [rawNodes, setRawNodes] = useState<GraphNodeOut[]>([])
  const [edges, setEdges] = useState<GraphEdgeOut[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<Kind | 'all'>('all')
  const [zoom, setZoom] = useState(1)
  const [reloadTick, setReloadTick] = useState(0)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError('')
    api.getGraph(token, { depth: 2, max_nodes: 100 })
      .then(res => {
        if (cancelled) return
        setRawNodes(res.nodes)
        setEdges(res.edges)
        setSelectedId(res.nodes[0]?.id ?? null)
      })
      .catch(err => {
        if (cancelled) return
        const msg = err instanceof ApiError ? err.message : 'Unable to load knowledge graph.'
        setError(msg)
        onNotice?.(msg)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => { cancelled = true }
  }, [token, reloadTick])

  const nodes = useMemo(() => layoutNodes(rawNodes), [rawNodes])
  const nodeById = useMemo(() => new Map(nodes.map(n => [n.id, n])), [nodes])

  const activeId = hoveredId ?? selectedId
  const activeEdges = useMemo(
    () => (activeId ? edges.filter(e => e.source === activeId || e.target === activeId) : []),
    [edges, activeId],
  )
  const neighborIds = useMemo(() => {
    const ids = new Set<string>()
    for (const e of activeEdges) {
      ids.add(e.source === activeId ? e.target : e.source)
    }
    return ids
  }, [activeEdges, activeId])

  const matchIds = useMemo(
    () => new Set(
      nodes
        .filter(node => node.label.toLowerCase().includes(search.toLowerCase()) || node.type.toLowerCase().includes(search.toLowerCase()))
        .map(node => node.id),
    ),
    [nodes, search],
  )

  function nodeClass(node: LayoutNode) {
    const mutedByFilter = filter !== 'all' && node.kind !== filter
    const mutedBySearch = !!search.trim() && !matchIds.has(node.id)
    const isNeighbor = neighborIds.has(node.id)
    return `kg-node kg-${node.kind} ${node.id === activeId ? 'is-selected' : ''} ${mutedByFilter || mutedBySearch ? 'is-muted' : ''} ${isNeighbor ? 'is-neighbor' : ''}`
  }

  return (
    <div className="kg-page">
      <section className="kg-canvas-area" aria-label="Interactive knowledge graph">
        <div className="kg-floating-top">
          <div className="kg-toolbar">
            <div className="kg-search">
              <Search size={17} />
              <input aria-label="Search graph" placeholder="Search entities or types..." value={search} onChange={event => setSearch(event.target.value)} />
              {search && <button aria-label="Clear graph search" onClick={() => setSearch('')}><X size={15} /></button>}
            </div>
            <div className="kg-filters" aria-label="Filter graph nodes">
              {(['all', 'document', 'person', 'project'] as const).map(value => (
                <button key={value} className={filter === value ? 'active' : ''} onClick={() => setFilter(value)}>
                  {value === 'all' ? 'All' : value === 'person' ? 'People' : value === 'document' ? 'Artifacts' : 'Entities'}
                </button>
              ))}
            </div>
          </div>
          <div className="kg-canvas-controls">
            <button aria-label="Refresh graph" title="Refresh graph" onClick={() => setReloadTick(t => t + 1)}><RefreshCw size={15} /></button>
            <button aria-label="Zoom out" disabled={zoom <= .8} onClick={() => setZoom(z => Math.max(.8, +(z - .1).toFixed(1)))}><Minus size={16} /></button>
            <span>{Math.round(zoom * 100)}%</span>
            <button aria-label="Zoom in" disabled={zoom >= 1.3} onClick={() => setZoom(z => Math.min(1.3, +(z + .1).toFixed(1)))}><Plus size={16} /></button>
            <button aria-label="Reset graph view" onClick={() => { setZoom(1); setSelectedId(nodes[0]?.id ?? null); setHoveredId(null); setFilter('all'); setSearch('') }}><Focus size={16} /></button>
          </div>
        </div>

        <div className="kg-viewport">
          {loading ? (
            <div className="kg-empty-state"><strong>Loading knowledge graph…</strong><p>Querying /api/graph for extracted entities and relationships.</p></div>
          ) : error ? (
            <div className="kg-empty-state"><strong>Could not load graph</strong><p>{error}</p></div>
          ) : !nodes.length ? (
            <div className="kg-empty-state"><strong>No graph entities yet</strong><p>Upload and process documents in Upload lab to build entity and relationship links.</p></div>
          ) : (
            <div className="kg-world" style={{ width: `${100 * zoom}%`, height: `${100 * zoom}%`, minWidth: `${760 * zoom}px`, minHeight: `${540 * zoom}px` }}>
              <svg className="kg-edges" viewBox="0 0 1000 600" preserveAspectRatio="none" aria-hidden="true">
                <defs>
                  <marker id="kg-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                    <path d="M 0 0 L 10 5 L 0 10 z" fill="#8caa98" />
                  </marker>
                </defs>
                {edges.map((edge, i) => {
                  const a = nodeById.get(edge.source)
                  const b = nodeById.get(edge.target)
                  if (!a || !b) return null
                  return (
                    <path
                      key={edge.id}
                      className={`kg-edge ${edge.source === activeId || edge.target === activeId ? 'is-active' : ''}`}
                      style={{ animationDelay: `${i * 50}ms` }}
                      d={curve(a, b)}
                      markerEnd="url(#kg-arrow)"
                    />
                  )
                })}
              </svg>

              {nodes.map((node, index) => {
                const isHovered = hoveredId === node.id
                const nodeEdges = isHovered ? activeEdges : []
                const evidenceDocs = Array.from(
                  new Map(
                    nodeEdges.flatMap(e => e.evidence.map(ev => [ev.document_id, ev] as const)),
                  ).values(),
                )

                return (
                  <div
                    key={node.id}
                    className={`kg-node-wrap ${isHovered ? 'is-hovered' : ''}`}
                    style={{ left: `${node.x / 10}%`, top: `${node.y / 6}%` }}
                    onMouseEnter={() => setHoveredId(node.id)}
                    onMouseLeave={() => setHoveredId(prev => (prev === node.id ? null : prev))}
                  >
                    <button
                      className={nodeClass(node)}
                      style={{ animationDelay: `${index * 40}ms` }}
                      onClick={() => setSelectedId(prev => (prev === node.id ? null : node.id))}
                      aria-pressed={selectedId === node.id}
                      aria-label={`${node.label}, ${node.type}`}
                    >
                      <span className="kg-node-icon">
                        {node.kind === 'document' ? <FileText size={19} /> : node.kind === 'person' ? <UserRound size={19} /> : <Workflow size={21} />}
                      </span>
                      <span className="kg-node-copy">
                        <strong>{node.label}</strong>
                        <small>{node.type}</small>
                      </span>
                    </button>

                    {isHovered && (
                      <div className={`kg-hover-card ${cardPlacement(node)}`} role="dialog" aria-label={`${node.label} details`}>
                        <div className="kg-card-head">
                          <span className={`kg-selected-icon ${node.kind}`}>
                            {node.kind === 'document' ? <FileText size={18} /> : node.kind === 'person' ? <UserRound size={18} /> : <Workflow size={19} />}
                          </span>
                          <div className="kg-card-title">
                            <span className="kg-kind">{node.type} · {kindLabel[node.kind]}</span>
                            <h3>{node.label}</h3>
                            <p>{nodeEdges.length} connection{nodeEdges.length === 1 ? '' : 's'}</p>
                          </div>
                        </div>

                        <div className="kg-divider" />
                        <div className="kg-relations-title">
                          <strong>Relationships</strong>
                          <span>{nodeEdges.length}</span>
                        </div>
                        <div className="kg-relations">
                          {nodeEdges.map(edge => {
                            const other = nodeById.get(edge.source === node.id ? edge.target : edge.source)
                            if (!other) return null
                            return (
                              <button key={edge.id} className="kg-relation" onClick={() => { setSelectedId(other.id); setHoveredId(other.id) }}>
                                <span className={`kg-relation-icon ${other.kind}`}>
                                  {other.kind === 'document' ? <FileText size={15} /> : other.kind === 'person' ? <UserRound size={15} /> : <Workflow size={15} />}
                                </span>
                                <span>
                                  <small>{edge.type} · {Math.round(edge.confidence * 100)}%</small>
                                  <strong>{other.label}</strong>
                                </span>
                                <ChevronRight size={14} />
                              </button>
                            )
                          })}
                        </div>

                        {evidenceDocs.length > 0 && (
                          <>
                            <div className="kg-divider" />
                            <div className="kg-relations-title">
                              <strong>Source documents</strong>
                              <span>{evidenceDocs.length}</span>
                            </div>
                            <div className="kg-pdf-list">
                              {evidenceDocs.map(ev => (
                                <button key={`${ev.document_id}:${ev.page}`} className="kg-pdf-link" onClick={() => onOpenDocumentId(ev.document_id)}>
                                  <span className="kg-relation-icon document"><FileText size={15} /></span>
                                  <span>
                                    <strong>Page {ev.page}</strong>
                                    <small title={ev.text}>{ev.text}</small>
                                  </span>
                                  <ChevronRight size={14} />
                                </button>
                              ))}
                            </div>
                          </>
                        )}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>

        <div className="kg-legend" aria-hidden="true">
          <span><i className="kg-legend-dot document" /> Artifacts (Paper/Patent/Grant)</span>
          <span><i className="kg-legend-dot person" /> People</span>
          <span><i className="kg-legend-dot project" /> Projects &amp; Orgs</span>
        </div>
      </section>
    </div>
  )
}
