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

export default function KnowledgeGraph({ onOpenDocument }: { onOpenDocument: (filename: string) => void }) {
  const [selectedId, setSelectedId] = useState<string | null>('vision')
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<Kind | 'all'>('all')
  const [zoom, setZoom] = useState(1)
  const selected = selectedId ? nodeById.get(selectedId) ?? null : null
  const selectedEdges = selectedId ? edges.filter(edge => edge.from === selectedId || edge.to === selectedId) : []
  const neighbors = new Set(selectedEdges.map(edge => edge.from === selectedId ? edge.to : edge.from))
  const relatedDocuments = selectedId ? nodes.filter(node => node.kind === 'document' && node.id !== selectedId).map(node => {
    const direct = edges.find(edge => (edge.from === selectedId && edge.to === node.id) || (edge.to === selectedId && edge.from === node.id))
    if (direct) return { node, via: direct.label }
    const via = edges.find(edge => (edge.from === node.id && neighbors.has(edge.to)) || (edge.to === node.id && neighbors.has(edge.from)))
    if (!via) return null
    const shared = nodeById.get(via.from === node.id ? via.to : via.from)!
    return { node, via: `Via ${shared.title}` }
  }).filter((result): result is { node: Node; via: string } => result !== null) : []
  const matchIds = useMemo(() => new Set(nodes.filter(node => node.title.toLowerCase().includes(search.toLowerCase()) || node.subtitle.toLowerCase().includes(search.toLowerCase())).map(node => node.id)), [search])

  function nodeClass(node: Node) {
    const mutedByFilter = filter !== 'all' && node.kind !== filter
    const mutedBySearch = !!search.trim() && !matchIds.has(node.id)
    return `kg-node kg-${node.kind} ${node.id === selectedId ? 'is-selected' : ''} ${mutedByFilter || mutedBySearch ? 'is-muted' : ''} ${neighbors.has(node.id) ? 'is-neighbor' : ''} ${relatedDocuments.some(item => item.node.id === node.id) ? 'is-related-pdf' : ''}`
  }

  return <div className="kg-page">
    <section className="kg-canvas-area" aria-label="Interactive knowledge graph">
      <div className="kg-floating-top">
        <div className="kg-toolbar">
          <div className="kg-search">
            <Search size={17}/>
            <input aria-label="Search graph" placeholder="Search nodes..." value={search} onChange={event => setSearch(event.target.value)}/>
            {search && <button aria-label="Clear graph search" onClick={() => setSearch('')}><X size={15}/></button>}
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
          <button aria-label="Zoom out" disabled={zoom <= .8} onClick={() => setZoom(z => Math.max(.8, +(z - .1).toFixed(1)))}><Minus size={16}/></button>
          <span>{Math.round(zoom * 100)}%</span>
          <button aria-label="Zoom in" disabled={zoom >= 1.3} onClick={() => setZoom(z => Math.min(1.3, +(z + .1).toFixed(1)))}><Plus size={16}/></button>
          <button aria-label="Reset graph view" onClick={() => { setZoom(1); setSelectedId('vision'); setFilter('all'); setSearch('') }}><Focus size={16}/></button>
        </div>
      </div>

      <div className="kg-viewport">
        <div className="kg-world" style={{ width: `${100 * zoom}%`, height: `${100 * zoom}%`, minWidth: `${760 * zoom}px`, minHeight: `${540 * zoom}px` }}>
          <svg className="kg-edges" viewBox="0 0 1000 600" preserveAspectRatio="none" aria-hidden="true">
            <defs>
              <marker id="kg-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                <path d="M 0 0 L 10 5 L 0 10 z" fill="#8caa98"/>
              </marker>
            </defs>
            {edges.map((edge, i) => (
              <path
                key={`${edge.from}-${edge.to}`}
                className={`kg-edge ${edge.from === selectedId || edge.to === selectedId ? 'is-active' : ''}`}
                style={{ animationDelay: `${i * 90}ms` }}
                d={curve(edge)}
                markerEnd="url(#kg-arrow)"
              />
            ))}
          </svg>
          {nodes.map((node, index) => (
            <button
              key={node.id}
              className={nodeClass(node)}
              style={{ left: `${node.x / 10}%`, top: `${node.y / 6}%`, animationDelay: `${index * 55}ms` }}
              onClick={() => setSelectedId(node.id)}
              aria-pressed={selectedId === node.id}
              aria-label={`${node.title}, ${kindLabel[node.kind]}`}
            >
              <span className="kg-node-icon">
                {node.kind === 'document' ? <FileText size={19}/> : node.kind === 'person' ? <UserRound size={19}/> : <Workflow size={21}/>}
              </span>
              <span className="kg-node-copy">
                <strong>{node.title}</strong>
                <small>{node.subtitle}</small>
              </span>
            </button>
          ))}
        </div>
      </div>

      <div className="kg-legend" aria-hidden="true">
        <span><i className="kg-legend-dot document"/> Documents</span>
        <span><i className="kg-legend-dot person"/> People</span>
        <span><i className="kg-legend-dot project"/> Project</span>
      </div>
    </section>

    {selected && (
      <aside className="kg-inspector" aria-label="Selected node details">
        <div className="kg-inspector-top">
          <span className="kg-kind">{kindLabel[selected.kind]}</span>
          <button className="icon-button" aria-label="Close inspector" onClick={() => setSelectedId(null)}><X size={18}/></button>
        </div>
        <div className={`kg-selected-icon ${selected.kind}`}>
          {selected.kind === 'document' ? <FileText size={22}/> : selected.kind === 'person' ? <UserRound size={22}/> : <Workflow size={23}/>}
        </div>
        <h2>{selected.title}</h2>
        <p>{selected.subtitle}</p>
        {selected.filename && (
          <button className="kg-open-button" onClick={() => onOpenDocument(selected.filename!)}>
            View document details <ChevronRight size={16}/>
          </button>
        )}
        <div className="kg-divider"/>
        <div className="kg-relations-title"><strong>Connections</strong><span>{selectedEdges.length}</span></div>
        <div className="kg-relations">
          {selectedEdges.map(edge => {
            const other = nodeById.get(edge.from === selectedId ? edge.to : edge.from)!
            return (
              <button key={`${edge.from}-${edge.to}`} className="kg-relation" onClick={() => setSelectedId(other.id)}>
                <span className={`kg-relation-icon ${other.kind}`}>
                  {other.kind === 'document' ? <FileText size={17}/> : other.kind === 'person' ? <UserRound size={17}/> : <Workflow size={17}/>}
                </span>
                <span>
                  <small>{edge.from === selectedId ? edge.label : `linked by · ${edge.label}`}</small>
                  <strong>{other.title}</strong>
                </span>
                <ChevronRight size={15}/>
              </button>
            )
          })}
        </div>
        {relatedDocuments.length > 0 && <>
          <div className="kg-divider"/>
          <div className="kg-relations-title"><strong>Connected PDFs</strong><span>{relatedDocuments.length}</span></div>
          <div className="kg-pdf-list">
            {relatedDocuments.map(({ node, via }) => (
              <button key={node.id} className="kg-pdf-link" onClick={() => setSelectedId(node.id)}>
                <span className="kg-relation-icon document"><FileText size={17}/></span>
                <span>
                  <strong>{node.filename}</strong>
                  <small>{via}</small>
                </span>
                <ChevronRight size={15}/>
              </button>
            ))}
          </div>
        </>}
      </aside>
    )}
  </div>
}
