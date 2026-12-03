import { useMemo, useState } from 'react'
import { ChevronRight, FileText, Focus, Link2, Minus, Plus, Search, UserRound, Workflow, X } from 'lucide-react'
import './knowledge-graph.css'

type Kind = 'document' | 'person' | 'project'
type Node = { id: string; kind: Kind; title: string; subtitle: string; x: number; y: number; filename?: string }
type Edge = { from: string; to: string; label: string; note: string }

const nodes: Node[] = [
  { id: 'grant', kind: 'document', title: 'AI Research Grant', subtitle: 'Grant sanction · PDF', filename: 'AI Research Grant Sanction.pdf', x: 215, y: 145 },
  { id: 'patent', kind: 'document', title: 'IoT Sensor Patent', subtitle: 'Patent · PDF', filename: 'Patent Application — IoT Sensor.pdf', x: 800, y: 140 },
  { id: 'meera', kind: 'person', title: 'Dr. Meera Shah', subtitle: 'Faculty', x: 115, y: 320 },
  { id: 'vision', kind: 'project', title: 'Vision Lab', subtitle: 'Research project', x: 500, y: 305 },
  { id: 'menon', kind: 'person', title: 'Prof. A. Menon', subtitle: 'Faculty', x: 885, y: 320 },
  { id: 'report', kind: 'document', title: 'Vision Lab Report', subtitle: 'Project report · PDF', filename: 'Project Report — Vision Lab.pdf', x: 255, y: 505 },
  { id: 'aarav', kind: 'person', title: 'Aarav Patel', subtitle: 'Student', x: 535, y: 515 },
  { id: 'internship', kind: 'document', title: 'Aarav Internship', subtitle: 'Certificate · PDF', filename: 'Internship Certificate — Aarav.pdf', x: 815, y: 505 },
]

const edges: Edge[] = [
  { from: 'grant', to: 'vision', label: 'funds', note: 'The grant supports the Vision Lab project.' },
  { from: 'grant', to: 'meera', label: 'awarded to', note: 'Dr. Meera Shah is named on the grant.' },
  { from: 'meera', to: 'vision', label: 'leads', note: 'Dr. Meera Shah leads the project.' },
  { from: 'patent', to: 'vision', label: 'resulted from', note: 'The patent is linked to work in Vision Lab.' },
  { from: 'patent', to: 'menon', label: 'invented by', note: 'Prof. A. Menon is named as an inventor.' },
  { from: 'menon', to: 'vision', label: 'collaborates on', note: 'Prof. A. Menon collaborates on the project.' },
  { from: 'report', to: 'vision', label: 'documents', note: 'The student report documents the project.' },
  { from: 'report', to: 'aarav', label: 'authored by', note: 'Aarav Patel authored the report.' },
  { from: 'aarav', to: 'vision', label: 'contributes to', note: 'Aarav Patel contributed to the project.' },
  { from: 'internship', to: 'aarav', label: 'certifies', note: 'The certificate belongs to Aarav Patel.' },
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
  const [selectedId, setSelectedId] = useState('vision')
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<Kind | 'all'>('all')
  const [zoom, setZoom] = useState(1)
  const selected = nodeById.get(selectedId)!
  const selectedEdges = edges.filter(edge => edge.from === selectedId || edge.to === selectedId)
  const neighbors = new Set(selectedEdges.map(edge => edge.from === selectedId ? edge.to : edge.from))
  const relatedDocuments = nodes.filter(node => node.kind === 'document' && node.id !== selectedId).map(node => {
    const direct = edges.find(edge => (edge.from === selectedId && edge.to === node.id) || (edge.to === selectedId && edge.from === node.id))
    if (direct) return { node, reason: direct.note }
    const via = edges.find(edge => (edge.from === node.id && neighbors.has(edge.to)) || (edge.to === node.id && neighbors.has(edge.from)))
    if (!via) return null
    const shared = nodeById.get(via.from === node.id ? via.to : via.from)!
    return { node, reason: `Shared ${kindLabel[shared.kind].toLowerCase()}: ${shared.title}` }
  }).filter((result): result is { node: Node; reason: string } => result !== null)
  const matchIds = useMemo(() => new Set(nodes.filter(node => node.title.toLowerCase().includes(search.toLowerCase()) || node.subtitle.toLowerCase().includes(search.toLowerCase())).map(node => node.id)), [search])
  const results = search.trim() ? nodes.filter(node => matchIds.has(node.id)) : []

  function nodeClass(node: Node) {
    const mutedByFilter = filter !== 'all' && node.kind !== filter
    const mutedBySearch = !!search.trim() && !matchIds.has(node.id)
    return `kg-node kg-${node.kind} ${node.id === selectedId ? 'is-selected' : ''} ${mutedByFilter || mutedBySearch ? 'is-muted' : ''} ${neighbors.has(node.id) ? 'is-neighbor' : ''} ${relatedDocuments.some(item => item.node.id === node.id) ? 'is-related-pdf' : ''}`
  }

  return <>
    <div className="page-heading compact"><div><div className="eyebrow">CONNECTED KNOWLEDGE</div><h1>Knowledge graph</h1><p>Explore how documents relate through the people and projects behind them.</p></div><span className="surface-chip"><span className="chip-dot"/> Sample graph</span></div>
    <div className="kg-intro"><Workflow size={19}/><span>Each line has a meaning. Select a node to see the exact relationship and find connected PDFs.</span></div>
    <div className="kg-toolbar panel"><div className="kg-search"><Search size={18}/><input aria-label="Search graph" placeholder="Find a document, person or project" value={search} onChange={event => setSearch(event.target.value)}/>{search && <button aria-label="Clear graph search" onClick={() => setSearch('')}><X size={16}/></button>}</div><div className="kg-filters" aria-label="Filter graph nodes">{(['all', 'document', 'person', 'project'] as const).map(value => <button key={value} className={filter === value ? 'active' : ''} onClick={() => setFilter(value)}>{value === 'all' ? 'All' : value === 'person' ? 'People' : `${kindLabel[value]}s`}</button>)}</div></div>
    <div className="kg-layout"><section className="kg-canvas panel" aria-label="Interactive knowledge graph"><div className="kg-canvas-head"><div><strong>Relationship map</strong><span>{nodes.filter(n => n.kind === 'document').length} PDFs · {nodes.filter(n => n.kind !== 'document').length} connected entities</span></div><div className="kg-canvas-controls"><button aria-label="Zoom out" disabled={zoom <= .8} onClick={() => setZoom(z => Math.max(.8, +(z - .1).toFixed(1)))}><Minus size={16}/></button><span>{Math.round(zoom * 100)}%</span><button aria-label="Zoom in" disabled={zoom >= 1.3} onClick={() => setZoom(z => Math.min(1.3, +(z + .1).toFixed(1)))}><Plus size={16}/></button><button aria-label="Reset graph view" onClick={() => { setZoom(1); setSelectedId('vision'); setFilter('all'); setSearch('') }}><Focus size={17}/></button></div></div><div className="kg-viewport"><div className="kg-world" style={{ width: `${100 * zoom}%`, minWidth: `${760 * zoom}px`, height: `${580 * zoom}px` }}><svg className="kg-edges" viewBox="0 0 1000 600" preserveAspectRatio="none" aria-hidden="true"><defs><marker id="kg-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#8caa98"/></marker></defs>{edges.map((edge, i) => <path key={`${edge.from}-${edge.to}`} className={`kg-edge ${edge.from === selectedId || edge.to === selectedId ? 'is-active' : ''}`} style={{ animationDelay: `${i * 90}ms` }} d={curve(edge)} markerEnd="url(#kg-arrow)"/>)}</svg>{nodes.map((node, index) => <button key={node.id} className={nodeClass(node)} style={{ left: `${node.x / 10}%`, top: `${node.y / 6}%`, animationDelay: `${index * 55}ms` }} onClick={() => setSelectedId(node.id)} aria-pressed={selectedId === node.id} aria-label={`${node.title}, ${kindLabel[node.kind]}`}><span className="kg-node-icon">{node.kind === 'document' ? <FileText size={19}/> : node.kind === 'person' ? <UserRound size={19}/> : <Workflow size={21}/>}</span><span className="kg-node-copy"><strong>{node.title}</strong><small>{node.subtitle}</small></span></button>)}</div></div><div className="kg-canvas-foot"><div><span className="kg-legend-dot document"/> Documents <span className="kg-legend-dot person"/> People <span className="kg-legend-dot project"/> Project</div><span>Scroll to explore on smaller screens</span></div></section><aside className="kg-inspector panel"><div className="kg-inspector-label">SELECTED NODE</div><div className={`kg-selected-icon ${selected.kind}`}>{selected.kind === 'document' ? <FileText size={22}/> : selected.kind === 'person' ? <UserRound size={22}/> : <Workflow size={23}/>}</div><span className="kg-kind">{kindLabel[selected.kind]}</span><h2>{selected.title}</h2><p>{selected.subtitle}</p>{selected.filename && <p className="kg-filename">{selected.filename}</p>}{selected.filename && <button className="kg-open-button" onClick={() => onOpenDocument(selected.filename!)}>View document details <ChevronRight size={16}/></button>}<div className="kg-divider"/><div className="kg-relations-title"><strong>Connections</strong><span>{selectedEdges.length}</span></div><div className="kg-relations">{selectedEdges.map(edge => { const other = nodeById.get(edge.from === selectedId ? edge.to : edge.from)!; return <button key={`${edge.from}-${edge.to}`} className="kg-relation" onClick={() => setSelectedId(other.id)}><span className={`kg-relation-icon ${other.kind}`}>{other.kind === 'document' ? <FileText size={17}/> : other.kind === 'person' ? <UserRound size={17}/> : <Workflow size={17}/>}</span><span><small>{edge.from === selectedId ? edge.label : `linked by · ${edge.label}`}</small><strong>{other.title}</strong><em>{edge.note}</em></span><ChevronRight size={15}/></button> })}</div><div className="kg-divider"/><div className="kg-relations-title"><strong>Connected PDFs</strong><span>{relatedDocuments.length}</span></div><div className="kg-pdf-list">{relatedDocuments.map(({ node, reason }) => <button key={node.id} className="kg-pdf-link" onClick={() => setSelectedId(node.id)}><span className="kg-relation-icon document"><FileText size={17}/></span><span><strong>{node.filename}</strong><small>{reason}</small></span><ChevronRight size={15}/></button>)}</div></aside></div>
    {search.trim() && <div className="kg-search-results" role="status">{results.length ? `${results.length} matching node${results.length === 1 ? '' : 's'}` : 'No matching nodes'}</div>}
    <div className="kg-disclaimer"><Link2 size={16}/><span>This graph uses illustrative sample links. A production graph must use verified, permission-scoped relationships from your backend.</span></div>
  </>
}
