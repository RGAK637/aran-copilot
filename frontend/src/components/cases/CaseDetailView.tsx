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
  if (!value) return <span className="text-slate-600">—</span>
  return (
    <span className="inline-flex items-center gap-1 font-mono text-[11px] text-slate-200">
      <span>{value}</span>
      {canUnmask && (
        <button
          type="button"
          onClick={() => onUnmask(value, label)}
          title={`Audited unmask of ${label}`}
          className="rounded border border-amber-500/40 bg-amber-500/10 p-0.5 text-amber-300 transition hover:bg-amber-500/25"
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
      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-sm font-bold text-sky-300">
                {detail.case.case_id}
              </span>
              <RiskBadge score={detail.case.risk_score} />
              <span className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-200">
                {detail.case.case_type}
              </span>
              <span className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-slate-200">
                {detail.case.status}
              </span>
              {detail.case.restricted && <RestrictedBadge />}
            </div>
            <h2 className="mt-1.5 text-base font-semibold text-slate-100">
              {detail.case.title}
            </h2>
            {detail.case.summary && (
              <p className="mt-1.5 text-xs leading-relaxed text-slate-300">
                {detail.case.summary}
              </p>
            )}
          </div>

          <div className="flex flex-col items-end gap-1 text-[11px] text-slate-400">
            {detail.case.ring_id && (
              <div>
                Ring:{' '}
                <span className="font-mono text-violet-300">{detail.case.ring_id}</span>
              </div>
            )}
            {detail.case.dispute_id && (
              <div>
                Dispute:{' '}
                <span className="font-mono text-rose-300">{detail.case.dispute_id}</span>
              </div>
            )}
            <div>
              Updated:{' '}
              <span className="font-mono text-slate-300">{detail.case.updated_at}</span>
            </div>
          </div>
        </div>
      </section>

      {/* Ring Graph + Keyboard-Accessible Inspector */}
      <section className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/50 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Network className="h-4 w-4 text-violet-400" />
            <h3 className="text-sm font-semibold text-slate-100">
              Fraud Ring Graph &amp; Entity Inspector
            </h3>
          </div>

          <div className="inline-flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => onToggleFullNetworkGraph(false)}
              className={`rounded-md px-2.5 py-1 font-medium transition ${
                !fullNetworkGraphMode
                  ? 'bg-sky-500/20 text-sky-200'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              Case Ring ({detail.case.case_id})
            </button>
            <button
              type="button"
              onClick={() => onToggleFullNetworkGraph(true)}
              className={`rounded-md px-2.5 py-1 font-medium transition ${
                fullNetworkGraphMode
                  ? 'bg-sky-500/20 text-sky-200'
                  : 'text-slate-400 hover:text-slate-200'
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
      <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Receipt className="h-4 w-4 text-sky-400" />
            <h3 className="text-sm font-semibold text-slate-100">
              Masked Transactions ({detail.transactions.length})
            </h3>
          </div>
          {canUnmask ? (
            <span className="text-[11px] text-amber-300">
              Click <Eye className="inline h-3 w-3" /> on masked tokens for audited TokenVault unmask
            </span>
          ) : (
            <span className="text-[11px] text-slate-400">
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
                <tr className="border-b border-slate-800 text-[11px] uppercase tracking-wider text-slate-400">
                  <th className="py-2 pr-3">Txn / Time</th>
                  <th className="py-2 pr-3">Amount</th>
                  <th className="py-2 pr-3">Method &amp; Instrument</th>
                  <th className="py-2 pr-3">Customer / Device / Net</th>
                  <th className="py-2">Fraud Score &amp; Reasons</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {detail.transactions.map((txn) => {
                  const instrumentToken = txn.card_token || txn.payment_token
                  return (
                    <tr key={txn.txn_id} className="align-top">
                      <td className="py-2.5 pr-3">
                        <div className="font-mono font-semibold text-sky-300">
                          {txn.txn_id}
                        </div>
                        <div className="mt-0.5 font-mono text-[10px] text-slate-400">
                          {txn.timestamp_utc}
                        </div>
                        <div className="mt-0.5 font-mono text-[10px] text-emerald-300">
                          {txn.merchant_id}
                        </div>
                      </td>
                      <td className="py-2.5 pr-3 font-mono font-medium text-slate-100">
                        {txn.currency} {txn.amount_inr.toLocaleString('en-IN')}
                      </td>
                      <td className="py-2.5 pr-3 space-y-1">
                        <div className="font-mono text-[11px] uppercase text-slate-300">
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
                          <span className="text-[10px] text-slate-400">Cust: </span>
                          <TokenCell
                            value={txn.customer_token || txn.customer_id}
                            label="Customer Token"
                            canUnmask={canUnmask && Boolean(txn.customer_token)}
                            onUnmask={(tok, lbl) =>
                              onRequestUnmask(tok, lbl, detail.case.dispute_id)
                            }
                          />
                        </div>
                        <div className="font-mono text-[10px] text-slate-400">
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
                                className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300"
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
        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
          <div className="mb-3 flex items-center gap-2">
            <FileText className="h-4 w-4 text-amber-400" />
            <h3 className="text-sm font-semibold text-slate-100">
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
                    className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono font-semibold text-sky-300">
                            {doc.doc_id}
                          </span>
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                            {doc.doc_type}
                          </span>
                          {doc.untrusted_data && <UntrustedDataBadge />}
                          {doc.restricted && <RestrictedBadge />}
                        </div>
                        <p className="mt-1 font-medium text-slate-200">
                          {doc.title || doc.source_path}
                        </p>
                      </div>

                      <button
                        type="button"
                        onClick={() => toggleDoc(doc.doc_id)}
                        className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-slate-200 hover:bg-slate-700"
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

                    <p className={`mt-2 whitespace-pre-wrap text-[11px] leading-relaxed text-slate-300 ${expanded ? '' : 'line-clamp-3'}`}>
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
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
            <h3 className="mb-2.5 text-sm font-semibold text-slate-100">
              Linked Chargebacks ({detail.chargebacks.length})
            </h3>
            {detail.chargebacks.length === 0 ? (
              <EmptyState compact title="No linked chargebacks" />
            ) : (
              <div className="space-y-2">
                {detail.chargebacks.map((cb) => (
                  <div
                    key={cb.dispute_id}
                    className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-rose-300">
                        {cb.dispute_id}
                      </span>
                      <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-200">
                        {cb.status} {cb.outcome ? `(${cb.outcome})` : ''}
                      </span>
                    </div>
                    <div className="mt-1 text-slate-300">
                      {cb.network} &bull; {cb.reason_code}: {cb.reason_desc}
                    </div>
                    <div className="mt-1 flex flex-wrap gap-3 font-mono text-[11px] text-slate-400">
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
                            className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-sky-200"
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
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
            <h3 className="mb-2.5 text-sm font-semibold text-slate-100">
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
                    className="flex w-full items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-left text-xs transition hover:border-sky-500/50"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-semibold text-sky-300">
                          {sc.case_id}
                        </span>
                        <RiskBadge score={sc.risk_score} />
                        {sc.restricted && <RestrictedBadge />}
                      </div>
                      <p className="mt-0.5 truncate text-slate-200">{sc.title}</p>
                    </div>
                    <ArrowUpRight className="h-4 w-4 shrink-0 text-slate-400" />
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
