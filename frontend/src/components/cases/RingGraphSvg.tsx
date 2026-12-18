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
  device: {
    fill: 'var(--graph-device-fill)',
    stroke: 'var(--graph-device-stroke)',
    text: 'var(--graph-device-text)',
  },
  subnet: {
    fill: 'var(--graph-subnet-fill)',
    stroke: 'var(--graph-subnet-stroke)',
    text: 'var(--graph-subnet-text)',
  },
  ip: {
    fill: 'var(--graph-ip-fill)',
    stroke: 'var(--graph-ip-stroke)',
    text: 'var(--graph-ip-text)',
  },
  card: {
    fill: 'var(--graph-card-fill)',
    stroke: 'var(--graph-card-stroke)',
    text: 'var(--graph-card-text)',
  },
  upi: {
    fill: 'var(--graph-upi-fill)',
    stroke: 'var(--graph-upi-stroke)',
    text: 'var(--graph-upi-text)',
  },
  wallet: {
    fill: 'var(--graph-wallet-fill)',
    stroke: 'var(--graph-wallet-stroke)',
    text: 'var(--graph-wallet-text)',
  },
  customer: {
    fill: 'var(--graph-customer-fill)',
    stroke: 'var(--graph-customer-stroke)',
    text: 'var(--graph-customer-text)',
  },
  merchant: {
    fill: 'var(--graph-merchant-fill)',
    stroke: 'var(--graph-merchant-stroke)',
    text: 'var(--graph-merchant-text)',
  },
  dispute: {
    fill: 'var(--graph-dispute-fill)',
    stroke: 'var(--graph-dispute-stroke)',
    text: 'var(--graph-dispute-text)',
  },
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
      <div className="rounded-xl border border-border-subtle bg-surface-subtle/60 p-3">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="font-medium text-ink">
            Entity &amp; Shared-Hub Ring Graph ({ringNodes.length} ring nodes, {visibleEdges.length} edges)
          </div>
          <div className="flex flex-wrap items-center gap-2.5 text-[10px] text-ink-muted">
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-full bg-plum" /> Shared Hub
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-full bg-accent" /> Customer
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-full bg-sage" /> Merchant
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-full bg-clay" /> Dispute / Flagged
            </span>
          </div>
        </div>

        {ringNodes.length === 0 ? (
          <div className="py-10 text-center text-xs text-ink-muted">
            No structural ring nodes detected for this case. Inspect Non-Ring Contrast Entities below.
          </div>
        ) : (
          <svg
            viewBox="0 0 720 420"
            className="h-[340px] w-full rounded-lg border border-border-subtle bg-canvas"
            role="img"
            aria-label="Fraud ring entity relationship graph"
          >
            <defs>
              <radialGradient id="ring-bg" cx="50%" cy="50%" r="55%">
                <stop offset="0%" stopColor="var(--graph-bg-center)" stopOpacity="1" />
                <stop offset="100%" stopColor="transparent" stopOpacity="0" />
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
                    stroke={highlighted ? 'var(--graph-edge-active)' : 'var(--graph-edge)'}
                    strokeWidth={highlighted ? 2.2 : 1.25}
                    strokeOpacity={highlighted ? 0.95 : 0.75}
                  />
                  {highlighted && (
                    <text
                      x={(src.x + dst.x) / 2}
                      y={(src.y + dst.y) / 2 - 4}
                      textAnchor="middle"
                      fill="var(--graph-edge-label)"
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
                      stroke="var(--clay)"
                      strokeWidth="1.5"
                      strokeDasharray="3 2"
                    />
                  )}
                  {isSelected && (
                    <circle
                      r={radius + 8}
                      fill="none"
                      stroke="var(--accent)"
                      strokeWidth="2"
                    />
                  )}
                  <circle
                    r={radius}
                    fill={palette.fill}
                    stroke={isSelected ? 'var(--accent)' : palette.stroke}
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
                    fill="var(--graph-label)"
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

      <div className="rounded-xl border border-border-subtle bg-surface-subtle/50 p-3">
        <div className="flex items-center justify-between">
          <h4 className="text-xs font-semibold text-ink">
            Non-Ring Contrast Entities ({graph.non_ring_entities.length})
          </h4>
          <span className="text-[11px] text-ink-muted">
            Isolated / benign entities excluded from detected rings
          </span>
        </div>

        {graph.non_ring_entities.length === 0 ? (
          <p className="mt-2 text-xs text-ink-muted">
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
                      ? 'border-accent-border bg-accent-soft text-accent-text'
                      : 'border-border-subtle bg-surface text-ink-secondary hover:border-border-strong hover:text-ink'
                  }`}
                >
                  <span className="rounded bg-surface-subtle px-1 py-0.5 font-mono text-[10px] uppercase text-ink-secondary">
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
