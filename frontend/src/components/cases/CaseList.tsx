import { useMemo, useState } from 'react'
import { Search } from 'lucide-react'
import type { CaseRecord } from '../../types/api'
import { EmptyState } from '../common/StateViews'
import { RestrictedBadge, RiskBadge } from '../common/StatusBadges'

interface CaseListProps {
  cases: CaseRecord[]
  selectedCaseId: string | null
  onSelectCase: (caseId: string) => void
}

export function CaseList({ cases, selectedCaseId, onSelectCase }: CaseListProps) {
  const [query, setQuery] = useState('')
  const [typeFilter, setTypeFilter] = useState<string>('all')
  const [statusFilter, setStatusFilter] = useState<string>('all')

  const statuses = useMemo(
    () => Array.from(new Set(cases.map((c) => c.status))).sort(),
    [cases],
  )

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return cases.filter((c) => {
      if (typeFilter !== 'all' && c.case_type !== typeFilter) return false
      if (statusFilter !== 'all' && c.status !== statusFilter) return false
      if (!q) return true
      return (
        c.case_id.toLowerCase().includes(q) ||
        c.title.toLowerCase().includes(q) ||
        c.ring_id.toLowerCase().includes(q) ||
        c.dispute_id.toLowerCase().includes(q)
      )
    })
  }, [cases, query, typeFilter, statusFilter])

  return (
    <section className="flex flex-col rounded-xl border border-slate-800 bg-slate-900/50">
      <div className="border-b border-slate-800 p-3">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
            Case Queue ({filtered.length}/{cases.length})
          </h2>
        </div>

        <div className="mt-2.5 space-y-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-500" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter by case, ring, dispute..."
              aria-label="Filter cases"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 py-1.5 pl-8 pr-2.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-2 gap-2">
            <select
              value={typeFilter}
              onChange={(e) => setTypeFilter(e.target.value)}
              aria-label="Filter by case type"
              className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-200 focus:border-sky-500 focus:outline-none"
            >
              <option value="all">All types</option>
              <option value="fraud_ring">fraud_ring</option>
              <option value="chargeback">chargeback</option>
              <option value="mixed">mixed</option>
            </select>

            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label="Filter by case status"
              className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-200 focus:border-sky-500 focus:outline-none"
            >
              <option value="all">All statuses</option>
              {statuses.map((st) => (
                <option key={st} value={st}>
                  {st}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      <div className="max-h-[540px] space-y-1.5 overflow-y-auto p-2">
        {filtered.length === 0 ? (
          <EmptyState
            compact
            title="No matching cases"
            description="Adjust filters or verify role permissions."
          />
        ) : (
          filtered.map((item) => {
            const selected = item.case_id === selectedCaseId
            return (
              <button
                key={item.case_id}
                type="button"
                onClick={() => onSelectCase(item.case_id)}
                className={`w-full rounded-lg border p-2.5 text-left transition ${
                  selected
                    ? 'border-sky-500/60 bg-sky-500/10'
                    : 'border-slate-800/90 bg-slate-950/50 hover:border-slate-700 hover:bg-slate-800/50'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <span className="font-mono text-xs font-semibold text-sky-300">
                    {item.case_id}
                  </span>
                  <RiskBadge score={item.risk_score} />
                </div>
                <p className="mt-1 line-clamp-2 text-xs font-medium text-slate-100">
                  {item.title}
                </p>
                <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px]">
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-slate-300">
                    {item.case_type}
                  </span>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                    {item.status}
                  </span>
                  {item.ring_id && (
                    <span className="rounded bg-violet-500/15 px-1.5 py-0.5 font-mono text-violet-200">
                      {item.ring_id}
                    </span>
                  )}
                  {item.restricted && <RestrictedBadge />}
                </div>
              </button>
            )
          })
        )}
      </div>
    </section>
  )
}
