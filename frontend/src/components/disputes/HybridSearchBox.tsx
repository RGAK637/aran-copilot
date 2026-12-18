import { useState } from 'react'
import { AlertTriangle, ChevronDown, ChevronUp, Search } from 'lucide-react'
import { ApiError, apiClient } from '../../api/client'
import type { HybridSearchHit, HybridSearchResponse } from '../../types/api'
import { EmptyState, ErrorBanner, LoadingState } from '../common/StateViews'
import {
  RestrictedBadge,
  SearchModeBadge,
  UntrustedDataBadge,
} from '../common/StatusBadges'

interface HybridSearchBoxProps {
  token: string
  defaultMerchantId?: string
  defaultReasonCode?: string
  onHitsLoaded?: (hits: HybridSearchHit[]) => void
}

export function HybridSearchBox({
  token,
  defaultMerchantId = '',
  defaultReasonCode = '',
  onHitsLoaded,
}: HybridSearchBoxProps) {
  const [query, setQuery] = useState('')
  const [docType, setDocType] = useState('')
  const [merchantId, setMerchantId] = useState(defaultMerchantId)
  const [reasonCode, setReasonCode] = useState(defaultReasonCode)
  const [paymentMethod, setPaymentMethod] = useState('')
  const [caseId, setCaseId] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [response, setResponse] = useState<HybridSearchResponse | null>(null)
  const [expandedHitIds, setExpandedHitIds] = useState<Record<string, boolean>>({})

  const executeSearch = async () => {
    const trimmed = query.trim()
    if (!trimmed) return
    setLoading(true)
    setError(null)
    try {
      const res = await apiClient.hybridSearch(token, {
        query: trimmed,
        limit: 10,
        filters: {
          doc_type: docType.trim() || null,
          merchant_id: merchantId.trim() || null,
          reason_code: reasonCode.trim() || null,
          payment_method: paymentMethod.trim() || null,
          case_id: caseId.trim() || null,
        },
      })
      setResponse(res)
      onHitsLoaded?.(res.hits)
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `${err.detail} (HTTP ${err.status})`
          : err instanceof Error
            ? err.message
            : 'Search failed',
      )
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-slate-100">
            Hybrid Evidence &amp; Policy Search (`POST /api/search`)
          </h3>
          <p className="text-[11px] text-slate-400">
            SQLite FTS5 BM25 + sqlite-vec Reciprocal Rank Fusion with RBAC filtering
          </p>
        </div>
        {response && (
          <SearchModeBadge
            mode={response.mode}
            fallbackUsed={response.fallback_used}
          />
        )}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault()
          void executeSearch()
        }}
        className="space-y-2.5"
      >
        <div className="flex gap-2">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-500" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search delivery proof, POL-07, reason code 10.4, merchant notes..."
              aria-label="Hybrid search query"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 py-2 pl-8 pr-3 text-xs text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
            />
          </div>
          <button
            type="submit"
            disabled={loading || !query.trim()}
            className="rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-sky-500 disabled:opacity-50"
          >
            {loading ? 'Searching...' : 'Search'}
          </button>
        </div>

        <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
          <select
            value={docType}
            onChange={(e) => setDocType(e.target.value)}
            aria-label="Filter by doc_type"
            className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-[11px] text-slate-200 focus:border-sky-500 focus:outline-none"
          >
            <option value="">All doc_type</option>
            <option value="evidence">evidence</option>
            <option value="policy">policy</option>
            <option value="complaint">complaint</option>
            <option value="internal_note">internal_note</option>
            <option value="case_summary">case_summary</option>
          </select>

          <input
            type="text"
            value={merchantId}
            onChange={(e) => setMerchantId(e.target.value)}
            placeholder="merchant_id"
            aria-label="Filter by merchant_id"
            className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 font-mono text-[11px] text-slate-200 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
          />

          <input
            type="text"
            value={reasonCode}
            onChange={(e) => setReasonCode(e.target.value)}
            placeholder="reason_code"
            aria-label="Filter by reason_code"
            className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 font-mono text-[11px] text-slate-200 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
          />

          <select
            value={paymentMethod}
            onChange={(e) => setPaymentMethod(e.target.value)}
            aria-label="Filter by payment_method"
            className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-[11px] text-slate-200 focus:border-sky-500 focus:outline-none"
          >
            <option value="">All methods</option>
            <option value="card">card</option>
            <option value="upi">upi</option>
            <option value="wallet">wallet</option>
            <option value="netbanking">netbanking</option>
          </select>

          <input
            type="text"
            value={caseId}
            onChange={(e) => setCaseId(e.target.value)}
            placeholder="case_id"
            aria-label="Filter by case_id"
            className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 font-mono text-[11px] text-slate-200 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
          />
        </div>
      </form>

      <div className="mt-4 space-y-2.5">
        {loading ? (
          <LoadingState compact label="Running hybrid BM25 + vector search..." />
        ) : error ? (
          <ErrorBanner
            compact
            title="Search error"
            message={error}
            onRetry={() => void executeSearch()}
          />
        ) : !response ? (
          <EmptyState
            compact
            title="Run a search query"
            description="Search across evidence documents, policies (POL-07), and customer complaints."
          />
        ) : (
          <>
            {response.warning && (
              <div className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
                <span>{response.warning}</span>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
              <span>Hits: {response.hits.length}</span>
              <span>BM25 candidates: {response.bm25_candidates}</span>
              <span>Vector candidates: {response.vec_candidates}</span>
              <span>RRF k={response.rrf_k}</span>
            </div>

            {response.hits.length === 0 ? (
              <EmptyState
                compact
                title="No matching documents"
                description="Try broader keywords or clear metadata filters."
              />
            ) : (
              <div className="space-y-2">
                {response.hits.map((hit) => {
                  const expanded = Boolean(expandedHitIds[hit.doc_id])
                  return (
                    <div
                      key={hit.doc_id}
                      className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono font-semibold text-sky-300">
                            {hit.doc_id}
                          </span>
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                            {hit.doc_type}
                          </span>
                          {hit.untrusted_data && <UntrustedDataBadge />}
                          {hit.restricted && <RestrictedBadge />}
                        </div>

                        <div className="flex items-center gap-2 font-mono text-[10px] text-slate-400">
                          <span>RRF:{hit.rrf_score.toFixed(4)}</span>
                          {hit.bm25_rank !== null && <span>BM25:#{hit.bm25_rank}</span>}
                          {hit.vec_rank !== null && <span>Vec:#{hit.vec_rank}</span>}
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedHitIds((prev) => ({
                                ...prev,
                                [hit.doc_id]: !prev[hit.doc_id],
                              }))
                            }
                            className="inline-flex items-center gap-0.5 rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-slate-200 hover:bg-slate-700"
                          >
                            {expanded ? (
                              <>
                                Less <ChevronUp className="h-3 w-3" />
                              </>
                            ) : (
                              <>
                                Full <ChevronDown className="h-3 w-3" />
                              </>
                            )}
                          </button>
                        </div>
                      </div>

                      <p className="mt-1 font-medium text-slate-200">{hit.title}</p>
                      <p className="mt-1 whitespace-pre-wrap text-[11px] text-slate-300">
                        {expanded ? hit.text : hit.snippet || hit.text}
                      </p>
                    </div>
                  )
                })}
              </div>
            )}
          </>
        )}
      </div>
    </section>
  )
}
