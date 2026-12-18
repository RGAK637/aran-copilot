import { useMemo } from 'react'
import type { GraphEdge, GraphNode, RingGraphExport } from '../../types/api'

interface RingGraphSvgProps {
  graph: RingGraphExport
  selectedNodeId: string | null
  onSelectNode: (nodeId: string) => void
}

interface PositionedNode {
  node: GraphNode
  x: number
  y: number
  isHub: boolean
}

const HUB_TYPES = new Set(['device', 'subnet', 'ip', 'card', 'upi', 'wallet'])

const ENTITY_COLORS: Record<string, { fill: string; stroke: string; text: string }> = {
  device: { fill: '#312e81', stroke: '#818cf8', text: '#e0e7ff' },
  subnet: { fill: '#4c1d95', stroke: '#a78bfa', text: '#ede9fe' },
  ip: { fill: '#3b0764', stroke: '#c084fc', text: '#f3e8ff' },
  card: { fill: '#7c2d12', stroke: '#fb923c', text: '#ffedd5' },
  upi: { fill: '#713f12', stroke: '#facc15', text: '#fef9c3' },
  wallet: { fill: '#701a75', stroke: '#e879f9', text: '#fae8ff' },
  customer: { fill: '#0c4a6e', stroke: '#38bdf8', text: '#e0f2fe' },
  merchant: { fill: '#064e3b', stroke: '#34d399', text: '#d1fae5' },
  dispute: { fill: '#881337', stroke: '#fb7185', text: '#ffe4e6' },
}

function layoutNodes(nodes: GraphNode[]): PositionedNode[] {
  const hubs = nodes.filter((n) => HUB_TYPES.has(n.entity_type))
  const outer = nodes.filter((n) => !HUB_TYPES.has(n.entity_type))

  const cx = 360
  const cy = 210
  const positioned: PositionedNode[] = []

  if (hubs.length === 1) {
    positioned.push({ node: hubs[0], x: cx, y: cy, isHub: true })
  } else {
    const innerR = hubs.length <= 3 ? 65 : 88
    hubs.forEach((node, idx) => {
      const angle = (2 * Math.PI * idx) / Math.max(hubs.length, 1) - Math.PI / 2
      positioned.push({
        node,
        x: cx + innerR * Math.cos(angle),
        y: cy + innerR * Math.sin(angle),
        isHub: true,
      })
    })
  }

  const outerR = hubs.length > 0 ? 168 : 130
  outer.forEach((node, idx) => {
    const angle = (2 * Math.PI * idx) / Math.max(outer.length, 1) - Math.PI / 2
    positioned.push({
      node,
      x: cx + outerR * Math.cos(angle),
      y: cy + outerR * Math.sin(angle),
      isHub: false,
    })
  })

  return positioned
}

export function RingGraphSvg({ graph, selectedNodeId, onSelectNode }: RingGraphSvgProps) {
  const nonRingIds = useMemo(
    () => new Set(graph.non_ring_entities.map((n) => n.node_id)),
    [graph.non_ring_entities],
  )

  const ringNodes = useMemo(
    () => graph.nodes.filter((n) => !nonRingIds.has(n.node_id)),
    [graph.nodes, nonRingIds],
  )

  const positioned = useMemo(() => layoutNodes(ringNodes), [ringNodes])
  const nodeMap = useMemo(() => {
    const m = new Map<string, PositionedNode>()
    positioned.forEach((p) => m.set(p.node.node_id, p))
    return m
  }, [positioned])

  const visibleEdges = useMemo(
    () => graph.edges.filter((e: GraphEdge) => nodeMap.has(e.src_id) && nodeMap.has(e.dst_id)),
    [graph.edges, nodeMap],
  )

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="font-medium text-slate-200">
            Entity &amp; Shared-Hub Ring Graph ({ringNodes.length} ring nodes, {visibleEdges.length} edges)
          </div>
          <div className="flex flex-wrap items-center gap-2 text-[10px] text-slate-400">
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-full bg-indigo-400" /> Shared Hub
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-full bg-sky-400" /> Customer
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-full bg-emerald-400" /> Merchant
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-full bg-rose-400" /> Dispute / Flagged
            </span>
          </div>
        </div>

        {ringNodes.length === 0 ? (
          <div className="py-10 text-center text-xs text-slate-400">
            No structural ring nodes detected for this case. Inspect Non-Ring Contrast Entities below.
          </div>
        ) : (
          <svg
            viewBox="0 0 720 420"
            className="h-[340px] w-full rounded-lg border border-slate-800/70 bg-slate-950"
            role="img"
            aria-label="Fraud ring entity relationship graph"
          >
            <defs>
              <radialGradient id="ring-bg" cx="50%" cy="50%" r="55%">
                <stop offset="0%" stopColor="#1e1b4b" stopOpacity="0.28" />
                <stop offset="100%" stopColor="#020617" stopOpacity="0" />
              </radialGradient>
            </defs>
            <rect width="720" height="420" fill="url(#ring-bg)" />

            {visibleEdges.map((edge, idx) => {
              const src = nodeMap.get(edge.src_id)
              const dst = nodeMap.get(edge.dst_id)
              if (!src || !dst) return null
              const highlighted =
                selectedNodeId === edge.src_id || selectedNodeId === edge.dst_id
              return (
                <g key={`${edge.src_id}-${edge.dst_id}-${edge.relation}-${idx}`}>
                  <line
                    x1={src.x}
                    y1={src.y}
                    x2={dst.x}
                    y2={dst.y}
                    stroke={highlighted ? '#38bdf8' : '#334155'}
                    strokeWidth={highlighted ? 2.2 : 1.2}
                    strokeOpacity={highlighted ? 0.95 : 0.65}
                  />
                  {highlighted && (
                    <text
                      x={(src.x + dst.x) / 2}
                      y={(src.y + dst.y) / 2 - 4}
                      textAnchor="middle"
                      fill="#bae6fd"
                      fontSize="9"
                      fontFamily="monospace"
                    >
                      {edge.relation}
                    </text>
                  )}
                </g>
              )
            })}

            {positioned.map(({ node, x, y, isHub }) => {
              const palette = ENTITY_COLORS[node.entity_type] ?? ENTITY_COLORS.customer
              const isSelected = node.node_id === selectedNodeId
              const radius = isHub ? 20 : 16
              const shortLabel =
                node.label && node.label.length <= 16
                  ? node.label
                  : node.entity_id.length > 14
                    ? `${node.entity_id.slice(0, 12)}…`
                    : node.entity_id

              return (
                <g
                  key={node.node_id}
                  transform={`translate(${x}, ${y})`}
                  onClick={() => onSelectNode(node.node_id)}
                  className="cursor-pointer"
                >
                  {node.risk_flag && (
                    <circle
                      r={radius + 5}
                      fill="none"
                      stroke="#f43f5e"
                      strokeWidth="1.5"
                      strokeDasharray="3 2"
                    />
                  )}
                  {isSelected && (
                    <circle
                      r={radius + 8}
                      fill="none"
                      stroke="#38bdf8"
                      strokeWidth="2"
                    />
                  )}
                  <circle
                    r={radius}
                    fill={palette.fill}
                    stroke={isSelected ? '#7dd3fc' : palette.stroke}
                    strokeWidth={isSelected ? 2.5 : 1.75}
                  />
                  <text
                    y={3}
                    textAnchor="middle"
                    fill={palette.text}
                    fontSize="8.5"
                    fontWeight="600"
                    fontFamily="monospace"
                  >
                    {node.entity_type.slice(0, 4).toUpperCase()}
                  </text>
                  <text
                    y={radius + 13}
                    textAnchor="middle"
                    fill="#cbd5e1"
                    fontSize="9.5"
                    fontFamily="monospace"
                  >
                    {shortLabel}
                  </text>
                </g>
              )
            })}
          </svg>
        )}
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
        <div className="flex items-center justify-between">
          <h4 className="text-xs font-semibold text-slate-200">
            Non-Ring Contrast Entities ({graph.non_ring_entities.length})
          </h4>
          <span className="text-[11px] text-slate-400">
            Isolated / benign entities excluded from detected rings
          </span>
        </div>

        {graph.non_ring_entities.length === 0 ? (
          <p className="mt-2 text-xs text-slate-400">
            All entities in this view belong to a detected structural ring.
          </p>
        ) : (
          <div className="mt-2.5 flex flex-wrap gap-2">
            {graph.non_ring_entities.map((entity) => {
              const selected = entity.node_id === selectedNodeId
              return (
                <button
                  key={entity.node_id}
                  type="button"
                  onClick={() => onSelectNode(entity.node_id)}
                  className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs transition ${
                    selected
                      ? 'border-sky-500/60 bg-sky-500/15 text-sky-100'
                      : 'border-slate-800 bg-slate-950/70 text-slate-300 hover:border-slate-700'
                  }`}
                >
                  <span className="rounded bg-slate-800 px-1 py-0.5 font-mono text-[10px] uppercase text-slate-300">
                    {entity.entity_type}
                  </span>
                  <span className="font-mono text-[11px]">{entity.entity_id}</span>
                </button>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
