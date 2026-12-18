import { useState } from 'react'
import {
  ArrowUpRight,
  ChevronDown,
  ChevronUp,
  Eye,
  FileText,
  Network,
  Receipt,
} from 'lucide-react'
import type {
  CaseDetail,
  CaseRecord,
  RingGraphExport,
} from '../../types/api'
import { EmptyState, ErrorBanner, LoadingState } from '../common/StateViews'
import {
  RestrictedBadge,
  RiskBadge,
  UntrustedDataBadge,
} from '../common/StatusBadges'
import { RingGraphSvg } from './RingGraphSvg'
import { RingInspector } from './RingInspector'

interface CaseDetailViewProps {
  detail: CaseDetail
  ringGraph: RingGraphExport | null
  ringGraphLoading: boolean
  ringGraphError: string | null
  onRetryRingGraph: () => void
  fullNetworkGraphMode: boolean
  onToggleFullNetworkGraph: (full: boolean) => void
  similarCases: CaseRecord[]
  similarLoading: boolean
  similarError: string | null
  onRetrySimilar: () => void
  onSelectCase: (caseId: string) => void
  canUnmask: boolean
  onRequestUnmask: (token: string, label: string, disputeId?: string) => void
}

function TokenCell({
  value,
  label,
  canUnmask,
  onUnmask,
}: {
  value: string
  label: string
  canUnmask: boolean
  onUnmask: (token: string, label: string) => void
}) {
  if (!value) return <span className="text-ink-muted">—</span>
  return (
    <span className="inline-flex items-center gap-1 font-mono text-[11px] text-ink">
      <span>{value}</span>
      {canUnmask && (
        <button
          type="button"
          onClick={() => onUnmask(value, label)}
          title={`Audited unmask of ${label}`}
          className="rounded border border-ochre-border bg-ochre-soft p-0.5 text-ochre-text transition hover:bg-surface-hover"
        >
          <Eye className="h-3 w-3" />
        </button>
      )}
    </span>
  )
}

export function CaseDetailView({
  detail,
  ringGraph,
  ringGraphLoading,
  ringGraphError,
  onRetryRingGraph,
  fullNetworkGraphMode,
  onToggleFullNetworkGraph,
  similarCases,
  similarLoading,
  similarError,
  onRetrySimilar,
  onSelectCase,
  canUnmask,
  onRequestUnmask,
}: CaseDetailViewProps) {
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null)
  const [expandedDocIds, setExpandedDocIds] = useState<Record<string, boolean>>({})

  const toggleDoc = (docId: string) => {
    setExpandedDocIds((prev) => ({ ...prev, [docId]: !prev[docId] }))
  }

  return (
    <div className="space-y-5">
      {/* Case Overview Header */}
      <section className="rounded-xl border border-border-subtle bg-surface p-4 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-sm font-bold text-accent-text">
                {detail.case.case_id}
              </span>
              <RiskBadge score={detail.case.risk_score} />
              <span className="rounded-md border border-border-subtle bg-surface-subtle px-2 py-0.5 font-mono text-[11px] text-ink-secondary">
                {detail.case.case_type}
              </span>
              <span className="rounded-md border border-border-subtle bg-surface-subtle px-2 py-0.5 text-[11px] text-ink-secondary">
                {detail.case.status}
              </span>
              {detail.case.restricted && <RestrictedBadge />}
            </div>
            <h2 className="mt-1.5 text-base font-semibold text-ink">
              {detail.case.title}
            </h2>
            {detail.case.summary && (
              <p className="mt-1.5 text-xs leading-relaxed text-ink-secondary">
                {detail.case.summary}
              </p>
            )}
          </div>

          <div className="flex flex-col items-end gap-1 text-[11px] text-ink-muted">
            {detail.case.ring_id && (
              <div>
                Ring:{' '}
                <span className="font-mono text-plum-text">{detail.case.ring_id}</span>
              </div>
            )}
            {detail.case.dispute_id && (
              <div>
                Dispute:{' '}
                <span className="font-mono text-clay-text">{detail.case.dispute_id}</span>
              </div>
            )}
            <div>
              Updated:{' '}
              <span className="font-mono text-ink-secondary">{detail.case.updated_at}</span>
            </div>
          </div>
        </div>
      </section>

      {/* Ring Graph + Keyboard-Accessible Inspector */}
      <section className="space-y-3 rounded-xl border border-border-subtle bg-surface p-4 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Network className="h-4 w-4 text-plum" />
            <h3 className="text-sm font-semibold text-ink">
              Fraud Ring Graph &amp; Entity Inspector
            </h3>
          </div>

          <div className="inline-flex rounded-lg border border-border-subtle bg-surface-subtle p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => onToggleFullNetworkGraph(false)}
              className={`rounded-md px-2.5 py-1 font-medium transition ${
                !fullNetworkGraphMode
                  ? 'bg-surface text-accent-text shadow-2xs'
                  : 'text-ink-muted hover:text-ink'
              }`}
            >
              Case Ring ({detail.case.case_id})
            </button>
            <button
              type="button"
              onClick={() => onToggleFullNetworkGraph(true)}
              className={`rounded-md px-2.5 py-1 font-medium transition ${
                fullNetworkGraphMode
                  ? 'bg-surface text-accent-text shadow-2xs'
                  : 'text-ink-muted hover:text-ink'
              }`}
            >
              Full Network Graph
            </button>
          </div>
        </div>

        {ringGraphLoading ? (
          <LoadingState compact label="Building NetworkX ring graph..." />
        ) : ringGraphError ? (
          <ErrorBanner
            compact
            title="Unable to load ring graph"
            message={ringGraphError}
            onRetry={onRetryRingGraph}
          />
        ) : !ringGraph ? (
          <EmptyState compact title="No ring graph data" />
        ) : (
          <div className="space-y-3">
            <RingGraphSvg
              graph={ringGraph}
              selectedNodeId={selectedNodeId}
              onSelectNode={setSelectedNodeId}
            />
            <RingInspector
              graph={ringGraph}
              selectedNodeId={selectedNodeId}
              onSelectNode={setSelectedNodeId}
              canUnmask={canUnmask}
              onRequestUnmask={(token, label) => onRequestUnmask(token, label)}
            />
          </div>
        )}
      </section>

      {/* Masked Transactions */}
      <section className="rounded-xl border border-border-subtle bg-surface p-4 shadow-xs">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Receipt className="h-4 w-4 text-accent" />
            <h3 className="text-sm font-semibold text-ink">
              Masked Transactions ({detail.transactions.length})
            </h3>
          </div>
          {canUnmask ? (
            <span className="text-[11px] text-ochre-text">
              Click <Eye className="inline h-3 w-3" /> on masked tokens for audited TokenVault unmask
            </span>
          ) : (
            <span className="text-[11px] text-ink-muted">
              Masked identifiers only (unmask restricted to Fraud Lead / Compliance)
            </span>
          )}
        </div>

        {detail.transactions.length === 0 ? (
          <EmptyState compact title="No linked transactions" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-border-subtle text-[11px] uppercase tracking-wider text-ink-muted">
                  <th className="py-2 pr-3">Txn / Time</th>
                  <th className="py-2 pr-3">Amount</th>
                  <th className="py-2 pr-3">Method &amp; Instrument</th>
                  <th className="py-2 pr-3">Customer / Device / Net</th>
                  <th className="py-2">Fraud Score &amp; Reasons</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-subtle">
                {detail.transactions.map((txn) => {
                  const instrumentToken = txn.card_token || txn.payment_token
                  return (
                    <tr key={txn.txn_id} className="align-top">
                      <td className="py-2.5 pr-3">
                        <div className="font-mono font-semibold text-accent-text">
                          {txn.txn_id}
                        </div>
                        <div className="mt-0.5 font-mono text-[10px] text-ink-muted">
                          {txn.timestamp_utc}
                        </div>
                        <div className="mt-0.5 font-mono text-[10px] text-sage-text">
                          {txn.merchant_id}
                        </div>
                      </td>
                      <td className="py-2.5 pr-3 font-mono font-medium text-ink">
                        {txn.currency} {txn.amount_inr.toLocaleString('en-IN')}
                      </td>
                      <td className="py-2.5 pr-3 space-y-1">
                        <div className="font-mono text-[11px] uppercase text-ink-secondary">
                          {txn.payment_method}
                          {txn.bin && txn.last4 ? ` (${txn.bin}••${txn.last4})` : ''}
                        </div>
                        <div>
                          <TokenCell
                            value={instrumentToken}
                            label="Payment Instrument Token"
                            canUnmask={canUnmask}
                            onUnmask={(tok, lbl) =>
                              onRequestUnmask(tok, lbl, detail.case.dispute_id)
                            }
                          />
                        </div>
                      </td>
                      <td className="py-2.5 pr-3 space-y-1">
                        <div>
                          <span className="text-[10px] text-ink-muted">Cust: </span>
                          <TokenCell
                            value={txn.customer_token || txn.customer_id}
                            label="Customer Token"
                            canUnmask={canUnmask && Boolean(txn.customer_token)}
                            onUnmask={(tok, lbl) =>
                              onRequestUnmask(tok, lbl, detail.case.dispute_id)
                            }
                          />
                        </div>
                        <div className="font-mono text-[10px] text-ink-muted">
                          Dev: {txn.device_id || '—'}
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          <TokenCell
                            value={txn.ip_token}
                            label="IP Token"
                            canUnmask={canUnmask}
                            onUnmask={(tok, lbl) =>
                              onRequestUnmask(tok, lbl, detail.case.dispute_id)
                            }
                          />
                          <TokenCell
                            value={txn.subnet_token}
                            label="Subnet Token"
                            canUnmask={canUnmask}
                            onUnmask={(tok, lbl) =>
                              onRequestUnmask(tok, lbl, detail.case.dispute_id)
                            }
                          />
                        </div>
                      </td>
                      <td className="py-2.5">
                        <RiskBadge score={txn.fraud_score} />
                        {txn.reason_codes.length > 0 && (
                          <div className="mt-1.5 flex flex-wrap gap-1">
                            {txn.reason_codes.map((rc) => (
                              <span
                                key={rc}
                                className="rounded bg-surface-subtle px-1.5 py-0.5 font-mono text-[10px] text-ink-secondary"
                              >
                                {rc}
                              </span>
                            ))}
                          </div>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Chargebacks + RBAC-filtered Documents + Similar Cases */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
        <section className="rounded-xl border border-border-subtle bg-surface p-4 shadow-xs">
          <div className="mb-3 flex items-center gap-2">
            <FileText className="h-4 w-4 text-ochre" />
            <h3 className="text-sm font-semibold text-ink">
              RBAC-Filtered Documents ({detail.documents.length})
            </h3>
          </div>

          {detail.documents.length === 0 ? (
            <EmptyState compact title="No accessible documents for this case" />
          ) : (
            <div className="space-y-2.5">
              {detail.documents.map((doc) => {
                const expanded = Boolean(expandedDocIds[doc.doc_id])
                return (
                  <div
                    key={doc.doc_id}
                    className="rounded-lg border border-border-subtle bg-surface-subtle/50 p-3 text-xs"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono font-semibold text-accent-text">
                            {doc.doc_id}
                          </span>
                          <span className="rounded bg-surface px-1.5 py-0.5 font-mono text-[10px] text-ink-secondary">
                            {doc.doc_type}
                          </span>
                          {doc.untrusted_data && <UntrustedDataBadge />}
                          {doc.restricted && <RestrictedBadge />}
                        </div>
                        <p className="mt-1 font-medium text-ink">
                          {doc.title || doc.source_path}
                        </p>
                      </div>

                      <button
                        type="button"
                        onClick={() => toggleDoc(doc.doc_id)}
                        className="inline-flex items-center gap-1 rounded-md border border-border-strong bg-surface px-2 py-0.5 text-[11px] text-ink-secondary hover:bg-surface-hover hover:text-ink"
                      >
                        {expanded ? (
                          <>
                            Hide <ChevronUp className="h-3 w-3" />
                          </>
                        ) : (
                          <>
                            Read <ChevronDown className="h-3 w-3" />
                          </>
                        )}
                      </button>
                    </div>

                    <p className={`mt-2 whitespace-pre-wrap text-[11px] leading-relaxed text-ink-secondary ${expanded ? '' : 'line-clamp-3'}`}>
                      {doc.text}
                    </p>
                  </div>
                )
              })}
            </div>
          )}
        </section>

        <section className="space-y-4">
          {/* Linked Chargebacks */}
          <div className="rounded-xl border border-border-subtle bg-surface p-4 shadow-xs">
            <h3 className="mb-2.5 text-sm font-semibold text-ink">
              Linked Chargebacks ({detail.chargebacks.length})
            </h3>
            {detail.chargebacks.length === 0 ? (
              <EmptyState compact title="No linked chargebacks" />
            ) : (
              <div className="space-y-2">
                {detail.chargebacks.map((cb) => (
                  <div
                    key={cb.dispute_id}
                    className="rounded-lg border border-border-subtle bg-surface-subtle/50 p-3 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-clay-text">
                        {cb.dispute_id}
                      </span>
                      <span className="rounded bg-surface px-2 py-0.5 font-mono text-[11px] text-ink-secondary">
                        {cb.status} {cb.outcome ? `(${cb.outcome})` : ''}
                      </span>
                    </div>
                    <div className="mt-1 text-ink-secondary">
                      {cb.network} &bull; {cb.reason_code}: {cb.reason_desc}
                    </div>
                    <div className="mt-1 flex flex-wrap gap-3 font-mono text-[11px] text-ink-muted">
                      <span>
                        {cb.currency} {cb.amount_inr.toLocaleString('en-IN')}
                      </span>
                      <span>Due: {cb.due_at}</span>
                    </div>
                    {cb.evidence_refs.length > 0 && (
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {cb.evidence_refs.map((ref) => (
                          <span
                            key={ref}
                            className="rounded border border-accent-border bg-accent-soft px-1.5 py-0.5 font-mono text-[10px] text-accent-text"
                          >
                            {ref}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Similar Cases */}
          <div className="rounded-xl border border-border-subtle bg-surface p-4 shadow-xs">
            <h3 className="mb-2.5 text-sm font-semibold text-ink">
              Similar Historical Cases ({similarCases.length})
            </h3>
            {similarLoading ? (
              <LoadingState compact label="Finding similar cases..." />
            ) : similarError ? (
              <ErrorBanner
                compact
                title="Unable to load similar cases"
                message={similarError}
                onRetry={onRetrySimilar}
              />
            ) : similarCases.length === 0 ? (
              <EmptyState compact title="No similar cases found" />
            ) : (
              <div className="space-y-2">
                {similarCases.map((sc) => (
                  <button
                    key={sc.case_id}
                    type="button"
                    onClick={() => onSelectCase(sc.case_id)}
                    className="flex w-full items-center justify-between gap-2 rounded-lg border border-border-subtle bg-surface-subtle/50 p-2.5 text-left text-xs transition hover:border-accent-border hover:bg-surface-subtle"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-semibold text-accent-text">
                          {sc.case_id}
                        </span>
                        <RiskBadge score={sc.risk_score} />
                        {sc.restricted && <RestrictedBadge />}
                      </div>
                      <p className="mt-0.5 truncate text-ink">{sc.title}</p>
                    </div>
                    <ArrowUpRight className="h-4 w-4 shrink-0 text-ink-muted" />
                  </button>
                ))}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  )
}
