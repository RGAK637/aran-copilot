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
      <section className="rounded-xl border border-border-subtle bg-surface p-4 shadow-xs">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Store className="h-4 w-4 text-teal" />
            <div>
              <h2 className="text-sm font-semibold text-ink">
                Merchant Portal — Scoped Profile ({merchantScope || 'Unscoped'})
              </h2>
              <p className="text-[11px] text-ink-muted">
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
            className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-subtle px-2.5 py-1.5 text-xs text-ink-secondary hover:bg-surface-hover hover:text-ink"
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
                <div className="text-base font-semibold text-ink">
                  {merchantState.data.display_name}
                </div>
                <div className="text-ink-muted">
                  {merchantState.data.merchant_id} &bull; {merchantState.data.category}
                </div>
              </div>
              <RiskBadge tier={merchantState.data.risk_tier} />
            </div>

            <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="rounded-lg border border-border-subtle bg-surface-subtle/55 p-3">
                <dt className="text-ink-muted">Chargeback Rate</dt>
                <dd className="mt-1 font-mono text-sm font-semibold text-ink">
                  {merchantState.data.chargeback_rate_pct.toFixed(2)}%
                </dd>
              </div>
              <div className="rounded-lg border border-border-subtle bg-surface-subtle/55 p-3">
                <dt className="text-ink-muted">Settlement Payout Hold</dt>
                <dd
                  className={`mt-1 font-mono text-sm font-semibold ${
                    merchantState.data.payout_hold_active
                      ? 'text-ochre-text'
                      : 'text-sage-text'
                  }`}
                >
                  {merchantState.data.payout_hold_active ? 'HOLD ACTIVE' : 'ACTIVE / CLEAR'}
                </dd>
              </div>
              <div className="rounded-lg border border-border-subtle bg-surface-subtle/55 p-3">
                <dt className="text-ink-muted">Profile Updated</dt>
                <dd className="mt-1 font-mono text-[11px] text-ink">
                  {merchantState.data.updated_at}
                </dd>
              </div>
            </dl>
          </div>
        )}
      </section>

      {/* Scoped Disputes */}
      <section className="rounded-xl border border-border-subtle bg-surface p-4 shadow-xs">
        <div className="mb-3 flex items-center gap-2">
          <FileWarning className="h-4 w-4 text-clay" />
          <h3 className="text-sm font-semibold text-ink">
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
                className="rounded-lg border border-border-subtle bg-surface-subtle/50 p-3 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-semibold text-clay-text">
                      {d.dispute_id}
                    </span>
                    <span className="rounded bg-surface px-1.5 py-0.5 font-mono text-[10px] text-ink-secondary">
                      {d.network} &bull; {d.reason_code}
                    </span>
                    <span className="rounded bg-surface px-1.5 py-0.5 font-mono text-[10px] text-ink-secondary">
                      {d.status}
                    </span>
                  </div>
                  <DeadlineBadge
                    hoursRemaining={d.hours_remaining}
                    within48h={d.within_48h}
                  />
                </div>
                <p className="mt-1.5 text-ink-secondary">{d.reason_desc}</p>
                <div className="mt-1.5 flex flex-wrap gap-4 font-mono text-[11px] text-ink-muted">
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
