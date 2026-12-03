import { useMemo, useState } from 'react'
import { ChevronRight, FileText, Focus, Minus, Plus, Search, UserRound, Workflow, X } from 'lucide-react'
import './knowledge-graph.css'

type Kind = 'document' | 'person' | 'project'
type Node = { id: string; kind: Kind; title: string; subtitle: string; x: number; y: number; filename?: string }
type Edge = { from: string; to: string; label: string }

const nodes: Node[] = [
  { id: 'grant', kind: 'document', title: 'AI Research Grant', subtitle: 'Grant sanction · PDF', filename: 'AI Research Grant Sanction.pdf', x: 215, y: 165 },
  { id: 'patent', kind: 'document', title: 'IoT Sensor Patent', subtitle: 'Patent · PDF', filename: 'Patent Application — IoT Sensor.pdf', x: 800, y: 160 },
  { id: 'meera', kind: 'person', title: 'Dr. Meera Shah', subtitle: 'Faculty', x: 120, y: 330 },
  { id: 'vision', kind: 'project', title: 'Vision Lab', subtitle: 'Research project', x: 500, y: 315 },
  { id: 'menon', kind: 'person', title: 'Prof. A. Menon', subtitle: 'Faculty', x: 880, y: 330 },
  { id: 'report', kind: 'document', title: 'Vision Lab Report', subtitle: 'Project report · PDF', filename: 'Project Report — Vision Lab.pdf', x: 255, y: 500 },
  { id: 'aarav', kind: 'person', title: 'Aarav Patel', subtitle: 'Student', x: 535, y: 510 },
  { id: 'internship', kind: 'document', title: 'Aarav Internship', subtitle: 'Certificate · PDF', filename: 'Internship Certificate — Aarav.pdf', x: 815, y: 500 },
]

const edges: Edge[] = [
  { from: 'grant', to: 'vision', label: 'funds' },
  { from: 'grant', to: 'meera', label: 'awarded to' },
  { from: 'meera', to: 'vision', label: 'leads' },
  { from: 'patent', to: 'vision', label: 'resulted from' },
  { from: 'patent', to: 'menon', label: 'invented by' },
  { from: 'menon', to: 'vision', label: 'collaborates on' },
  { from: 'report', to: 'vision', label: 'documents' },
  { from: 'report', to: 'aarav', label: 'authored by' },
  { from: 'aarav', to: 'vision', label: 'contributes to' },
  { from: 'internship', to: 'aarav', label: 'certifies' },
]

const nodeById = new Map(nodes.map(node => [node.id, node]))
const kindLabel: Record<Kind, string> = { document: 'Document', person: 'Person', project: 'Project' }

function curve(edge: Edge) {
  const a = nodeById.get(edge.from)!
  const b = nodeById.get(edge.to)!
  const middle = (a.x + b.x) / 2
  return `M ${a.x} ${a.y} C ${middle} ${a.y}, ${middle} ${b.y}, ${b.x} ${b.y}`
}

function getRelatedData(nodeId: string) {
  const nodeEdges = edges.filter(edge => edge.from === nodeId || edge.to === nodeId)
  const neighborIds = new Set(nodeEdges.map(edge => (edge.from === nodeId ? edge.to : edge.from)))
  const relatedDocuments = nodes
    .filter(node => node.kind === 'document' && node.id !== nodeId)
    .map(node => {
      const direct = edges.find(edge => (edge.from === nodeId && edge.to === node.id) || (edge.to === nodeId && edge.from === node.id))
      if (direct) return { node, via: direct.label }
      const via = edges.find(edge => (edge.from === node.id && neighborIds.has(edge.to)) || (edge.to === node.id && neighborIds.has(edge.from)))
      if (!via) return null
      const shared = nodeById.get(via.from === node.id ? via.to : via.from)!
      return { node, via: `Via ${shared.title}` }
    })
    .filter((result): result is { node: Node; via: string } => result !== null)

  return { nodeEdges, neighborIds, relatedDocuments }
}

function cardPlacement(node: Node) {
  const horizontal = node.x > 650 ? 'place-left' : 'place-right'
  const vertical = node.y > 420 ? 'align-bottom' : node.y < 220 ? 'align-top' : 'align-mid'
  return `${horizontal} ${vertical}`
}

export default function KnowledgeGraph({ onOpenDocument }: { onOpenDocument: (filename: string) => void }) {
  const [selectedId, setSelectedId] = useState<string | null>('vision')
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<Kind | 'all'>('all')
  const [zoom, setZoom] = useState(1)

  const activeId = hoveredId ?? selectedId
  const activeData = useMemo(() => (activeId ? getRelatedData(activeId) : null), [activeId])
  const matchIds = useMemo(
    () => new Set(nodes.filter(node => node.title.toLowerCase().includes(search.toLowerCase()) || node.subtitle.toLowerCase().includes(search.toLowerCase())).map(node => node.id)),
    [search],
  )

  function nodeClass(node: Node) {
    const mutedByFilter = filter !== 'all' && node.kind !== filter
    const mutedBySearch = !!search.trim() && !matchIds.has(node.id)
    const isNeighbor = activeData?.neighborIds.has(node.id) ?? false
    const isRelatedPdf = activeData?.relatedDocuments.some(item => item.node.id === node.id) ?? false
    return `kg-node kg-${node.kind} ${node.id === activeId ? 'is-selected' : ''} ${mutedByFilter || mutedBySearch ? 'is-muted' : ''} ${isNeighbor ? 'is-neighbor' : ''} ${isRelatedPdf ? 'is-related-pdf' : ''}`
  }

  return (
    <div className="kg-page">
      <section className="kg-canvas-area" aria-label="Interactive knowledge graph">
        <div className="kg-floating-top">
          <div className="kg-toolbar">
            <div className="kg-search">
              <Search size={17} />
              <input aria-label="Search graph" placeholder="Search nodes..." value={search} onChange={event => setSearch(event.target.value)} />
              {search && <button aria-label="Clear graph search" onClick={() => setSearch('')}><X size={15} /></button>}
            </div>
            <div className="kg-filters" aria-label="Filter graph nodes">
              {(['all', 'document', 'person', 'project'] as const).map(value => (
                <button key={value} className={filter === value ? 'active' : ''} onClick={() => setFilter(value)}>
                  {value === 'all' ? 'All' : value === 'person' ? 'People' : `${kindLabel[value]}s`}
                </button>
              ))}
            </div>
          </div>
          <div className="kg-canvas-controls">
            <button aria-label="Zoom out" disabled={zoom <= .8} onClick={() => setZoom(z => Math.max(.8, +(z - .1).toFixed(1)))}><Minus size={16} /></button>
            <span>{Math.round(zoom * 100)}%</span>
            <button aria-label="Zoom in" disabled={zoom >= 1.3} onClick={() => setZoom(z => Math.min(1.3, +(z + .1).toFixed(1)))}><Plus size={16} /></button>
            <button aria-label="Reset graph view" onClick={() => { setZoom(1); setSelectedId('vision'); setHoveredId(null); setFilter('all'); setSearch('') }}><Focus size={16} /></button>
          </div>
        </div>

        <div className="kg-viewport">
          <div className="kg-world" style={{ width: `${100 * zoom}%`, height: `${100 * zoom}%`, minWidth: `${760 * zoom}px`, minHeight: `${540 * zoom}px` }}>
            <svg className="kg-edges" viewBox="0 0 1000 600" preserveAspectRatio="none" aria-hidden="true">
              <defs>
                <marker id="kg-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                  <path d="M 0 0 L 10 5 L 0 10 z" fill="#8caa98" />
                </marker>
              </defs>
              {edges.map((edge, i) => (
                <path
                  key={`${edge.from}-${edge.to}`}
                  className={`kg-edge ${edge.from === activeId || edge.to === activeId ? 'is-active' : ''}`}
                  style={{ animationDelay: `${i * 90}ms` }}
                  d={curve(edge)}
                  markerEnd="url(#kg-arrow)"
                />
              ))}
            </svg>

            {nodes.map((node, index) => {
              const isHovered = hoveredId === node.id
              const cardData = isHovered ? activeData : null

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
                    style={{ animationDelay: `${index * 55}ms` }}
                    onClick={() => setSelectedId(prev => (prev === node.id ? null : node.id))}
                    aria-pressed={selectedId === node.id}
                    aria-label={`${node.title}, ${kindLabel[node.kind]}`}
                  >
                    <span className="kg-node-icon">
                      {node.kind === 'document' ? <FileText size={19} /> : node.kind === 'person' ? <UserRound size={19} /> : <Workflow size={21} />}
                    </span>
                    <span className="kg-node-copy">
                      <strong>{node.title}</strong>
                      <small>{node.subtitle}</small>
                    </span>
                  </button>

                  {isHovered && cardData && (
                    <div className={`kg-hover-card ${cardPlacement(node)}`} role="dialog" aria-label={`${node.title} details`}>
                      <div className="kg-card-head">
                        <span className={`kg-selected-icon ${node.kind}`}>
                          {node.kind === 'document' ? <FileText size={18} /> : node.kind === 'person' ? <UserRound size={18} /> : <Workflow size={19} />}
                        </span>
                        <div className="kg-card-title">
                          <span className="kg-kind">{kindLabel[node.kind]}</span>
                          <h3>{node.title}</h3>
                          <p>{node.subtitle}</p>
                        </div>
                      </div>

                      {node.filename && (
                        <button className="kg-open-button" onClick={() => onOpenDocument(node.filename!)}>
                          View document details <ChevronRight size={15} />
                        </button>
                      )}

                      <div className="kg-divider" />
                      <div className="kg-relations-title">
                        <strong>Connections</strong>
                        <span>{cardData.nodeEdges.length}</span>
                      </div>
                      <div className="kg-relations">
                        {cardData.nodeEdges.map(edge => {
                          const other = nodeById.get(edge.from === node.id ? edge.to : edge.from)!
                          return (
                            <button key={`${edge.from}-${edge.to}`} className="kg-relation" onClick={() => { setSelectedId(other.id); setHoveredId(other.id) }}>
                              <span className={`kg-relation-icon ${other.kind}`}>
                                {other.kind === 'document' ? <FileText size={15} /> : other.kind === 'person' ? <UserRound size={15} /> : <Workflow size={15} />}
                              </span>
                              <span>
                                <small>{edge.from === node.id ? edge.label : `linked by · ${edge.label}`}</small>
                                <strong>{other.title}</strong>
                              </span>
                              <ChevronRight size={14} />
                            </button>
                          )
                        })}
                      </div>

                      {cardData.relatedDocuments.length > 0 && (
                        <>
                          <div className="kg-divider" />
                          <div className="kg-relations-title">
                            <strong>Connected PDFs</strong>
                            <span>{cardData.relatedDocuments.length}</span>
                          </div>
                          <div className="kg-pdf-list">
                            {cardData.relatedDocuments.map(({ node: docNode, via }) => (
                              <button key={docNode.id} className="kg-pdf-link" onClick={() => onOpenDocument(docNode.filename!)}>
                                <span className="kg-relation-icon document"><FileText size={15} /></span>
                                <span>
                                  <strong>{docNode.filename}</strong>
                                  <small>{via}</small>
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
        </div>

        <div className="kg-legend" aria-hidden="true">
          <span><i className="kg-legend-dot document" /> Documents</span>
          <span><i className="kg-legend-dot person" /> People</span>
          <span><i className="kg-legend-dot project" /> Project</span>
        </div>
      </section>
    </div>
  )
}
