import { useMemo, useState } from 'react'
import { AlertTriangle, GitBranch, Layers } from 'lucide-react'
import type { RingGraphExport } from '../../types/api'
import { RiskBadge } from '../common/StatusBadges'

interface RingInspectorProps {
  graph: RingGraphExport
  selectedNodeId: string | null
  onSelectNode: (nodeId: string) => void
  canUnmask?: boolean
  onRequestUnmask?: (token: string, label: string) => void
}

type InspectorTab = 'nodes' | 'edges' | 'non_ring'

const UNMASKABLE_PREFIXES = ['TKN-', 'PS-', 'EM-', 'PH-', 'ADDR-', 'IP-', 'SN-', 'UPI-', 'WLT-', 'FP-']

function isUnmaskableToken(value: string): boolean {
  return UNMASKABLE_PREFIXES.some((prefix) => value.startsWith(prefix))
}

export function RingInspector({
  graph,
  selectedNodeId,
  onSelectNode,
  canUnmask = false,
  onRequestUnmask,
}: RingInspectorProps) {
  const [tab, setTab] = useState<InspectorTab>('nodes')

  const allNodes = useMemo(
    () => [...graph.nodes, ...graph.non_ring_entities.filter((nr) => !graph.nodes.some((n) => n.node_id === nr.node_id))],
    [graph.nodes, graph.non_ring_entities],
  )

  const selectedNode = useMemo(
    () => allNodes.find((n) => n.node_id === selectedNodeId) ?? allNodes[0] ?? null,
    [allNodes, selectedNodeId],
  )

  const connectedEdges = useMemo(() => {
    if (!selectedNode) return []
    return graph.edges.filter(
      (e) => e.src_id === selectedNode.node_id || e.dst_id === selectedNode.node_id,
    )
  }, [graph.edges, selectedNode])

  const nonRingIds = useMemo(
    () => new Set(graph.non_ring_entities.map((n) => n.node_id)),
    [graph.non_ring_entities],
  )

  const ringNodes = useMemo(
    () => graph.nodes.filter((n) => !nonRingIds.has(n.node_id)),
    [graph.nodes, nonRingIds],
  )

  return (
    <section
      aria-label="Keyboard-accessible ring entity and edge inspector"
      className="flex flex-col rounded-xl border border-border-subtle bg-surface"
    >
      <div className="border-b border-border-subtle p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="inline-flex items-center gap-1.5 text-xs font-semibold text-ink">
            <Layers className="h-3.5 w-3.5 text-accent" />
            Ring Inspector (Keyboard Accessible)
          </h4>
          {graph.rings.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              {graph.rings.map((ring) => (
                <span
                  key={ring.ring_id}
                  className="inline-flex items-center gap-1.5 rounded-full border border-plum-border bg-plum-soft px-2 py-0.5 font-mono text-[10px] text-plum-text"
                >
                  {ring.ring_id} &bull; {ring.lifecycle_status}
                  <RiskBadge score={ring.ring_risk_score} />
                </span>
              ))}
            </div>
          )}
        </div>

        <div className="mt-2.5 flex gap-1.5" role="tablist" aria-label="Inspector sections">
          {(
            [
              { id: 'nodes', label: `Ring Nodes (${ringNodes.length})` },
              { id: 'edges', label: `Edges (${graph.edges.length})` },
              { id: 'non_ring', label: `Non-Ring (${graph.non_ring_entities.length})` },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={tab === item.id}
              onClick={() => setTab(item.id)}
              className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition ${
                tab === item.id
                  ? 'border-accent-border bg-accent-soft text-accent-text'
                  : 'border-border-subtle bg-surface-subtle/60 text-ink-muted hover:text-ink'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 divide-y divide-border-subtle lg:grid-cols-2 lg:divide-x lg:divide-y-0">
        <div className="max-h-64 space-y-1 overflow-y-auto p-2.5">
          {tab === 'nodes' &&
            (ringNodes.length === 0 ? (
              <p className="p-2 text-xs text-ink-muted">No ring nodes in this graph.</p>
            ) : (
              ringNodes.map((node) => {
                const active = selectedNode?.node_id === node.node_id
                return (
                  <button
                    key={node.node_id}
                    type="button"
                    onClick={() => onSelectNode(node.node_id)}
                    className={`flex w-full items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-left text-xs transition ${
                      active
                        ? 'border-accent-border bg-accent-soft text-ink'
                        : 'border-border-subtle bg-surface-subtle/40 text-ink-secondary hover:border-border-strong hover:bg-surface-subtle'
                    }`}
                  >
                    <div className="min-w-0">
                      <span className="mr-1.5 rounded bg-surface-subtle px-1.5 py-0.5 font-mono text-[10px] uppercase text-ink-secondary">
                        {node.entity_type}
                      </span>
                      <span className="truncate font-mono text-[11px]">{node.entity_id}</span>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {node.risk_flag && (
                        <AlertTriangle className="h-3.5 w-3.5 text-clay" aria-label="Risk flagged" />
                      )}
                      <span className="font-mono text-[10px] text-ink-muted">deg:{node.degree}</span>
                    </div>
                  </button>
                )
              })
            ))}

          {tab === 'edges' &&
            (graph.edges.length === 0 ? (
              <p className="p-2 text-xs text-ink-muted">No relationships recorded.</p>
            ) : (
              graph.edges.map((edge, idx) => (
                <button
                  key={`${edge.src_id}-${edge.dst_id}-${idx}`}
                  type="button"
                  onClick={() => onSelectNode(edge.src_id)}
                  className="flex w-full flex-col rounded-lg border border-border-subtle bg-surface-subtle/40 px-2.5 py-1.5 text-left text-[11px] text-ink-secondary transition hover:border-border-strong hover:bg-surface-subtle"
                >
                  <div className="flex items-center gap-1.5 font-mono">
                    <GitBranch className="h-3 w-3 text-accent" />
                    <span className="text-ink">{edge.src_entity_id}</span>
                    <span className="rounded bg-accent-soft px-1 text-[10px] text-accent-text">
                      {edge.relation}
                    </span>
                    <span className="text-ink">{edge.dst_entity_id}</span>
                  </div>
                  {edge.evidence && (
                    <span className="mt-0.5 text-[10px] text-ink-muted">{edge.evidence}</span>
                  )}
                </button>
              ))
            ))}

          {tab === 'non_ring' &&
            (graph.non_ring_entities.length === 0 ? (
              <p className="p-2 text-xs text-ink-muted">No non-ring contrast entities.</p>
            ) : (
              graph.non_ring_entities.map((node) => {
                const active = selectedNode?.node_id === node.node_id
                return (
                  <button
                    key={node.node_id}
                    type="button"
                    onClick={() => onSelectNode(node.node_id)}
                    className={`flex w-full items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-left text-xs transition ${
                      active
                        ? 'border-accent-border bg-accent-soft text-ink'
                        : 'border-border-subtle bg-surface-subtle/40 text-ink-secondary hover:border-border-strong hover:bg-surface-subtle'
                    }`}
                  >
                    <div>
                      <span className="mr-1.5 rounded bg-surface-subtle px-1.5 py-0.5 font-mono text-[10px] uppercase text-ink-secondary">
                        {node.entity_type}
                      </span>
                      <span className="font-mono text-[11px]">{node.entity_id}</span>
                    </div>
                    <span className="font-mono text-[10px] text-ink-muted">deg:{node.degree}</span>
                  </button>
                )
              })
            ))}
        </div>

        <div className="p-3 text-xs">
          {selectedNode ? (
            <div className="space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="rounded bg-accent-soft px-1.5 py-0.5 font-mono text-[10px] uppercase text-accent-text">
                    {selectedNode.entity_type}
                  </span>
                  <div className="mt-1 break-all font-mono text-xs font-semibold text-ink">
                    {selectedNode.entity_id}
                  </div>
                  {selectedNode.label && selectedNode.label !== selectedNode.entity_id && (
                    <div className="text-[11px] text-ink-muted">{selectedNode.label}</div>
                  )}
                </div>
                {canUnmask && onRequestUnmask && isUnmaskableToken(selectedNode.entity_id) && (
                  <button
                    type="button"
                    onClick={() =>
                      onRequestUnmask(
                        selectedNode.entity_id,
                        `${selectedNode.entity_type.toUpperCase()} Entity Token`,
                      )
                    }
                    className="rounded-lg border border-ochre-border bg-ochre-soft px-2 py-1 text-[11px] font-medium text-ochre-text transition hover:bg-surface-hover"
                  >
                    Audited Unmask
                  </button>
                )}
              </div>

              <div className="grid grid-cols-2 gap-2 rounded-lg border border-border-subtle bg-surface-subtle/60 p-2 text-[11px]">
                <div>
                  <span className="text-ink-muted">Degree:</span>{' '}
                  <span className="font-mono text-ink">{selectedNode.degree}</span>
                </div>
                <div>
                  <span className="text-ink-muted">Ring ID:</span>{' '}
                  <span className="font-mono text-ink">{selectedNode.ring_id || 'non-ring'}</span>
                </div>
                <div>
                  <span className="text-ink-muted">Risk Flag:</span>{' '}
                  <span className="font-mono text-ink">{String(selectedNode.risk_flag)}</span>
                </div>
                <div>
                  <span className="text-ink-muted">Case ID:</span>{' '}
                  <span className="font-mono text-ink">{selectedNode.case_id || '—'}</span>
                </div>
              </div>

              <div>
                <div className="mb-1 text-[11px] font-medium text-ink-secondary">
                  Connected Edges ({connectedEdges.length})
                </div>
                {connectedEdges.length === 0 ? (
                  <p className="text-[11px] text-ink-muted">No edges attached to this node.</p>
                ) : (
                  <ul className="max-h-28 space-y-1 overflow-y-auto text-[11px]">
                    {connectedEdges.map((e, i) => (
                      <li
                        key={`${e.src_id}-${e.dst_id}-${i}`}
                        className="rounded-md border border-border-subtle bg-surface-subtle/50 px-2 py-1 font-mono text-[10px] text-ink-secondary"
                      >
                        {e.src_entity_id} &rarr; <span className="text-accent-text">{e.relation}</span> &rarr;{' '}
                        {e.dst_entity_id}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          ) : (
            <p className="text-ink-muted">Select an entity to inspect details.</p>
          )}
        </div>
      </div>
    </section>
  )
}
