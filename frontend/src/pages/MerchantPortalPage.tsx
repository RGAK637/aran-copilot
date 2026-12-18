import { useCallback } from 'react'
import { FileWarning, RefreshCw, Store } from 'lucide-react'
import { apiClient } from '../api/client'
import { EmptyState, ErrorBanner, LoadingState } from '../components/common/StateViews'
import { DeadlineBadge, RiskBadge } from '../components/common/StatusBadges'
import { useAsyncResource } from '../hooks/useAsyncResource'
import type { PrincipalView } from '../types/api'

interface MerchantPortalPageProps {
  token: string
  principal: PrincipalView
}

export function MerchantPortalPage({ token, principal }: MerchantPortalPageProps) {
  const merchantScope = principal.merchant_scope

  const merchantFetcher = useCallback(
    (signal: AbortSignal) =>
      merchantScope
        ? apiClient.getMerchant(token, merchantScope, signal)
        : Promise.reject(new Error('No merchant scope assigned to this account.')),
    [token, merchantScope],
  )
  const merchantState = useAsyncResource(
    merchantFetcher,
    [token, principal.principal_id, merchantScope],
    { enabled: Boolean(token && merchantScope) },
  )

  const disputesFetcher = useCallback(
    (signal: AbortSignal) => apiClient.listDisputes(token, undefined, signal),
    [token],
  )
  const disputesState = useAsyncResource(
    disputesFetcher,
    [token, principal.principal_id, merchantScope],
    { enabled: Boolean(token) },
  )

  return (
    <div className="space-y-5">
      {/* Scoped Merchant Profile */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Store className="h-4 w-4 text-teal-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Merchant Portal — Scoped Profile ({merchantScope || 'Unscoped'})
              </h2>
              <p className="text-[11px] text-slate-400">
                Restricted strictly to your merchant account; internal fraud rings, cases, and other merchants are inaccessible.
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={() => {
              merchantState.reload()
              disputesState.reload()
            }}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </button>
        </div>

        {merchantState.loading ? (
          <LoadingState compact label="Loading your merchant profile..." />
        ) : merchantState.error ? (
          <ErrorBanner
            compact
            title="Unable to load merchant profile"
            message={merchantState.error}
            onRetry={merchantState.reload}
          />
        ) : !merchantState.data ? (
          <EmptyState compact title="Merchant profile unavailable" />
        ) : (
          <div className="space-y-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-base font-semibold text-slate-100">
                  {merchantState.data.display_name}
                </div>
                <div className="text-slate-400">
                  {merchantState.data.merchant_id} &bull; {merchantState.data.category}
                </div>
              </div>
              <RiskBadge tier={merchantState.data.risk_tier} />
            </div>

            <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <dt className="text-slate-400">Chargeback Rate</dt>
                <dd className="mt-1 font-mono text-sm font-semibold text-slate-100">
                  {merchantState.data.chargeback_rate_pct.toFixed(2)}%
                </dd>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <dt className="text-slate-400">Settlement Payout Hold</dt>
                <dd
                  className={`mt-1 font-mono text-sm font-semibold ${
                    merchantState.data.payout_hold_active
                      ? 'text-amber-300'
                      : 'text-emerald-300'
                  }`}
                >
                  {merchantState.data.payout_hold_active ? 'HOLD ACTIVE' : 'ACTIVE / CLEAR'}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <dt className="text-slate-400">Profile Updated</dt>
                <dd className="mt-1 font-mono text-[11px] text-slate-200">
                  {merchantState.data.updated_at}
                </dd>
              </div>
            </dl>
          </div>
        )}
      </section>

      {/* Scoped Disputes */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
        <div className="mb-3 flex items-center gap-2">
          <FileWarning className="h-4 w-4 text-rose-400" />
          <h3 className="text-sm font-semibold text-slate-100">
            Your Scoped Chargeback Disputes ({(disputesState.data ?? []).length})
          </h3>
        </div>

        {disputesState.loading ? (
          <LoadingState compact label="Loading merchant disputes..." />
        ) : disputesState.error ? (
          <ErrorBanner
            compact
            title="Unable to load disputes"
            message={disputesState.error}
            onRetry={disputesState.reload}
          />
        ) : (disputesState.data ?? []).length === 0 ? (
          <EmptyState
            compact
            title="No disputes for your merchant account"
            description="Any chargebacks opened for your merchant ID will appear here."
          />
        ) : (
          <div className="space-y-2.5">
            {(disputesState.data ?? []).map((d) => (
              <div
                key={d.dispute_id}
                className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-semibold text-rose-300">
                      {d.dispute_id}
                    </span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-200">
                      {d.network} &bull; {d.reason_code}
                    </span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                      {d.status}
                    </span>
                  </div>
                  <DeadlineBadge
                    hoursRemaining={d.hours_remaining}
                    within48h={d.within_48h}
                  />
                </div>
                <p className="mt-1.5 text-slate-300">{d.reason_desc}</p>
                <div className="mt-1.5 flex flex-wrap gap-4 font-mono text-[11px] text-slate-400">
                  <span>
                    {d.currency} {d.amount_inr.toLocaleString('en-IN')}
                  </span>
                  <span>Txn: {d.txn_id}</span>
                  <span>Card: {d.bin || '—'}••••{d.last4 || '—'}</span>
                  <span>Due: {d.due_at}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
