import { useCallback, useMemo, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { apiClient } from '../api/client'
import { ApprovalCard } from '../components/approvals/ApprovalCard'
import { EmptyState, ErrorBanner, LoadingState } from '../components/common/StateViews'
import { useAsyncResource } from '../hooks/useAsyncResource'
import type { ApprovalRecord, PrincipalView } from '../types/api'

interface ApprovalsPageProps {
  token: string
  principal: PrincipalView
  refreshNonce?: number
}

export function ApprovalsPage({
  token,
  principal,
  refreshNonce = 0,
}: ApprovalsPageProps) {
  const [stageFilter, setStageFilter] = useState<string>('all')
  const [caseFilter, setCaseFilter] = useState<string>('')
  const [overrides, setOverrides] = useState<Record<string, ApprovalRecord>>({})

  const approvalsFetcher = useCallback(
    (signal: AbortSignal) => apiClient.listApprovals(token, {}, signal),
    [token],
  )

  const approvalsState = useAsyncResource(
    approvalsFetcher,
    [token, principal.principal_id, refreshNonce],
  )

  const mergedApprovals = useMemo(() => {
    const raw = approvalsState.data ?? []
    return raw.map((rec) => overrides[rec.approval_id] ?? rec)
  }, [approvalsState.data, overrides])

  const stages = useMemo(
    () => Array.from(new Set(mergedApprovals.map((a) => a.approval_stage))).sort(),
    [mergedApprovals],
  )

  const filtered = useMemo(() => {
    const q = caseFilter.trim().toLowerCase()
    return mergedApprovals.filter((a) => {
      if (stageFilter !== 'all' && a.approval_stage !== stageFilter) return false
      if (
        q &&
        !a.case_id.toLowerCase().includes(q) &&
        !a.dispute_id.toLowerCase().includes(q) &&
        !a.target.toLowerCase().includes(q)
      ) {
        return false
      }
      return true
    })
  }, [mergedApprovals, stageFilter, caseFilter])

  const handleUpdated = (updated: ApprovalRecord) => {
    setOverrides((prev) => ({ ...prev, [updated.approval_id]: updated }))
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border-subtle bg-surface p-4 shadow-xs">
        <div>
          <h2 className="text-sm font-semibold text-ink">
            Privileged Approvals Lifecycle Queue ({filtered.length}/{mergedApprovals.length})
          </h2>
          <p className="text-xs text-ink-muted">
            POL-07 fraud sign-off &bull; dual-approver (&gt;₹20,000) &bull; execute &bull; verify &bull; reverse
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            type="search"
            value={caseFilter}
            onChange={(e) => setCaseFilter(e.target.value)}
            placeholder="Filter case / dispute / target..."
            aria-label="Filter approvals by case, dispute, or target"
            className="rounded-lg border border-border-strong bg-canvas px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-muted focus:border-accent focus:outline-none"
          />

          <select
            value={stageFilter}
            onChange={(e) => setStageFilter(e.target.value)}
            aria-label="Filter approvals by stage"
            className="rounded-lg border border-border-strong bg-canvas px-2.5 py-1.5 text-xs text-ink focus:border-accent focus:outline-none"
          >
            <option value="all">All stages</option>
            {stages.map((st) => (
              <option key={st} value={st}>
                {st}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => {
              setOverrides({})
              approvalsState.reload()
            }}
            className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-subtle px-2.5 py-1.5 text-xs text-ink-secondary hover:bg-surface-hover hover:text-ink"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </button>
        </div>
      </div>

      {approvalsState.loading ? (
        <LoadingState label="Loading approval queue..." />
      ) : approvalsState.error ? (
        <ErrorBanner
          title="Unable to load approvals"
          message={approvalsState.error}
          onRetry={approvalsState.reload}
        />
      ) : filtered.length === 0 ? (
        <EmptyState
          title="No matching approvals"
          description="Propose a POL-07 representment or payout hold from Disputes & Search or via Copilot."
        />
      ) : (
        <div className="space-y-3">
          {filtered.map((record) => (
            <ApprovalCard
              key={record.approval_id}
              record={record}
              token={token}
              principal={principal}
              onUpdated={handleUpdated}
            />
          ))}
        </div>
      )}
    </div>
  )
}
