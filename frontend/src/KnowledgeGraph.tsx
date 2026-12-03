import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, ChevronRight, FileText, Focus, Minus, Plus, RefreshCw, Search, Sparkles, UserRound, Workflow, X } from 'lucide-react'
import { api, ApiError, type GraphEdgeOut, type GraphNodeOut } from './api'
import './knowledge-graph.css'

type Kind = 'document' | 'person' | 'project'
type Point = { x: number; y: number }
type LayoutNode = GraphNodeOut & { kind: Kind; x: number; y: number }

const WORLD_W = 1000
const WORLD_H = 600
const NODE_MIN_X = 85
const NODE_MAX_X = 915
const NODE_MIN_Y = 85
const NODE_MAX_Y = 535

const kindLabel: Record<Kind, string> = { document: 'Artifact', person: 'Person', project: 'Entity' }

function classifyKind(entityType: string): Kind {
  const t = entityType.toUpperCase()
  if (t === 'STUDENT' || t === 'FACULTY' || t === 'PERSON') return 'person'
  if (t === 'PAPER' || t === 'PATENT' || t === 'GRANT') return 'document'
  return 'project'
}

function clamp(value: number, min: number, max: number) {
  return Math.max(min, Math.min(max, value))
}

function computeTidyLayout(rawNodes: GraphNodeOut[], rawEdges: GraphEdgeOut[]): Record<string, Point> {
  const n = rawNodes.length
  if (!n) return {}
  if (n === 1) {
    return { [rawNodes[0].id]: { x: 500, y: 310 } }
  }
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

  // Group into connected components and order each component via BFS from its highest-degree hub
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

  // Deterministic topological seed: place components cleanly so connected nodes start adjacent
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

  // Force-directed relaxation (spring attraction + repulsion + mild center gravity)
  const area = (NODE_MAX_X - NODE_MIN_X) * (NODE_MAX_Y - NODE_MIN_Y)
  const idealDist = clamp(Math.sqrt(area / n) * 0.88, 115, 225)
  const dispX = new Float64Array(n)
  const dispY = new Float64Array(n)
  const iterations = 150

  for (let iter = 0; iter < iterations; iter++) {
    dispX.fill(0)
    dispY.fill(0)
    const temp = 48 * (1 - iter / iterations) + 1.5

    // Repulsion between every pair of nodes (ellipse-weighted for rectangular cards)
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        let dx = posX[i] - posX[j]
        let dy = posY[i] - posY[j]
        if (Math.abs(dx) < 0.01 && Math.abs(dy) < 0.01) {
          dx = ((i % 3) - 1) * 1.7 || 1.3
          dy = ((j % 3) - 1) * 1.3 || -1.1
        }
        // Account for rectangular card aspect (~2:1)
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

    // Spring attraction along edges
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

    // Gentle centering gravity so disconnected subgraphs stay balanced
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

  // Fit bounding box cleanly inside safe canvas margins before anti-overlap pass
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  for (let i = 0; i < n; i++) {
    if (posX[i] < minX) minX = posX[i]
    if (posX[i] > maxX) maxX = posX[i]
    if (posY[i] < minY) minY = posY[i]
    if (posY[i] > maxY) maxY = posY[i]
  }
  const spanX = Math.max(1, maxX - minX)
  const spanY = Math.max(1, maxY - minY)
  const targetW = NODE_MAX_X - NODE_MIN_X
  const targetH = NODE_MAX_Y - NODE_MIN_Y
  const scaleX = spanX > 80 ? Math.min(1.25, targetW / spanX) : 1
  const scaleY = spanY > 60 ? Math.min(1.25, targetH / spanY) : 1
  const midX = (minX + maxX) / 2
  const midY = (minY + maxY) / 2
  for (let i = 0; i < n; i++) {
    posX[i] = clamp(500 + (posX[i] - midX) * scaleX, NODE_MIN_X, NODE_MAX_X)
    posY[i] = clamp(310 + (posY[i] - midY) * scaleY, NODE_MIN_Y, NODE_MAX_Y)
  }

  // Rectangular card collision-avoidance pass so nodes never pile on top of each other
  const minW = n > 24 ? 132 : n > 16 ? 152 : 172
  const minH = n > 24 ? 66 : n > 16 ? 76 : 86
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
    out[nodeIds[i]] = {
      x: Math.round(posX[i]),
      y: Math.round(posY[i]),
    }
  }
  return out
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
  // Exact cubic Bezier point at t = 0.5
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
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [hoveredEdgeId, setHoveredEdgeId] = useState<string | null>(null)
  const [draggingId, setDraggingId] = useState<string | null>(null)
  const [isTidying, setIsTidying] = useState(false)
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<Kind | 'all'>('all')
  const [zoom, setZoom] = useState(1)
  const [reloadTick, setReloadTick] = useState(0)
  const [scrollTick, setScrollTick] = useState(0)
  const [cardPos, setCardPos] = useState<{ left: number; top: number; maxHeight: number; ready: boolean }>({
    left: 16,
    top: 76,
    maxHeight: 360,
    ready: false,
  })

  const canvasRef = useRef<HTMLElement | null>(null)
  const worldRef = useRef<HTMLDivElement | null>(null)
  const cardRef = useRef<HTMLDivElement | null>(null)
  const nodeRefs = useRef<Map<string, HTMLDivElement>>(new Map())
  const hoverTimerRef = useRef<number | null>(null)
  const tidyTimerRef = useRef<number | null>(null)
  const didDragRef = useRef(false)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError('')
    api.getGraph(token, { depth: 2, max_nodes: 100 })
      .then(res => {
        if (cancelled) return
        setRawNodes(res.nodes)
        setEdges(res.edges)
        setPositions(computeTidyLayout(res.nodes, res.edges))
        setSelectedId(res.nodes[0]?.id ?? null)
        setHoveredId(null)
        setHoveredEdgeId(null)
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
      setSelectedId(matchEdge.source)
    }
  }, [focusDocumentId, edges])

  const nodes = useMemo<LayoutNode[]>(() => {
    return rawNodes.map((node, index) => {
      const pos = positions[node.id] ?? {
        x: 500 + Math.cos((index / Math.max(1, rawNodes.length)) * Math.PI * 2) * 200,
        y: 310 + Math.sin((index / Math.max(1, rawNodes.length)) * Math.PI * 2) * 140,
      }
      return {
        ...node,
        kind: classifyKind(node.type),
        x: pos.x,
        y: pos.y,
      }
    })
  }, [rawNodes, positions])

  const nodeById = useMemo(() => new Map(nodes.map(n => [n.id, n])), [nodes])
  const edgeById = useMemo(() => new Map(edges.map(e => [e.id, e])), [edges])

  const hoveredNode = hoveredId ? nodeById.get(hoveredId) ?? null : null
  const hoveredEdge = hoveredEdgeId ? edgeById.get(hoveredEdgeId) ?? null : null

  const activeId = hoveredId ?? selectedId
  const activeEdges = useMemo(
    () => (activeId ? edges.filter(e => e.source === activeId || e.target === activeId) : []),
    [edges, activeId],
  )
  const hoveredNodeEdges = useMemo(
    () => (hoveredId ? edges.filter(e => e.source === hoveredId || e.target === hoveredId) : []),
    [edges, hoveredId],
  )
  const hoveredNeighborIds = useMemo(() => {
    const ids = new Set<string>()
    if (!hoveredId) return ids
    for (const e of hoveredNodeEdges) {
      ids.add(e.source === hoveredId ? e.target : e.source)
    }
    return ids
  }, [hoveredNodeEdges, hoveredId])

  const matchIds = useMemo(
    () => new Set(
      nodes
        .filter(node => node.label.toLowerCase().includes(search.toLowerCase()) || node.type.toLowerCase().includes(search.toLowerCase()))
        .map(node => node.id),
    ),
    [nodes, search],
  )

  // Group edges between the same pair of nodes so multi-edges fan out cleanly
  const edgeGeometries = useMemo(() => {
    const pairBuckets = new Map<string, GraphEdgeOut[]>()
    for (const edge of edges) {
      const key = edge.source < edge.target ? `${edge.source}::${edge.target}` : `${edge.target}::${edge.source}`
      const list = pairBuckets.get(key)
      if (list) list.push(edge)
      else pairBuckets.set(key, [edge])
    }

    const result = new Map<string, { d: string; midX: number; midY: number }>()
    for (const edge of edges) {
      const a = nodeById.get(edge.source)
      const b = nodeById.get(edge.target)
      if (!a || !b) continue
      const key = edge.source < edge.target ? `${edge.source}::${edge.target}` : `${edge.target}::${edge.source}`
      const bucket = pairBuckets.get(key) ?? [edge]
      const indexInPair = bucket.indexOf(edge)
      result.set(edge.id, edgeCurve(a, b, indexInPair, bucket.length))
    }
    return result
  }, [edges, nodeById])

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
    if (draggingId) return
    cancelHoverClear()
    setHoveredEdgeId(null)
    setHoveredId(id)
  }, [cancelHoverClear, draggingId])

  const handleEdgeEnter = useCallback((id: string) => {
    if (draggingId) return
    cancelHoverClear()
    setHoveredId(null)
    setHoveredEdgeId(id)
  }, [cancelHoverClear, draggingId])

  const handleTidy = useCallback(() => {
    if (!rawNodes.length) return
    setHoveredId(null)
    setHoveredEdgeId(null)
    setIsTidying(true)
    setPositions(computeTidyLayout(rawNodes, edges))
    if (tidyTimerRef.current !== null) window.clearTimeout(tidyTimerRef.current)
    tidyTimerRef.current = window.setTimeout(() => setIsTidying(false), 450)
  }, [rawNodes, edges])

  const handleNodePointerDown = useCallback((event: React.PointerEvent<HTMLDivElement>, node: LayoutNode) => {
    if (event.button !== 0) return
    const worldEl = worldRef.current
    if (!worldEl) return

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

      const rect = worldEl.getBoundingClientRect()
      if (!rect.width || !rect.height) return
      const nextX = clamp(startX + dxPx * (WORLD_W / rect.width), NODE_MIN_X, NODE_MAX_X)
      const nextY = clamp(startY + dyPx * (WORLD_H / rect.height), NODE_MIN_Y, NODE_MAX_Y)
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

  // Position and strictly clamp the hover card inside the graph canvas margins
  useLayoutEffect(() => {
    if (draggingId || (!hoveredNode && !hoveredEdge)) {
      setCardPos(prev => (prev.ready ? { ...prev, ready: false } : prev))
      return
    }
    const canvasEl = canvasRef.current
    const worldEl = worldRef.current
    const cardEl = cardRef.current
    if (!canvasEl || !worldEl || !cardEl) return

    const canvasRect = canvasEl.getBoundingClientRect()
    const worldRect = worldEl.getBoundingClientRect()
    const marginSide = 16
    const marginTop = 76
    const marginBottom = 16
    const maxHeight = Math.max(180, Math.min(360, canvasRect.height - marginTop - marginBottom))
    const cardW = cardEl.offsetWidth || 286
    const cardH = Math.min(cardEl.offsetHeight || 260, maxHeight)

    let anchorX = canvasRect.width / 2
    let anchorY = canvasRect.height / 2
    let nodeHalfW = 14

    if (hoveredNode) {
      const nodeWrap = nodeRefs.current.get(hoveredNode.id)
      if (nodeWrap) {
        const nr = nodeWrap.getBoundingClientRect()
        anchorX = nr.left - canvasRect.left + nr.width / 2
        anchorY = nr.top - canvasRect.top + nr.height / 2
        nodeHalfW = nr.width / 2
      } else {
        anchorX = (worldRect.left - canvasRect.left) + (hoveredNode.x / WORLD_W) * worldRect.width
        anchorY = (worldRect.top - canvasRect.top) + (hoveredNode.y / WORLD_H) * worldRect.height
        nodeHalfW = 78
      }
    } else if (hoveredEdge) {
      const geom = edgeGeometries.get(hoveredEdge.id)
      if (geom) {
        anchorX = (worldRect.left - canvasRect.left) + (geom.midX / WORLD_W) * worldRect.width
        anchorY = (worldRect.top - canvasRect.top) + (geom.midY / WORLD_H) * worldRect.height
      }
    }

    let left = anchorX + nodeHalfW + 12
    if (left + cardW > canvasRect.width - marginSide) {
      left = anchorX - nodeHalfW - cardW - 12
    }
    const maxLeft = Math.max(marginSide, canvasRect.width - cardW - marginSide)
    left = clamp(left, marginSide, maxLeft)

    const maxTop = Math.max(marginTop, canvasRect.height - cardH - marginBottom)
    const top = clamp(anchorY - cardH / 2, marginTop, maxTop)

    setCardPos({ left: Math.round(left), top: Math.round(top), maxHeight, ready: true })
  }, [hoveredNode, hoveredEdge, draggingId, positions, zoom, scrollTick, edgeGeometries])

  const hoverActive = !draggingId && (hoveredId !== null || hoveredEdge !== null)

  function nodeClass(node: LayoutNode) {
    const mutedByFilter = filter !== 'all' && node.kind !== filter
    const mutedBySearch = !!search.trim() && !matchIds.has(node.id)
    const isHoveredNode = hoveredId === node.id
    const isNeighbor = hoveredNeighborIds.has(node.id)
    const isEdgeEndpoint = hoveredEdge !== null && (hoveredEdge.source === node.id || hoveredEdge.target === node.id)
    const isBright = isHoveredNode || isNeighbor || isEdgeEndpoint
    const isDimmedByHover = hoverActive && !isBright && !(mutedByFilter || mutedBySearch)

    return [
      'kg-node',
      `kg-${node.kind}`,
      node.id === selectedId ? 'is-selected' : '',
      isHoveredNode ? 'is-hovered-node' : '',
      isNeighbor ? 'is-neighbor' : '',
      isEdgeEndpoint ? 'is-edge-endpoint' : '',
      draggingId === node.id ? 'is-dragging' : '',
      mutedByFilter || mutedBySearch ? 'is-muted' : '',
      isDimmedByHover ? 'is-dimmed' : '',
    ].filter(Boolean).join(' ')
  }

  const nodeEvidenceDocs = useMemo(() => {
    if (!hoveredNode) return []
    return Array.from(
      new Map(
        hoveredNodeEdges.flatMap(e => e.evidence.map(ev => [ev.document_id, ev] as const)),
      ).values(),
    )
  }, [hoveredNode, hoveredNodeEdges])

  const edgeEvidenceItems = useMemo(() => {
    if (!hoveredEdge) return []
    return Array.from(
      new Map(
        hoveredEdge.evidence.map(ev => [`${ev.document_id}:${ev.page}:${ev.text}`, ev] as const),
      ).values(),
    )
  }, [hoveredEdge])

  const edgeSourceNode = hoveredEdge ? nodeById.get(hoveredEdge.source) ?? null : null
  const edgeTargetNode = hoveredEdge ? nodeById.get(hoveredEdge.target) ?? null : null

  return (
    <div className="kg-page">
      <section className="kg-canvas-area" ref={canvasRef} aria-label="Interactive knowledge graph">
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
            <button
              type="button"
              className="kg-tidy-btn"
              aria-label="Tidy graph layout"
              title="Tidy up congested nodes"
              disabled={!nodes.length}
              onClick={handleTidy}
            >
              <Sparkles size={14} />
              <span>Tidy</span>
            </button>
            <button aria-label="Refresh graph" title="Refresh graph" onClick={() => setReloadTick(t => t + 1)}><RefreshCw size={15} /></button>
            <button aria-label="Zoom out" disabled={zoom <= .7} onClick={() => setZoom(z => Math.max(.7, +(z - .1).toFixed(1)))}><Minus size={16} /></button>
            <span>{Math.round(zoom * 100)}%</span>
            <button aria-label="Zoom in" disabled={zoom >= 1.6} onClick={() => setZoom(z => Math.min(1.6, +(z + .1).toFixed(1)))}><Plus size={16} /></button>
            <button
              aria-label="Reset graph view"
              title="Reset zoom, filters, and layout"
              onClick={() => {
                setZoom(1)
                setSelectedId(nodes[0]?.id ?? null)
                setHoveredId(null)
                setHoveredEdgeId(null)
                setFilter('all')
                setSearch('')
                setPositions(computeTidyLayout(rawNodes, edges))
              }}
            >
              <Focus size={16} />
            </button>
          </div>
        </div>

        <div className="kg-viewport" onScroll={() => setScrollTick(t => t + 1)}>
          {loading ? (
            <div className="kg-empty-state"><strong>Loading knowledge graph…</strong><p>Fetching connected entities and relationships.</p></div>
          ) : error ? (
            <div className="kg-empty-state"><strong>Could not load graph</strong><p>{error}</p></div>
          ) : !nodes.length ? (
            <div className="kg-empty-state"><strong>No graph entities yet</strong><p>Upload and process documents in Upload lab to build entity and relationship links.</p></div>
          ) : (
            <div
              ref={worldRef}
              className={`kg-world ${draggingId ? 'is-dragging' : ''} ${isTidying ? 'is-tidying' : ''}`}
              style={{ width: `${100 * zoom}%`, height: `${100 * zoom}%`, minWidth: `${760 * zoom}px`, minHeight: `${540 * zoom}px` }}
            >
              <svg className="kg-edges" viewBox={`0 0 ${WORLD_W} ${WORLD_H}`} preserveAspectRatio="none" aria-hidden="true">
                <defs>
                  <marker id="kg-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                    <path d="M 0 0 L 10 5 L 0 10 z" fill="#8caa98" />
                  </marker>
                  <marker id="kg-arrow-active" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                    <path d="M 0 0 L 10 5 L 0 10 z" fill="#2b694e" />
                  </marker>
                </defs>
                {edges.map((edge, i) => {
                  const geom = edgeGeometries.get(edge.id)
                  if (!geom) return null

                  const isHoveredEdge = hoveredEdgeId === edge.id
                  const isConnectedToHoveredNode = hoveredId !== null && (edge.source === hoveredId || edge.target === hoveredId)
                  const isConnectedToSelected = !hoverActive && selectedId !== null && (edge.source === selectedId || edge.target === selectedId)
                  const isActive = isHoveredEdge || isConnectedToHoveredNode || isConnectedToSelected
                  const isDimmed = hoverActive && !isHoveredEdge && !isConnectedToHoveredNode

                  return (
                    <g key={edge.id}>
                      <path
                        className={`kg-edge ${isActive ? 'is-active' : ''} ${isHoveredEdge ? 'is-edge-hovered' : ''} ${isDimmed ? 'is-dimmed' : ''}`}
                        style={{ animationDelay: `${i * 50}ms` }}
                        d={geom.d}
                        markerEnd={isActive ? 'url(#kg-arrow-active)' : 'url(#kg-arrow)'}
                      />
                      <path
                        className="kg-edge-hit"
                        d={geom.d}
                        onMouseEnter={() => handleEdgeEnter(edge.id)}
                        onMouseLeave={scheduleHoverClear}
                      />
                    </g>
                  )
                })}
              </svg>

              {nodes.map((node, index) => {
                const isHovered = hoveredId === node.id
                const isConnectedHighlight = hoveredNeighborIds.has(node.id)
                  || (hoveredEdge !== null && (hoveredEdge.source === node.id || hoveredEdge.target === node.id))

                return (
                  <div
                    key={node.id}
                    ref={el => {
                      if (el) nodeRefs.current.set(node.id, el)
                      else nodeRefs.current.delete(node.id)
                    }}
                    className={`kg-node-wrap ${isHovered ? 'is-hovered' : ''} ${isConnectedHighlight ? 'is-highlighted' : ''} ${draggingId === node.id ? 'is-dragging' : ''}`}
                    style={{ left: `${node.x / 10}%`, top: `${node.y / 6}%` }}
                    onMouseEnter={() => handleNodeEnter(node.id)}
                    onMouseLeave={scheduleHoverClear}
                    onPointerDown={event => handleNodePointerDown(event, node)}
                  >
                    <button
                      className={nodeClass(node)}
                      style={{ animationDelay: `${index * 40}ms` }}
                      onClick={() => {
                        if (didDragRef.current) {
                          didDragRef.current = false
                          return
                        }
                        setSelectedId(prev => (prev === node.id ? null : node.id))
                      }}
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
                  </div>
                )
              })}
            </div>
          )}
        </div>

        {!draggingId && hoveredNode && (
          <div
            ref={cardRef}
            className="kg-hover-card"
            style={{
              left: `${cardPos.left}px`,
              top: `${cardPos.top}px`,
              maxHeight: `${cardPos.maxHeight}px`,
              visibility: cardPos.ready ? 'visible' : 'hidden',
            }}
            role="dialog"
            aria-label={`${hoveredNode.label} details`}
            onMouseEnter={cancelHoverClear}
            onMouseLeave={scheduleHoverClear}
          >
            <div className="kg-card-head">
              <span className={`kg-selected-icon ${hoveredNode.kind}`}>
                {hoveredNode.kind === 'document' ? <FileText size={18} /> : hoveredNode.kind === 'person' ? <UserRound size={18} /> : <Workflow size={19} />}
              </span>
              <div className="kg-card-title">
                <span className="kg-kind">{hoveredNode.type} · {kindLabel[hoveredNode.kind]}</span>
                <h3>{hoveredNode.label}</h3>
                <p>{hoveredNodeEdges.length} connection{hoveredNodeEdges.length === 1 ? '' : 's'}</p>
              </div>
            </div>

            <div className="kg-divider" />
            <div className="kg-relations-title">
              <strong>Relationships</strong>
              <span>{hoveredNodeEdges.length}</span>
            </div>
            <div className="kg-relations">
              {hoveredNodeEdges.map(edge => {
                const other = nodeById.get(edge.source === hoveredNode.id ? edge.target : edge.source)
                if (!other) return null
                return (
                  <button key={edge.id} className="kg-relation" onClick={() => { setSelectedId(other.id); setHoveredId(other.id) }}>
                    <span className={`kg-relation-icon ${other.kind}`}>
                      {other.kind === 'document' ? <FileText size={15} /> : other.kind === 'person' ? <UserRound size={15} /> : <Workflow size={15} />}
                    </span>
                    <span>
                      <small>{formatRelationType(edge.type)} · {Math.round(edge.confidence * 100)}%</small>
                      <strong>{other.label}</strong>
                    </span>
                    <ChevronRight size={14} />
                  </button>
                )
              })}
            </div>

            {nodeEvidenceDocs.length > 0 && (
              <>
                <div className="kg-divider" />
                <div className="kg-relations-title">
                  <strong>Source documents</strong>
                  <span>{nodeEvidenceDocs.length}</span>
                </div>
                <div className="kg-pdf-list">
                  {nodeEvidenceDocs.map(ev => (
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
                {onAddDocumentsToAssistant && (
                  <button
                    type="button"
                    className="kg-pdf-link"
                    style={{ marginTop: 6, background: '#e7f1ec', color: '#1a4b3d', fontWeight: 600 }}
                    onClick={() => onAddDocumentsToAssistant(nodeEvidenceDocs.map(ev => ev.document_id))}
                  >
                    <span className="kg-relation-icon document"><Sparkles size={15} /></span>
                    <span><strong>Ask AI about linked PDF{nodeEvidenceDocs.length === 1 ? '' : 's'} ({nodeEvidenceDocs.length})</strong></span>
                    <ChevronRight size={14} />
                  </button>
                )}
              </>
            )}
          </div>
        )}

        {!draggingId && hoveredEdge && edgeSourceNode && edgeTargetNode && (
          <div
            ref={cardRef}
            className="kg-hover-card kg-edge-card"
            style={{
              left: `${cardPos.left}px`,
              top: `${cardPos.top}px`,
              maxHeight: `${cardPos.maxHeight}px`,
              visibility: cardPos.ready ? 'visible' : 'hidden',
            }}
            role="dialog"
            aria-label={`Relationship ${formatRelationType(hoveredEdge.type)} details`}
            onMouseEnter={cancelHoverClear}
            onMouseLeave={scheduleHoverClear}
          >
            <div className="kg-card-head">
              <span className="kg-selected-icon project">
                <Workflow size={18} />
              </span>
              <div className="kg-card-title">
                <span className="kg-kind">Connection · {Math.round(hoveredEdge.confidence * 100)}% confidence</span>
                <h3>{formatRelationType(hoveredEdge.type)}</h3>
                <p>{edgeEvidenceItems.length} supporting snippet{edgeEvidenceItems.length === 1 ? '' : 's'}</p>
              </div>
            </div>

            <div className="kg-edge-endpoints">
              <button
                type="button"
                className="kg-endpoint-pill"
                onClick={() => { setSelectedId(edgeSourceNode.id); setHoveredEdgeId(null); setHoveredId(edgeSourceNode.id) }}
              >
                <span className={`kg-endpoint-dot ${edgeSourceNode.kind}`} />
                <span>{edgeSourceNode.label}</span>
              </button>
              <ArrowRight size={14} className="kg-endpoint-arrow" />
              <button
                type="button"
                className="kg-endpoint-pill"
                onClick={() => { setSelectedId(edgeTargetNode.id); setHoveredEdgeId(null); setHoveredId(edgeTargetNode.id) }}
              >
                <span className={`kg-endpoint-dot ${edgeTargetNode.kind}`} />
                <span>{edgeTargetNode.label}</span>
              </button>
            </div>

            <div className="kg-divider" />
            <div className="kg-relations-title">
              <strong>Why they are connected</strong>
              <span>{edgeEvidenceItems.length}</span>
            </div>

            {edgeEvidenceItems.length > 0 ? (
              <div className="kg-edge-reasons">
                {edgeEvidenceItems.map(ev => (
                  <button
                    key={`${ev.document_id}:${ev.page}:${ev.text}`}
                    className="kg-edge-reason"
                    onClick={() => onOpenDocumentId(ev.document_id)}
                  >
                    <p>{ev.text}</p>
                    <span className="kg-edge-reason-foot">
                      <span><FileText size={12} /> Open source · Page {ev.page}</span>
                      <ChevronRight size={13} />
                    </span>
                  </button>
                ))}
              </div>
            ) : (
              <p className="kg-edge-empty">
                {edgeSourceNode.label} is linked to {edgeTargetNode.label} via {formatRelationType(hoveredEdge.type)}.
              </p>
            )}
          </div>
        )}

        <div className="kg-legend" aria-hidden="true">
          <span><i className="kg-legend-dot document" /> Artifacts (Paper/Patent/Grant)</span>
          <span><i className="kg-legend-dot person" /> People</span>
          <span><i className="kg-legend-dot project" /> Projects &amp; Orgs</span>
        </div>
      </section>
    </div>
  )
}
