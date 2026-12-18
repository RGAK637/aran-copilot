import { useMemo, useState } from 'react'
import type { DisputeQueueItem } from '../../types/api'
import { EmptyState } from '../common/StateViews'
import { DeadlineBadge } from '../common/StatusBadges'

interface DisputeQueueListProps {
  disputes: DisputeQueueItem[]
  selectedDisputeId: string | null
  onSelectDispute: (disputeId: string) => void
}

export function DisputeQueueList({
  disputes,
  selectedDisputeId,
  onSelectDispute,
}: DisputeQueueListProps) {
  const [statusFilter, setStatusFilter] = useState<string>('all')
  const [urgentOnly, setUrgentOnly] = useState<boolean>(false)

  const statuses = useMemo(
    () => Array.from(new Set(disputes.map((d) => d.status))).sort(),
    [disputes],
  )

  const filtered = useMemo(() => {
    return [...disputes]
      .filter((d) => {
        if (statusFilter !== 'all' && d.status !== statusFilter) return false
        if (urgentOnly && !d.within_48h) return false
        return true
      })
      .sort((a, b) => a.due_at.localeCompare(b.due_at))
  }, [disputes, statusFilter, urgentOnly])

  return (
    <section className="flex flex-col rounded-xl border border-slate-800 bg-slate-900/50">
      <div className="border-b border-slate-800 p-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
            Deadline-Sorted Disputes ({filtered.length}/{disputes.length})
          </h2>
        </div>

        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label="Filter disputes by status"
            className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-200 focus:border-sky-500 focus:outline-none"
          >
            <option value="all">All statuses</option>
            {statuses.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>

          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-300">
            <input
              type="checkbox"
              checked={urgentOnly}
              onChange={(e) => setUrgentOnly(e.target.checked)}
              className="rounded border-slate-600 bg-slate-900 text-amber-500"
            />
            &le;48h / Overdue
          </label>
        </div>
      </div>

      <div className="max-h-[580px] space-y-1.5 overflow-y-auto p-2">
        {filtered.length === 0 ? (
          <EmptyState
            compact
            title="No matching disputes"
            description="Adjust status or SLA filters."
          />
        ) : (
          filtered.map((item) => {
            const selected = item.dispute_id === selectedDisputeId
            return (
              <button
                key={item.dispute_id}
                type="button"
                onClick={() => onSelectDispute(item.dispute_id)}
                className={`w-full rounded-lg border p-2.5 text-left transition ${
                  selected
                    ? 'border-sky-500/60 bg-sky-500/10'
                    : 'border-slate-800/90 bg-slate-950/50 hover:border-slate-700 hover:bg-slate-800/50'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <span className="font-mono text-xs font-semibold text-rose-300">
                    {item.dispute_id}
                  </span>
                  <DeadlineBadge
                    hoursRemaining={item.hours_remaining}
                    within48h={item.within_48h}
                  />
                </div>
                <div className="mt-1 flex items-center justify-between text-xs text-slate-200">
                  <span className="font-medium">
                    {item.currency} {item.amount_inr.toLocaleString('en-IN')}
                  </span>
                  <span className="font-mono text-[11px] text-slate-400">
                    {item.network} &bull; {item.reason_code}
                  </span>
                </div>
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-slate-400">
                  <span>Txn: {item.txn_id}</span>
                  {item.merchant_id && <span>• {item.merchant_id}</span>}
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                    {item.status}
                  </span>
                </div>
              </button>
            )
          })
        )}
      </div>
    </section>
  )
}
