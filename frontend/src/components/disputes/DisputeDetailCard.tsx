import { Building2, FileWarning } from 'lucide-react'
import type { DisputeQueueItem, MerchantProfile } from '../../types/api'
import { ErrorBanner, LoadingState } from '../common/StateViews'
import { DeadlineBadge, RiskBadge } from '../common/StatusBadges'

interface DisputeDetailCardProps {
  dispute: DisputeQueueItem
  merchant: MerchantProfile | null
  merchantLoading: boolean
  merchantError: string | null
  onRetryMerchant: () => void
}

export function DisputeDetailCard({
  dispute,
  merchant,
  merchantLoading,
  merchantError,
  onRetryMerchant,
}: DisputeDetailCardProps) {
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      {/* Chargeback Card */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="flex items-center gap-2">
            <FileWarning className="h-4 w-4 text-rose-400" />
            <div>
              <h3 className="font-mono text-sm font-semibold text-rose-300">
                {dispute.dispute_id}
              </h3>
              <p className="text-[11px] text-slate-400">
                {dispute.network} &bull; Reason {dispute.reason_code}
              </p>
            </div>
          </div>
          <DeadlineBadge
            hoursRemaining={dispute.hours_remaining}
            within48h={dispute.within_48h}
          />
        </div>

        <p className="mt-2.5 text-slate-200">{dispute.reason_desc}</p>

        <dl className="mt-3 grid grid-cols-2 gap-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-[11px]">
          <div>
            <dt className="text-slate-400">Amount</dt>
            <dd className="font-mono font-semibold text-slate-100">
              {dispute.currency} {dispute.amount_inr.toLocaleString('en-IN')}
            </dd>
          </div>
          <div>
            <dt className="text-slate-400">Transaction</dt>
            <dd className="font-mono text-sky-300">{dispute.txn_id}</dd>
          </div>
          <div>
            <dt className="text-slate-400">Card BIN / Last4</dt>
            <dd className="font-mono text-slate-200">
              {dispute.bin || '—'}••••{dispute.last4 || '—'}
            </dd>
          </div>
          <div>
            <dt className="text-slate-400">Status / Outcome</dt>
            <dd className="font-mono text-slate-200">
              {dispute.status} {dispute.outcome ? `(${dispute.outcome})` : ''}
            </dd>
          </div>
          <div>
            <dt className="text-slate-400">Received</dt>
            <dd className="font-mono text-slate-300">{dispute.received_at}</dd>
          </div>
          <div>
            <dt className="text-slate-400">Due At (POL-07)</dt>
            <dd className="font-mono text-amber-200">{dispute.due_at}</dd>
          </div>
        </dl>

        <div className="mt-3">
          <div className="text-[11px] font-medium text-slate-400">
            Linked Evidence Refs ({dispute.evidence_refs.length})
          </div>
          {dispute.evidence_refs.length === 0 ? (
            <p className="mt-1 text-[11px] text-slate-500">No evidence refs linked yet.</p>
          ) : (
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {dispute.evidence_refs.map((ref) => (
                <span
                  key={ref}
                  className="rounded border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-[10px] text-sky-200"
                >
                  {ref}
                </span>
              ))}
            </div>
          )}
        </div>
      </section>

      {/* Merchant Risk Summary */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs">
        <div className="mb-3 flex items-center gap-2">
          <Building2 className="h-4 w-4 text-emerald-400" />
          <h3 className="text-sm font-semibold text-slate-100">
            Merchant Risk Summary {dispute.merchant_id ? `(${dispute.merchant_id})` : ''}
          </h3>
        </div>

        {!dispute.merchant_id ? (
          <p className="text-slate-400">No merchant_id linked to this chargeback.</p>
        ) : merchantLoading ? (
          <LoadingState compact label="Loading merchant risk profile..." />
        ) : merchantError ? (
          <ErrorBanner
            compact
            title="Unable to load merchant profile"
            message={merchantError}
            onRetry={onRetryMerchant}
          />
        ) : !merchant ? (
          <p className="text-slate-400">Merchant profile not found.</p>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-sm font-medium text-slate-100">
                  {merchant.display_name}
                </div>
                <div className="text-[11px] text-slate-400">{merchant.category}</div>
              </div>
              <RiskBadge tier={merchant.risk_tier} />
            </div>

            <dl className="grid grid-cols-2 gap-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-[11px]">
              <div>
                <dt className="text-slate-400">Chargeback Rate</dt>
                <dd className="font-mono font-semibold text-slate-100">
                  {merchant.chargeback_rate_pct.toFixed(2)}%
                </dd>
              </div>
              <div>
                <dt className="text-slate-400">Payout Hold Active</dt>
                <dd
                  className={`font-mono font-semibold ${
                    merchant.payout_hold_active ? 'text-amber-300' : 'text-emerald-300'
                  }`}
                >
                  {merchant.payout_hold_active ? 'YES (HOLD ACTIVE)' : 'NO'}
                </dd>
              </div>
            </dl>

            {merchant.notes && (
              <p className="rounded-lg border border-slate-800 bg-slate-950/40 p-2.5 text-[11px] leading-relaxed text-slate-300">
                {merchant.notes}
              </p>
            )}
          </div>
        )}
      </section>
    </div>
  )
}
