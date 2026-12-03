import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowRight,
  ChevronRight,
  Crosshair,
  Eye,
  EyeOff,
  FileText,
  Focus,
  GitBranch,
  Maximize2,
  Minus,
  Plus,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Tag,
  UserRound,
  Workflow,
  X,
} from 'lucide-react'
import { api, ApiError, type GraphEdgeOut, type GraphNodeOut } from './api'
import './knowledge-graph.css'

type Kind = 'document' | 'person' | 'project'
type LayoutMode = 'force' | 'hierarchical' | 'radial'
type Point = { x: number; y: number }
type LayoutNode = GraphNodeOut & { kind: Kind; x: number; y: number }

const WORLD_W = 1000
const WORLD_H = 600
const NODE_MIN_X = 85
const NODE_MAX_X = 915
const NODE_MIN_Y = 85
const NODE_MAX_Y = 535
const MIN_ZOOM = 0.35
const MAX_ZOOM = 2.5

const kindLabel: Record<Kind, string> = { document: 'Artifact', person: 'Person', project: 'Entity' }

function classifyKind(entityType: string): Kind {
  const t = entityType.toUpperCase()
  if (t === 'STUDENT' || t === 'FACULTY' || t === 'PERSON') return 'person'
  if (t === 'PAPER' || t === 'PATENT' || t === 'GRANT' || t === 'DOCUMENT') return 'document'
  return 'project'
}

function clamp(value: number, min: number, max: number) {
  return Math.max(min, Math.min(max, value))
}

function shortNodeId(id: string): string {
  const clean = id.replace(/^doc:/, '')
  return clean.length > 8 ? `#${clean.slice(0, 6)}` : `#${clean}`
}

function computeForceLayout(rawNodes: GraphNodeOut[], rawEdges: GraphEdgeOut[]): Record<string, Point> {
  const n = rawNodes.length
  if (!n) return {}
  if (n === 1) return { [rawNodes[0].id]: { x: 500, y: 310 } }
  if (n === 2) {
    return {
      [rawNodes[0].id]: { x: 330, y: 310 },
      [rawNodes[1].id]: { x: 670, y: 310 },
    }
  }

  const nodeIds = rawNodes.map(node => node.id)
  const idToIndex = new Map(nodeIds.map((id, idx) => [id, idx]))
  const adj: number[][] = Array.from({ length: n }, () => [])
  const edgePairs: [number, number][] = []

  for (const edge of rawEdges) {
    const a = idToIndex.get(edge.source)
    const b = idToIndex.get(edge.target)
    if (a === undefined || b === undefined || a === b) continue
    adj[a].push(b)
    adj[b].push(a)
    edgePairs.push([a, b])
  }

  const visited = new Uint8Array(n)
  const components: number[][] = []
  for (let i = 0; i < n; i++) {
    if (visited[i]) continue
    const comp: number[] = []
    const queue = [i]
    visited[i] = 1
    while (queue.length) {
      const cur = queue.shift()!
      comp.push(cur)
      const neighbors = [...adj[cur]].sort((a, b) => adj[b].length - adj[a].length || a - b)
      for (const nxt of neighbors) {
        if (!visited[nxt]) {
          visited[nxt] = 1
          queue.push(nxt)
        }
      }
    }
    comp.sort((a, b) => adj[b].length - adj[a].length || a - b)
    components.push(comp)
  }
  components.sort((a, b) => b.length - a.length)

  const posX = new Float64Array(n)
  const posY = new Float64Array(n)
  const compCount = components.length
  const cols = Math.ceil(Math.sqrt(compCount))
  const rows = Math.ceil(compCount / cols)

  components.forEach((comp, cIdx) => {
    const col = cIdx % cols
    const row = Math.floor(cIdx / cols)
    const cellW = (NODE_MAX_X - NODE_MIN_X) / cols
    const cellH = (NODE_MAX_Y - NODE_MIN_Y) / rows
    const cx = NODE_MIN_X + cellW * (col + 0.5)
    const cy = NODE_MIN_Y + cellH * (row + 0.5)

    if (comp.length === 1) {
      posX[comp[0]] = cx
      posY[comp[0]] = cy
      return
    }

    const rx = Math.max(85, Math.min(340, cellW * 0.4))
    const ry = Math.max(65, Math.min(200, cellH * 0.4))
    comp.forEach((nodeIdx, idx) => {
      const angle = (idx / comp.length) * Math.PI * 2 - Math.PI / 2
      const ring = comp.length > 8 && idx === 0 ? 0.15 : comp.length > 10 && idx % 2 === 1 ? 0.68 : 1
      posX[nodeIdx] = cx + Math.cos(angle) * rx * ring
      posY[nodeIdx] = cy + Math.sin(angle) * ry * ring
    })
  })

  const area = (NODE_MAX_X - NODE_MIN_X) * (NODE_MAX_Y - NODE_MIN_Y)
  const idealDist = clamp(Math.sqrt(area / n) * 0.92, 125, 240)
  const dispX = new Float64Array(n)
  const dispY = new Float64Array(n)
  const iterations = 150

  for (let iter = 0; iter < iterations; iter++) {
    dispX.fill(0)
    dispY.fill(0)
    const temp = 48 * (1 - iter / iterations) + 1.5

    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        let dx = posX[i] - posX[j]
        let dy = posY[i] - posY[j]
        if (Math.abs(dx) < 0.01 && Math.abs(dy) < 0.01) {
          dx = ((i % 3) - 1) * 1.7 || 1.3
          dy = ((j % 3) - 1) * 1.3 || -1.1
        }
        const dist = Math.hypot(dx * 0.72, dy * 1.15) || 1
        const rep = (idealDist * idealDist) / dist
        const ux = dx / dist
        const uy = dy / dist
        dispX[i] += ux * rep
        dispY[i] += uy * rep
        dispX[j] -= ux * rep
        dispY[j] -= uy * rep
      }
    }

    for (const [a, b] of edgePairs) {
      const dx = posX[a] - posX[b]
      const dy = posY[a] - posY[b]
      const dist = Math.hypot(dx, dy) || 1
      const att = (dist * dist) / idealDist
      const ux = dx / dist
      const uy = dy / dist
      dispX[a] -= ux * att
      dispY[a] -= uy * att
      dispX[b] += ux * att
      dispY[b] += uy * att
    }

    for (let i = 0; i < n; i++) {
      const gravity = adj[i].length === 0 ? 0.14 : 0.07
      dispX[i] += (500 - posX[i]) * gravity
      dispY[i] += (310 - posY[i]) * gravity

      const mag = Math.hypot(dispX[i], dispY[i]) || 1
      const step = Math.min(mag, temp)
      posX[i] = clamp(posX[i] + (dispX[i] / mag) * step, NODE_MIN_X, NODE_MAX_X)
      posY[i] = clamp(posY[i] + (dispY[i] / mag) * step, NODE_MIN_Y, NODE_MAX_Y)
    }
  }

  // Rectangular card collision-avoidance pass
  const minW = n > 24 ? 142 : n > 16 ? 162 : 178
  const minH = n > 24 ? 72 : n > 16 ? 82 : 90
  for (let pass = 0; pass < 45; pass++) {
    let moved = false
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        let dx = posX[i] - posX[j]
        let dy = posY[i] - posY[j]
        if (Math.abs(dx) < 0.1 && Math.abs(dy) < 0.1) {
          dx = i % 2 === 0 ? 1 : -1
          dy = j % 2 === 0 ? 1 : -1
        }
        const overlapX = minW - Math.abs(dx)
        const overlapY = minH - Math.abs(dy)
        if (overlapX > 0 && overlapY > 0) {
          moved = true
          if (overlapX / minW < overlapY / minH) {
            const push = (overlapX * 0.52) * (dx >= 0 ? 1 : -1)
            posX[i] = clamp(posX[i] + push, NODE_MIN_X, NODE_MAX_X)
            posX[j] = clamp(posX[j] - push, NODE_MIN_X, NODE_MAX_X)
          } else {
            const push = (overlapY * 0.52) * (dy >= 0 ? 1 : -1)
            posY[i] = clamp(posY[i] + push, NODE_MIN_Y, NODE_MAX_Y)
            posY[j] = clamp(posY[j] - push, NODE_MIN_Y, NODE_MAX_Y)
          }
        }
      }
    }
    if (!moved) break
  }

  const out: Record<string, Point> = {}
  for (let i = 0; i < n; i++) {
    out[nodeIds[i]] = { x: Math.round(posX[i]), y: Math.round(posY[i]) }
  }
  return out
}

function computeHierarchicalLayout(rawNodes: GraphNodeOut[], rawEdges: GraphEdgeOut[]): Record<string, Point> {
  if (!rawNodes.length) return {}
  const degree = new Map<string, number>()
  for (const e of rawEdges) {
    degree.set(e.source, (degree.get(e.source) ?? 0) + 1)
    degree.set(e.target, (degree.get(e.target) ?? 0) + 1)
  }

  const layers: Record<Kind, GraphNodeOut[]> = { person: [], document: [], project: [] }
  for (const node of rawNodes) {
    layers[classifyKind(node.type)].push(node)
  }
  const activeKinds = (['person', 'document', 'project'] as Kind[]).filter(k => layers[k].length > 0)
  const out: Record<string, Point> = {}

  activeKinds.forEach((kind, layerIdx) => {
    const list = layers[kind].sort((a, b) => (degree.get(b.id) ?? 0) - (degree.get(a.id) ?? 0) || a.label.localeCompare(b.label))
    const cols = Math.max(1, Math.min(list.length, 6))
    const subRows = Math.ceil(list.length / cols)
    const bandTop = NODE_MIN_Y + (layerIdx / Math.max(1, activeKinds.length)) * (NODE_MAX_Y - NODE_MIN_Y)
    const bandH = (NODE_MAX_Y - NODE_MIN_Y) / Math.max(1, activeKinds.length)

    list.forEach((node, idx) => {
      const col = idx % cols
      const row = Math.floor(idx / cols)
      const countInRow = row === subRows - 1 ? list.length - row * cols : cols
      const xSpan = NODE_MAX_X - NODE_MIN_X
      const x = countInRow === 1 ? 500 : NODE_MIN_X + (col + 0.5) * (xSpan / countInRow)
      const y = bandTop + ((row + 0.5) / Math.max(1, subRows)) * Math.max(85, bandH * 0.9)
      out[node.id] = { x: Math.round(x), y: Math.round(clamp(y, NODE_MIN_Y, NODE_MAX_Y)) }
    })
  })
  return out
}

function computeRadialLayout(rawNodes: GraphNodeOut[], rawEdges: GraphEdgeOut[], centerId?: string | null): Record<string, Point> {
  if (!rawNodes.length) return {}
  if (rawNodes.length === 1) return { [rawNodes[0].id]: { x: 500, y: 310 } }

  const adj = new Map<string, string[]>()
  for (const n of rawNodes) adj.set(n.id, [])
  for (const e of rawEdges) {
    if (adj.has(e.source) && adj.has(e.target)) {
      adj.get(e.source)!.push(e.target)
      adj.get(e.target)!.push(e.source)
    }
  }

  let root = centerId && adj.has(centerId) ? centerId : rawNodes[0].id
  if (!centerId || !adj.has(centerId)) {
    root = [...rawNodes].sort((a, b) => (adj.get(b.id)?.length ?? 0) - (adj.get(a.id)?.length ?? 0))[0].id
  }

  const dist = new Map<string, number>([[root, 0]])
  const queue = [root]
  while (queue.length) {
    const cur = queue.shift()!
    const d = dist.get(cur)!
    for (const nxt of adj.get(cur) ?? []) {
      if (!dist.has(nxt)) {
        dist.set(nxt, d + 1)
        queue.push(nxt)
      }
    }
  }

  const maxReached = Math.max(1, ...Array.from(dist.values()))
  const rings = new Map<number, GraphNodeOut[]>()
  for (const node of rawNodes) {
    const r = dist.get(node.id) ?? maxReached + 1
    if (!rings.has(r)) rings.set(r, [])
    rings.get(r)!.push(node)
  }

  const out: Record<string, Point> = {}
  const maxRing = Math.max(1, ...Array.from(rings.keys()))
  for (const [rIdx, group] of rings.entries()) {
    if (rIdx === 0 && group.length === 1) {
      out[group[0].id] = { x: 500, y: 310 }
      continue
    }
    const rx = (rIdx / maxRing) * 390
    const ry = (rIdx / maxRing) * 225
    group.forEach((node, idx) => {
      const angle = (idx / group.length) * Math.PI * 2 - Math.PI / 2
      out[node.id] = {
        x: Math.round(clamp(500 + Math.cos(angle) * rx, NODE_MIN_X, NODE_MAX_X)),
        y: Math.round(clamp(310 + Math.sin(angle) * ry, NODE_MIN_Y, NODE_MAX_Y)),
      }
    })
  }
  return out
}

function computeLayout(
  mode: LayoutMode,
  rawNodes: GraphNodeOut[],
  rawEdges: GraphEdgeOut[],
  centerId?: string | null,
): Record<string, Point> {
  if (mode === 'hierarchical') return computeHierarchicalLayout(rawNodes, rawEdges)
  if (mode === 'radial') return computeRadialLayout(rawNodes, rawEdges, centerId)
  return computeForceLayout(rawNodes, rawEdges)
}

function edgeCurve(a: LayoutNode, b: LayoutNode, indexInPair: number, totalInPair: number) {
  const middle = (a.x + b.x) / 2
  let c1x = middle
  let c1y = a.y
  let c2x = middle
  let c2y = b.y

  if (totalInPair > 1) {
    const dx = b.x - a.x
    const dy = b.y - a.y
    const len = Math.hypot(dx, dy) || 1
    const nx = -dy / len
    const ny = dx / len
    const offset = (indexInPair - (totalInPair - 1) / 2) * 38
    c1x += nx * offset
    c1y += ny * offset
    c2x += nx * offset
    c2y += ny * offset
  }

  const d = `M ${a.x} ${a.y} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${b.x} ${b.y}`
  const midX = 0.125 * a.x + 0.375 * c1x + 0.375 * c2x + 0.125 * b.x
  const midY = 0.125 * a.y + 0.375 * c1y + 0.375 * c2y + 0.125 * b.y
  return { d, midX, midY }
}

function formatRelationType(type: string) {
  return type.replace(/_/g, ' ')
}

type KnowledgeGraphProps = {
  token: string
  onOpenDocumentId: (docId: string) => void
  onAddDocumentsToAssistant?: (docIds: string[]) => void
  focusDocumentId?: string | null
  onNotice?: (message: string) => void
}

export default function KnowledgeGraph({
  token,
  onOpenDocumentId,
  onAddDocumentsToAssistant,
  focusDocumentId,
  onNotice,
}: KnowledgeGraphProps) {
  const [rawNodes, setRawNodes] = useState<GraphNodeOut[]>([])
  const [edges, setEdges] = useState<GraphEdgeOut[]>([])
  const [positions, setPositions] = useState<Record<string, Point>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  // Separate Hover (temporary) vs Selection (persistent)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null)
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [hoveredEdgeId, setHoveredEdgeId] = useState<string | null>(null)

  const [draggingId, setDraggingId] = useState<string | null>(null)
  const [isPanning, setIsPanning] = useState(false)
  const [isTidying, setIsTidying] = useState(false)

  // Pan & Zoom state
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState<Point>({ x: 0, y: 0 })

  // Toolbar controls
  const [layoutMode, setLayoutMode] = useState<LayoutMode>('force')
  const [showLabels, setShowLabels] = useState(true)
  const [showSuggested, setShowSuggested] = useState(true)
  const [showDisconnected, setShowDisconnected] = useState(true)
  const [reloadTick, setReloadTick] = useState(0)

  const viewportRef = useRef<HTMLDivElement | null>(null)
  const hoverTimerRef = useRef<number | null>(null)
  const tidyTimerRef = useRef<number | null>(null)
  const didDragRef = useRef(false)
  const panRef = useRef(pan)
  const zoomRef = useRef(zoom)
  panRef.current = pan
  zoomRef.current = zoom

  const centerGraphInViewport = useCallback((targetZoom = 1, nodePositions?: Record<string, Point>) => {
    const vp = viewportRef.current
    if (!vp) return
    const rect = vp.getBoundingClientRect()
    if (!rect.width || !rect.height) return

    const pts = nodePositions ? Object.values(nodePositions) : []
    if (!pts.length) {
      setZoom(targetZoom)
      setPan({
        x: Math.round((rect.width - WORLD_W * targetZoom) / 2),
        y: Math.round((rect.height - WORLD_H * targetZoom) / 2),
      })
      return
    }

    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity
    for (const p of pts) {
      if (p.x < minX) minX = p.x
      if (p.x > maxX) maxX = p.x
      if (p.y < minY) minY = p.y
      if (p.y > maxY) maxY = p.y
    }
    const padX = 110
    const padY = 85
    const boxW = Math.max(220, maxX - minX + padX * 2)
    const boxH = Math.max(180, maxY - minY + padY * 2)
    const fitZ = clamp(Math.min((rect.width - 48) / boxW, (rect.height - 48) / boxH), MIN_ZOOM, 1.45)
    const finalZ = targetZoom === -1 ? +fitZ.toFixed(2) : targetZoom
    const cx = (minX + maxX) / 2
    const cy = (minY + maxY) / 2
    setZoom(finalZ)
    setPan({
      x: Math.round(rect.width / 2 - cx * finalZ),
      y: Math.round(rect.height / 2 - cy * finalZ),
    })
  }, [])

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError('')
    api.getGraph(token, { depth: 2, max_nodes: 120 })
      .then(res => {
        if (cancelled) return
        setRawNodes(res.nodes)
        setEdges(res.edges)
        const initialPos = computeLayout(layoutMode, res.nodes, res.edges)
        setPositions(initialPos)
        setHoveredId(null)
        setHoveredEdgeId(null)
        window.requestAnimationFrame(() => centerGraphInViewport(-1, initialPos))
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

  useEffect(() => {
    return () => {
      if (hoverTimerRef.current !== null) window.clearTimeout(hoverTimerRef.current)
      if (tidyTimerRef.current !== null) window.clearTimeout(tidyTimerRef.current)
    }
  }, [])

  useEffect(() => {
    if (!focusDocumentId || !edges.length) return
    const matchEdge = edges.find(e => e.evidence.some(ev => ev.document_id === focusDocumentId))
    if (matchEdge) {
      setSelectedEdgeId(null)
      setSelectedId(matchEdge.source)
    }
  }, [focusDocumentId, edges])

  // Filtered edges & nodes based on toolbar toggles (preserving unified graph)
  const visibleEdges = useMemo(
    () => (showSuggested ? edges : edges.filter(e => e.status === 'CONFIRMED')),
    [edges, showSuggested],
  )

  const connectedNodeIds = useMemo(() => {
    const s = new Set<string>()
    for (const e of visibleEdges) {
      s.add(e.source)
      s.add(e.target)
    }
    return s
  }, [visibleEdges])

  const visibleRawNodes = useMemo(
    () => (showDisconnected ? rawNodes : rawNodes.filter(n => connectedNodeIds.has(n.id))),
    [rawNodes, showDisconnected, connectedNodeIds],
  )

  const nodes = useMemo<LayoutNode[]>(() => {
    return visibleRawNodes.map((node, index) => {
      const pos = positions[node.id] ?? {
        x: 500 + Math.cos((index / Math.max(1, visibleRawNodes.length)) * Math.PI * 2) * 200,
        y: 310 + Math.sin((index / Math.max(1, visibleRawNodes.length)) * Math.PI * 2) * 140,
      }
      return {
        ...node,
        kind: classifyKind(node.type),
        x: pos.x,
        y: pos.y,
      }
    })
  }, [visibleRawNodes, positions])

  const nodeById = useMemo(() => new Map(nodes.map(n => [n.id, n])), [nodes])
  const edgeById = useMemo(() => new Map(visibleEdges.map(e => [e.id, e])), [visibleEdges])

  // Precomputed O(1) adjacency lookup for flicker-free, fast hover highlighting
  const { nodeEdgesMap, adjacencyMap } = useMemo(() => {
    const edgeMap = new Map<string, GraphEdgeOut[]>()
    const adj = new Map<string, Set<string>>()
    for (const n of nodes) {
      edgeMap.set(n.id, [])
      adj.set(n.id, new Set())
    }
    for (const e of visibleEdges) {
      if (!nodeById.has(e.source) || !nodeById.has(e.target)) continue
      edgeMap.get(e.source)?.push(e)
      edgeMap.get(e.target)?.push(e)
      adj.get(e.source)?.add(e.target)
      adj.get(e.target)?.add(e.source)
    }
    return { nodeEdgesMap: edgeMap, adjacencyMap: adj }
  }, [nodes, visibleEdges, nodeById])

  const hoveredNode = hoveredId ? nodeById.get(hoveredId) ?? null : null
  const hoveredEdge = hoveredEdgeId ? edgeById.get(hoveredEdgeId) ?? null : null
  const selectedNode = selectedId ? nodeById.get(selectedId) ?? null : null
  const selectedEdge = selectedEdgeId ? edgeById.get(selectedEdgeId) ?? null : null

  const hoveredNeighborIds = useMemo(
    () => (hoveredId ? adjacencyMap.get(hoveredId) ?? new Set<string>() : new Set<string>()),
    [hoveredId, adjacencyMap],
  )

  const edgeGeometries = useMemo(() => {
    const pairBuckets = new Map<string, GraphEdgeOut[]>()
    for (const edge of visibleEdges) {
      const key = edge.source < edge.target ? `${edge.source}::${edge.target}` : `${edge.target}::${edge.source}`
      const list = pairBuckets.get(key)
      if (list) list.push(edge)
      else pairBuckets.set(key, [edge])
    }

    const result = new Map<string, { d: string; midX: number; midY: number }>()
    for (const edge of visibleEdges) {
      const a = nodeById.get(edge.source)
      const b = nodeById.get(edge.target)
      if (!a || !b) continue
      const key = edge.source < edge.target ? `${edge.source}::${edge.target}` : `${edge.target}::${edge.source}`
      const bucket = pairBuckets.get(key) ?? [edge]
      result.set(edge.id, edgeCurve(a, b, bucket.indexOf(edge), bucket.length))
    }
    return result
  }, [visibleEdges, nodeById])

  // Hover handlers with 130ms grace timer to prevent flickering
  const cancelHoverClear = useCallback(() => {
    if (hoverTimerRef.current !== null) {
      window.clearTimeout(hoverTimerRef.current)
      hoverTimerRef.current = null
    }
  }, [])

  const scheduleHoverClear = useCallback(() => {
    cancelHoverClear()
    hoverTimerRef.current = window.setTimeout(() => {
      setHoveredId(null)
      setHoveredEdgeId(null)
    }, 130)
  }, [cancelHoverClear])

  const handleNodeEnter = useCallback((id: string) => {
    if (draggingId || isPanning) return
    cancelHoverClear()
    setHoveredEdgeId(null)
    setHoveredId(id)
  }, [cancelHoverClear, draggingId, isPanning])

  const handleEdgeEnter = useCallback((id: string) => {
    if (draggingId || isPanning) return
    cancelHoverClear()
    setHoveredId(null)
    setHoveredEdgeId(id)
  }, [cancelHoverClear, draggingId, isPanning])

  // Cursor-centred wheel zoom & trackpad pan
  const applyZoomAroundPoint = useCallback((nextZoomRaw: number, clientX?: number, clientY?: number) => {
    const vp = viewportRef.current
    const oldZoom = zoomRef.current
    const newZoom = clamp(+nextZoomRaw.toFixed(3), MIN_ZOOM, MAX_ZOOM)
    if (newZoom === oldZoom || !vp) {
      setZoom(newZoom)
      return
    }
    const rect = vp.getBoundingClientRect()
    const anchorX = clientX !== undefined ? clientX - rect.left : rect.width / 2
    const anchorY = clientY !== undefined ? clientY - rect.top : rect.height / 2
    const oldPan = panRef.current
    const worldX = (anchorX - oldPan.x) / oldZoom
    const worldY = (anchorY - oldPan.y) / oldZoom
    setZoom(newZoom)
    setPan({
      x: Math.round(anchorX - worldX * newZoom),
      y: Math.round(anchorY - worldY * newZoom),
    })
  }, [])

  useEffect(() => {
    const vp = viewportRef.current
    if (!vp) return
    const handleWheel = (e: WheelEvent) => {
      e.preventDefault()
      // Trackpad two-finger horizontal/vertical pan vs wheel/pinch zoom
      if (!e.ctrlKey && (Math.abs(e.deltaX) > 2 || e.shiftKey)) {
        setPan(prev => ({
          x: Math.round(prev.x - (e.shiftKey ? e.deltaY : e.deltaX)),
          y: Math.round(prev.y - (e.shiftKey ? 0 : e.deltaY)),
        }))
        return
      }
      const factor = e.ctrlKey ? 1 - e.deltaY * 0.008 : e.deltaY < 0 ? 1.1 : 0.91
      applyZoomAroundPoint(zoomRef.current * factor, e.clientX, e.clientY)
    }
    vp.addEventListener('wheel', handleWheel, { passive: false })
    return () => vp.removeEventListener('wheel', handleWheel)
  }, [applyZoomAroundPoint])

  // Pinch-to-zoom & 1-finger touch panning
  const activeTouchesRef = useRef<Map<number, Point>>(new Map())
  const pinchStartDistRef = useRef<number | null>(null)
  const pinchStartZoomRef = useRef<number>(1)

  const handleViewportPointerDown = useCallback((event: React.PointerEvent<HTMLDivElement>) => {
    if (event.pointerType === 'touch') {
      activeTouchesRef.current.set(event.pointerId, { x: event.clientX, y: event.clientY })
      if (activeTouchesRef.current.size === 2) {
        const pts = Array.from(activeTouchesRef.current.values())
        pinchStartDistRef.current = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y)
        pinchStartZoomRef.current = zoomRef.current
        return
      }
    }
    if (event.button !== 0 && event.pointerType === 'mouse') return
    const target = event.target as HTMLElement
    if (target.closest('.kg-node-wrap') || target.closest('.kg-edge-hit')) return

    const startClientX = event.clientX
    const startClientY = event.clientY
    const startPan = panRef.current
    let moved = false
    setIsPanning(true)

    const handleMove = (moveEvent: PointerEvent) => {
      if (moveEvent.pointerType === 'touch' && activeTouchesRef.current.size >= 2) {
        activeTouchesRef.current.set(moveEvent.pointerId, { x: moveEvent.clientX, y: moveEvent.clientY })
        const pts = Array.from(activeTouchesRef.current.values())
        if (pts.length === 2 && pinchStartDistRef.current) {
          const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y)
          const midX = (pts[0].x + pts[1].x) / 2
          const midY = (pts[0].y + pts[1].y) / 2
          applyZoomAroundPoint(pinchStartZoomRef.current * (dist / pinchStartDistRef.current), midX, midY)
        }
        return
      }
      const dx = moveEvent.clientX - startClientX
      const dy = moveEvent.clientY - startClientY
      if (!moved && Math.hypot(dx, dy) > 3) moved = true
      setPan({ x: Math.round(startPan.x + dx), y: Math.round(startPan.y + dy) })
    }

    const handleUp = (upEvent: PointerEvent) => {
      activeTouchesRef.current.delete(upEvent.pointerId)
      if (activeTouchesRef.current.size < 2) pinchStartDistRef.current = null
      window.removeEventListener('pointermove', handleMove)
      window.removeEventListener('pointerup', handleUp)
      window.removeEventListener('pointercancel', handleUp)
      setIsPanning(false)
      if (!moved) {
        setHoveredId(null)
        setHoveredEdgeId(null)
      }
    }

    window.addEventListener('pointermove', handleMove)
    window.addEventListener('pointerup', handleUp)
    window.addEventListener('pointercancel', handleUp)
  }, [applyZoomAroundPoint])

  // Node dragging (preserves manual positions, does not move other nodes, suppresses click)
  const handleNodePointerDown = useCallback((event: React.PointerEvent<HTMLDivElement>, node: LayoutNode) => {
    if (event.button !== 0 && event.pointerType === 'mouse') return
    event.stopPropagation()

    const startClientX = event.clientX
    const startClientY = event.clientY
    const startX = node.x
    const startY = node.y
    let moved = false
    didDragRef.current = false

    const handleMove = (moveEvent: PointerEvent) => {
      const dxPx = moveEvent.clientX - startClientX
      const dyPx = moveEvent.clientY - startClientY
      if (!moved && Math.hypot(dxPx, dyPx) < 4) return

      if (!moved) {
        moved = true
        didDragRef.current = true
        setIsTidying(false)
        setDraggingId(node.id)
        cancelHoverClear()
        setHoveredId(null)
        setHoveredEdgeId(null)
      }

      const z = zoomRef.current
      const nextX = clamp(startX + dxPx / z, -400, WORLD_W + 400)
      const nextY = clamp(startY + dyPx / z, -300, WORLD_H + 300)
      setPositions(prev => ({
        ...prev,
        [node.id]: { x: nextX, y: nextY },
      }))
    }

    const handleUp = () => {
      window.removeEventListener('pointermove', handleMove)
      window.removeEventListener('pointerup', handleUp)
      window.removeEventListener('pointercancel', handleUp)
      setDraggingId(null)
      if (moved) {
        window.setTimeout(() => {
          didDragRef.current = false
        }, 0)
      }
    }

    window.addEventListener('pointermove', handleMove)
    window.addEventListener('pointerup', handleUp)
    window.addEventListener('pointercancel', handleUp)
  }, [cancelHoverClear])

  const applyLayoutMode = useCallback((mode: LayoutMode) => {
    setLayoutMode(mode)
    if (!rawNodes.length) return
    setIsTidying(true)
    const nextPos = computeLayout(mode, rawNodes, visibleEdges, selectedId)
    setPositions(nextPos)
    if (tidyTimerRef.current !== null) window.clearTimeout(tidyTimerRef.current)
    tidyTimerRef.current = window.setTimeout(() => setIsTidying(false), 450)
  }, [rawNodes, visibleEdges, selectedId])

  const handleFocusSelected = useCallback(() => {
    if (!selectedNode || !viewportRef.current) return
    const rect = viewportRef.current.getBoundingClientRect()
    const targetZ = Math.max(zoomRef.current, 1.2)
    setZoom(targetZ)
    setPan({
      x: Math.round(rect.width / 2 - selectedNode.x * targetZ),
      y: Math.round(rect.height / 2 - selectedNode.y * targetZ),
    })
  }, [selectedNode])

  const hoverActive = !draggingId && !isPanning && (hoveredId !== null || hoveredEdge !== null)
  const zoomTierClass = zoom < 0.72 ? 'zoom-low' : zoom >= 1.15 ? 'zoom-high' : 'zoom-mid'

  function nodeClass(node: LayoutNode) {
    const isHoveredNode = hoveredId === node.id
    const isNeighbor = hoveredNeighborIds.has(node.id)
    const isEdgeEndpoint = hoveredEdge !== null && (hoveredEdge.source === node.id || hoveredEdge.target === node.id)
    const isSelectedEndpoint = !hoverActive && selectedEdge !== null && (selectedEdge.source === node.id || selectedEdge.target === node.id)
    const isBright = isHoveredNode || isNeighbor || isEdgeEndpoint || isSelectedEndpoint
    const isDimmedByHover = hoverActive && !isBright

    return [
      'kg-node',
      `kg-${node.kind}`,
      node.id === selectedId ? 'is-selected' : '',
      isHoveredNode ? 'is-hovered-node' : '',
      isNeighbor ? 'is-neighbor' : '',
      isEdgeEndpoint || isSelectedEndpoint ? 'is-edge-endpoint' : '',
      draggingId === node.id ? 'is-dragging' : '',
      isDimmedByHover ? 'is-dimmed' : '',
    ].filter(Boolean).join(' ')
  }

  // Persistent selection panel data
  const selectedNodeEdges = useMemo(
    () => (selectedNode ? nodeEdgesMap.get(selectedNode.id) ?? [] : []),
    [selectedNode, nodeEdgesMap],
  )
  const selectedNodeEvidenceDocs = useMemo(() => {
    if (!selectedNode) return []
    return Array.from(
      new Map(
        selectedNodeEdges.flatMap(e => e.evidence.map(ev => [ev.document_id, ev] as const)),
      ).values(),
    )
  }, [selectedNode, selectedNodeEdges])

  const activeDetailEdge = selectedEdge
  const activeDetailEdgeSource = activeDetailEdge ? nodeById.get(activeDetailEdge.source) ?? null : null
  const activeDetailEdgeTarget = activeDetailEdge ? nodeById.get(activeDetailEdge.target) ?? null : null
  const activeDetailEdgeEvidence = useMemo(() => {
    if (!activeDetailEdge) return []
    return Array.from(
      new Map(
        activeDetailEdge.evidence.map(ev => [`${ev.document_id}:${ev.page}:${ev.text}`, ev] as const),
      ).values(),
    )
  }, [activeDetailEdge])

  return (
    <div className="kg-page">
      <section className="kg-canvas-area" aria-label="Interactive knowledge graph">
        {/* Compact floating graph toolbar */}
        <div className="kg-floating-top">
          <div className="kg-canvas-controls" role="toolbar" aria-label="Graph navigation and layout controls">
            <select
              className="kg-layout-select"
              aria-label="Graph layout algorithm"
              value={layoutMode}
              onChange={e => applyLayoutMode(e.target.value as LayoutMode)}
            >
              <option value="force">Force layout</option>
              <option value="hierarchical">Hierarchical</option>
              <option value="radial">Radial</option>
            </select>

            <button
              type="button"
              className={`kg-toggle-btn ${showLabels ? 'is-on' : ''}`}
              title="Toggle node and edge labels"
              onClick={() => setShowLabels(v => !v)}
            >
              <Tag size={13} />
              <span>Labels</span>
            </button>

            <button
              type="button"
              className={`kg-toggle-btn ${showSuggested ? 'is-on' : ''}`}
              title="Toggle suggested relationships"
              onClick={() => setShowSuggested(v => !v)}
            >
              <GitBranch size={13} />
              <span>Suggested</span>
            </button>

            <button
              type="button"
              className={`kg-toggle-btn ${showDisconnected ? 'is-on' : ''}`}
              title="Toggle disconnected nodes"
              onClick={() => setShowDisconnected(v => !v)}
            >
              {showDisconnected ? <Eye size={13} /> : <EyeOff size={13} />}
              <span>Isolated</span>
            </button>

            <span className="kg-ctrl-sep" aria-hidden="true" />

            <button aria-label="Zoom out" title="Zoom out" disabled={zoom <= MIN_ZOOM} onClick={() => applyZoomAroundPoint(zoom - 0.15)}>
              <Minus size={15} />
            </button>
            <span className="kg-zoom-pct">{Math.round(zoom * 100)}%</span>
            <button aria-label="Zoom in" title="Zoom in" disabled={zoom >= MAX_ZOOM} onClick={() => applyZoomAroundPoint(zoom + 0.15)}>
              <Plus size={15} />
            </button>

            <button aria-label="Fit graph to screen" title="Fit graph to screen" onClick={() => centerGraphInViewport(-1, positions)}>
              <Maximize2 size={14} />
            </button>
            <button aria-label="Reset zoom" title="Reset zoom (100%)" onClick={() => centerGraphInViewport(1, positions)}>
              <Focus size={14} />
            </button>
            <button aria-label="Reset layout" title="Reset layout" onClick={() => applyLayoutMode(layoutMode)}>
              <RotateCcw size={14} />
            </button>
            <button aria-label="Focus selected node" title="Focus selected node" disabled={!selectedNode} onClick={handleFocusSelected}>
              <Crosshair size={14} />
            </button>
            <button aria-label="Refresh graph" title="Reload graph from server" onClick={() => setReloadTick(t => t + 1)}>
              <RefreshCw size={14} />
            </button>
          </div>
        </div>

        {/* Interactive pan/zoom viewport */}
        <div
          ref={viewportRef}
          className={`kg-viewport ${isPanning ? 'is-panning' : ''}`}
          onPointerDown={handleViewportPointerDown}
          onMouseLeave={scheduleHoverClear}
        >
          {loading ? (
            <div className="kg-empty-state"><strong>Loading knowledge graph…</strong><p>Fetching connected entities and relationships.</p></div>
          ) : error ? (
            <div className="kg-empty-state"><strong>Could not load graph</strong><p>{error}</p></div>
          ) : !nodes.length ? (
            <div className="kg-empty-state"><strong>No graph entities yet</strong><p>Upload and process documents in Upload lab to build entity and relationship links.</p></div>
          ) : (
            <div
              className={`kg-world ${zoomTierClass} ${showLabels ? '' : 'labels-hidden'} ${draggingId ? 'is-dragging' : ''} ${isTidying ? 'is-tidying' : ''}`}
              style={{
                width: `${WORLD_W}px`,
                height: `${WORLD_H}px`,
                transform: `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${zoom})`,
                transformOrigin: '0 0',
              }}
            >
              <svg className="kg-edges" viewBox={`0 0 ${WORLD_W} ${WORLD_H}`} preserveAspectRatio="none" aria-hidden="true">
                <defs>
                  <marker id="kg-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                    <path d="M 0 0 L 10 5 L 0 10 z" fill="#8caa98" />
                  </marker>
                  <marker id="kg-arrow-active" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                    <path d="M 0 0 L 10 5 L 0 10 z" fill="#1f5c4b" />
                  </marker>
                </defs>
                {visibleEdges.map(edge => {
                  const geom = edgeGeometries.get(edge.id)
                  if (!geom) return null

                  const isHoveredEdge = hoveredEdgeId === edge.id
                  const isSelectedEdge = !hoverActive && selectedEdgeId === edge.id
                  const isConnectedToHoveredNode = hoveredId !== null && (edge.source === hoveredId || edge.target === hoveredId)
                  const isConnectedToSelected = !hoverActive && selectedId !== null && (edge.source === selectedId || edge.target === selectedId)
                  const isActive = isHoveredEdge || isSelectedEdge || isConnectedToHoveredNode || isConnectedToSelected
                  const isDimmed = hoverActive && !isHoveredEdge && !isConnectedToHoveredNode
                  const isConfirmed = edge.status === 'CONFIRMED'
                  const showEdgeLabel = isHoveredEdge || isSelectedEdge || (zoom >= 1.15 && showLabels && !hoverActive)

                  return (
                    <g key={edge.id}>
                      <path
                        className={`kg-edge ${isConfirmed ? 'is-confirmed' : 'is-suggested'} ${isActive ? 'is-active' : ''} ${isHoveredEdge || isSelectedEdge ? 'is-edge-hovered' : ''} ${isDimmed ? 'is-dimmed' : ''}`}
                        d={geom.d}
                        markerEnd={isActive ? 'url(#kg-arrow-active)' : 'url(#kg-arrow)'}
                      />
                      <path
                        className="kg-edge-hit"
                        d={geom.d}
                        onMouseEnter={() => handleEdgeEnter(edge.id)}
                        onMouseLeave={scheduleHoverClear}
                        onClick={e => {
                          e.stopPropagation()
                          setSelectedId(null)
                          setSelectedEdgeId(prev => (prev === edge.id ? null : edge.id))
                        }}
                      />
                      {showEdgeLabel && (
                        <g transform={`translate(${geom.midX}, ${geom.midY})`} className="kg-edge-label-group">
                          <rect x="-52" y="-10" width="104" height="20" rx="6" className="kg-edge-label-bg" />
                          <text textAnchor="middle" dominantBaseline="central" className="kg-edge-label-text">
                            {formatRelationType(edge.type)}
                          </text>
                        </g>
                      )}
                    </g>
                  )
                })}
              </svg>

              {nodes.map(node => {
                const isHovered = hoveredId === node.id
                const isConnectedHighlight = hoveredNeighborIds.has(node.id)
                  || (hoveredEdge !== null && (hoveredEdge.source === node.id || hoveredEdge.target === node.id))

                return (
                  <div
                    key={node.id}
                    className={`kg-node-wrap ${isHovered ? 'is-hovered' : ''} ${isConnectedHighlight ? 'is-highlighted' : ''} ${draggingId === node.id ? 'is-dragging' : ''}`}
                    style={{ left: `${node.x}px`, top: `${node.y}px` }}
                    onMouseEnter={() => handleNodeEnter(node.id)}
                    onMouseLeave={scheduleHoverClear}
                    onPointerDown={event => handleNodePointerDown(event, node)}
                  >
                    <button
                      type="button"
                      className={nodeClass(node)}
                      onClick={() => {
                        if (didDragRef.current) {
                          didDragRef.current = false
                          return
                        }
                        setSelectedEdgeId(null)
                        setSelectedId(prev => (prev === node.id ? null : node.id))
                      }}
                      aria-pressed={selectedId === node.id}
                      aria-label={`${node.label}, ${node.type}`}
                    >
                      <span className="kg-node-icon">
                        {node.kind === 'document' ? <FileText size={18} /> : node.kind === 'person' ? <UserRound size={18} /> : <Workflow size={19} />}
                      </span>
                      <span className="kg-node-copy">
                        <strong>{node.label}</strong>
                        <small className="kg-node-sub">{node.type} · {shortNodeId(node.id)}</small>
                      </span>
                    </button>

                    {/* Lightweight hover tooltip (never opens/replaces persistent selection) */}
                    {isHovered && !draggingId && (
                      <div className="kg-node-tooltip" role="tooltip">
                        <strong>{node.label}</strong>
                        <span>{node.type} · {kindLabel[node.kind]} · {shortNodeId(node.id)}</span>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>

        {/* Compact Legend */}
        <div className="kg-legend" aria-label="Knowledge graph legend">
          <span><i className="kg-leg-dot document" /> Artifact</span>
          <span><i className="kg-leg-dot person" /> Person</span>
          <span><i className="kg-leg-dot project" /> Entity</span>
          <span><i className="kg-leg-line solid" /> Confirmed</span>
          <span><i className="kg-leg-line dashed" /> Suggested</span>
        </div>

        {/* Persistent Node Selection Details Panel */}
        {selectedNode && (
          <aside className="kg-detail-panel" aria-label={`${selectedNode.label} details`}>
            <div className="kg-card-head">
              <span className={`kg-selected-icon ${selectedNode.kind}`}>
                {selectedNode.kind === 'document' ? <FileText size={18} /> : selectedNode.kind === 'person' ? <UserRound size={18} /> : <Workflow size={19} />}
              </span>
              <div className="kg-card-title">
                <span className="kg-kind">{selectedNode.type} · {kindLabel[selectedNode.kind]} · {shortNodeId(selectedNode.id)}</span>
                <h3>{selectedNode.label}</h3>
                <p>{selectedNodeEdges.length} connection{selectedNodeEdges.length === 1 ? '' : 's'}</p>
              </div>
              <button type="button" className="kg-panel-close" aria-label="Clear selection" onClick={() => setSelectedId(null)}>
                <X size={15} />
              </button>
            </div>

            <div className="kg-divider" />
            <div className="kg-relations-title">
              <strong>Relationships</strong>
              <span>{selectedNodeEdges.length}</span>
            </div>
            <div className="kg-relations">
              {selectedNodeEdges.map(edge => {
                const other = nodeById.get(edge.source === selectedNode.id ? edge.target : edge.source)
                if (!other) return null
                return (
                  <button
                    key={edge.id}
                    type="button"
                    className="kg-relation"
                    onClick={() => { setSelectedEdgeId(null); setSelectedId(other.id) }}
                  >
                    <span className={`kg-relation-icon ${other.kind}`}>
                      {other.kind === 'document' ? <FileText size={15} /> : other.kind === 'person' ? <UserRound size={15} /> : <Workflow size={15} />}
                    </span>
                    <span>
                      <small>{formatRelationType(edge.type)} · {edge.status} · {Math.round(edge.confidence * 100)}%</small>
                      <strong>{other.label}</strong>
                    </span>
                    <ChevronRight size={14} />
                  </button>
                )
              })}
            </div>

            {selectedNodeEvidenceDocs.length > 0 && (
              <>
                <div className="kg-divider" />
                <div className="kg-relations-title">
                  <strong>Source documents</strong>
                  <span>{selectedNodeEvidenceDocs.length}</span>
                </div>
                <div className="kg-pdf-list">
                  {selectedNodeEvidenceDocs.map(ev => (
                    <div key={`${ev.document_id}:${ev.page}`} style={{ display: 'flex', gap: 6, alignItems: 'stretch' }}>
                      <button type="button" className="kg-pdf-link" style={{ flex: 1 }} onClick={() => onOpenDocumentId(ev.document_id)}>
                        <span className="kg-relation-icon document"><FileText size={15} /></span>
                        <span>
                          <strong>Page {ev.page}</strong>
                          <small title={ev.text}>{ev.text}</small>
                        </span>
                        <ChevronRight size={14} />
                      </button>
                      {onAddDocumentsToAssistant && selectedNode.kind !== 'document' && (
                        <button
                          type="button"
                          className="kg-pdf-link"
                          title="Add this PDF to CampusVault AI"
                          style={{ width: 'auto', padding: '0 10px', background: '#e7f1ec', color: '#1a4b3d', fontWeight: 600, fontSize: 11 }}
                          onClick={() => onAddDocumentsToAssistant([ev.document_id])}
                        >
                          <Sparkles size={13} />
                          <span>Ask AI</span>
                        </button>
                      )}
                    </div>
                  ))}
                </div>
                {onAddDocumentsToAssistant && selectedNode.kind === 'document' && (
                  <button
                    type="button"
                    className="kg-pdf-link"
                    style={{ marginTop: 6, background: '#e7f1ec', color: '#1a4b3d', fontWeight: 600 }}
                    onClick={() => onAddDocumentsToAssistant([selectedNode.id.replace(/^doc:/, '')])}
                  >
                    <span className="kg-relation-icon document"><Sparkles size={15} /></span>
                    <span><strong>Ask AI about this PDF</strong></span>
                    <ChevronRight size={14} />
                  </button>
                )}
              </>
            )}
          </aside>
        )}

        {/* Persistent Edge Relationship Details Panel */}
        {activeDetailEdge && activeDetailEdgeSource && activeDetailEdgeTarget && (
          <aside className="kg-detail-panel" aria-label={`${formatRelationType(activeDetailEdge.type)} relationship details`}>
            <div className="kg-card-head">
              <span className="kg-selected-icon project"><ArrowRight size={18} /></span>
              <div className="kg-card-title">
                <span className="kg-kind">{activeDetailEdge.status} · {Math.round(activeDetailEdge.confidence * 100)}% confidence</span>
                <h3>{formatRelationType(activeDetailEdge.type)}</h3>
                <p>{activeDetailEdgeSource.label} → {activeDetailEdgeTarget.label}</p>
              </div>
              <button type="button" className="kg-panel-close" aria-label="Clear relationship selection" onClick={() => setSelectedEdgeId(null)}>
                <X size={15} />
              </button>
            </div>

            <div className="kg-divider" />
            <div className="kg-relations-title">
              <strong>Supporting evidence</strong>
              <span>{activeDetailEdgeEvidence.length}</span>
            </div>
            <div className="kg-pdf-list">
              {activeDetailEdgeEvidence.map(ev => (
                <button
                  key={`${ev.document_id}:${ev.page}:${ev.text}`}
                  type="button"
                  className="kg-pdf-link"
                  onClick={() => onOpenDocumentId(ev.document_id)}
                >
                  <span className="kg-relation-icon document"><FileText size={15} /></span>
                  <span>
                    <strong>Page {ev.page}</strong>
                    <small title={ev.text}>{ev.text}</small>
                  </span>
                  <ChevronRight size={14} />
                </button>
              ))}
            </div>
          </aside>
        )}
      </section>
    </div>
  )
}
