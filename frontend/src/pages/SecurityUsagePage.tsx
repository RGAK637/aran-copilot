import { useCallback, useState } from 'react'
import { Activity, Coins, RefreshCw, ShieldAlert } from 'lucide-react'
import { apiClient } from '../api/client'
import { EmptyState, ErrorBanner, LoadingState } from '../components/common/StateViews'
import { useAsyncResource } from '../hooks/useAsyncResource'
import type { RoleCapabilities } from '../hooks/useAuthSession'
import type { PrincipalView } from '../types/api'

interface SecurityUsagePageProps {
  token: string
  principal: PrincipalView
  capabilities: RoleCapabilities
}

const AUDIT_EVENT_FILTERS = [
  '',
  'ACCESS_DENIED',
  'UNMASK_APPROVED',
  'UNMASK_DENIED',
  'SECRET_DETECTED',
  'LEAKAGE_BLOCKED',
  'PROMPT_INJECTION_FLAGGED',
  'ACTION_PROPOSED',
  'APPROVAL_FRAUD_SIGNOFF',
  'APPROVAL_GRANTED',
  'ACTION_EXECUTED',
  'ACTION_VERIFIED',
  'ACTION_REVERSED',
]

function SeverityPill({ severity }: { severity: string }) {
  const styles: Record<string, string> = {
    HIGH: 'border-rose-500/40 bg-rose-500/15 text-rose-200',
    MEDIUM: 'border-amber-500/40 bg-amber-500/15 text-amber-200',
    LOW: 'border-sky-500/40 bg-sky-500/15 text-sky-200',
    INFO: 'border-slate-700 bg-slate-800 text-slate-300',
  }
  return (
    <span
      className={`rounded-full border px-2 py-0.5 font-mono text-[10px] font-medium ${
        styles[severity] ?? styles.INFO
      }`}
    >
      {severity}
    </span>
  )
}

export function SecurityUsagePage({
  token,
  principal,
  capabilities,
}: SecurityUsagePageProps) {
  const [eventTypeFilter, setEventTypeFilter] = useState('')
  const [usageCaseFilter, setUsageCaseFilter] = useState('')

  const enabled = Boolean(token && capabilities.canViewSecurityUsage)

  const usageSummaryFetcher = useCallback(
    (signal: AbortSignal) =>
      apiClient.getGatewayUsageSummary(
        token,
        { case_id: usageCaseFilter.trim() || undefined },
        signal,
      ),
    [token, usageCaseFilter],
  )
  const usageSummaryState = useAsyncResource(
    usageSummaryFetcher,
    [token, principal.principal_id, usageCaseFilter],
    { enabled },
  )

  const usageLogsFetcher = useCallback(
    (signal: AbortSignal) =>
      apiClient.listGatewayUsageLogs(
        token,
        { case_id: usageCaseFilter.trim() || undefined, limit: 50 },
        signal,
      ),
    [token, usageCaseFilter],
  )
  const usageLogsState = useAsyncResource(
    usageLogsFetcher,
    [token, principal.principal_id, usageCaseFilter],
    { enabled },
  )

  const auditLogsFetcher = useCallback(
    (signal: AbortSignal) =>
      apiClient.listAuditLogs(
        token,
        { event_type: eventTypeFilter || undefined, limit: 100 },
        signal,
      ),
    [token, eventTypeFilter],
  )
  const auditLogsState = useAsyncResource(
    auditLogsFetcher,
    [token, principal.principal_id, eventTypeFilter],
    { enabled },
  )

  if (!capabilities.canViewSecurityUsage) {
    return (
      <EmptyState
        title="Security & Usage Restricted"
        description="This view is visible only to Fraud Lead and Compliance Officer roles."
      />
    )
  }

  return (
    <div className="space-y-6">
      {/* AI Gateway Cost & Usage Section */}
      <section className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/60 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Coins className="h-4 w-4 text-emerald-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                AI Gateway Cost &amp; Token Telemetry
              </h2>
              <p className="text-[11px] text-slate-400">
                Authorized view for {principal.display_name} ({principal.role})
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <input
              type="search"
              value={usageCaseFilter}
              onChange={(e) => setUsageCaseFilter(e.target.value)}
              placeholder="Filter case_id..."
              aria-label="Filter gateway usage by case ID"
              className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
            />
            <button
              type="button"
              onClick={() => {
                usageSummaryState.reload()
                usageLogsState.reload()
              }}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </button>
          </div>
        </div>

        {usageSummaryState.loading ? (
          <LoadingState compact label="Loading AI Gateway usage summary..." />
        ) : usageSummaryState.error ? (
          <ErrorBanner
            compact
            title="Unable to load AI Gateway usage"
            message={usageSummaryState.error}
            onRetry={usageSummaryState.reload}
          />
        ) : usageSummaryState.data ? (
          <div className="space-y-3">
            <dl className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
                <dt className="text-slate-400">Total / OK Calls</dt>
                <dd className="mt-1 font-mono text-base font-semibold text-slate-100">
                  {usageSummaryState.data.total_calls} /{' '}
                  <span className="text-emerald-300">
                    {usageSummaryState.data.successful_calls}
                  </span>
                </dd>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
                <dt className="text-slate-400">Blocked / Error Calls</dt>
                <dd className="mt-1 font-mono text-base font-semibold text-amber-300">
                  {usageSummaryState.data.blocked_calls} / {usageSummaryState.data.error_calls}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
                <dt className="text-slate-400">Total Tokens</dt>
                <dd className="mt-1 font-mono text-base font-semibold text-sky-300">
                  {usageSummaryState.data.total_tokens.toLocaleString()}
                </dd>
                <div className="mt-0.5 font-mono text-[10px] text-slate-400">
                  in:{usageSummaryState.data.input_tokens} out:{usageSummaryState.data.output_tokens}
                </div>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
                <dt className="text-slate-400">Total Cost (USD)</dt>
                <dd className="mt-1 font-mono text-base font-semibold text-emerald-300">
                  ${usageSummaryState.data.total_cost_usd.toFixed(6)}
                </dd>
                <div className="mt-0.5 font-mono text-[10px] text-slate-400">
                  reserved: ${usageSummaryState.data.reserved_cost_usd.toFixed(6)}
                </div>
              </div>
            </dl>

            {Object.keys(usageSummaryState.data.by_model).length > 0 && (
              <div className="flex flex-wrap gap-2 text-[11px]">
                {Object.entries(usageSummaryState.data.by_model).map(([model, stats]) => (
                  <div
                    key={model}
                    className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-1.5 font-mono text-slate-300"
                  >
                    <span className="font-semibold text-sky-300">{model}</span> &bull; calls:{' '}
                    {stats.calls} &bull; tokens: {stats.tokens} &bull; $
                    {Number(stats.cost_usd).toFixed(6)}
                  </div>
                ))}
              </div>
            )}
          </div>
        ) : null}

        {/* Usage Logs Table */}
        {usageLogsState.loading ? (
          <LoadingState compact label="Loading gateway call logs..." />
        ) : usageLogsState.error ? (
          <ErrorBanner
            compact
            title="Unable to load gateway logs"
            message={usageLogsState.error}
            onRetry={usageLogsState.reload}
          />
        ) : (usageLogsState.data ?? []).length === 0 ? (
          <EmptyState compact title="No AI gateway calls logged yet" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] uppercase tracking-wider text-slate-400">
                  <th className="py-2 pr-3">Timestamp</th>
                  <th className="py-2 pr-3">Type / Model</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Case / Actor</th>
                  <th className="py-2 pr-3">Tokens</th>
                  <th className="py-2">Cost / Latency</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 font-mono text-[11px]">
                {(usageLogsState.data ?? []).map((row) => (
                  <tr key={row.usage_id}>
                    <td className="py-2 pr-3 text-slate-400">{row.ts_utc}</td>
                    <td className="py-2 pr-3 text-slate-200">
                      {row.request_type} &bull; {row.model}
                    </td>
                    <td className="py-2 pr-3">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] ${
                          row.status === 'ok'
                            ? 'bg-emerald-500/15 text-emerald-300'
                            : 'bg-amber-500/15 text-amber-200'
                        }`}
                      >
                        {row.status}
                      </span>
                    </td>
                    <td className="py-2 pr-3 text-slate-300">
                      {row.case_id || '—'} ({row.actor_id})
                    </td>
                    <td className="py-2 pr-3 text-slate-200">{row.total_tokens}</td>
                    <td className="py-2 text-slate-300">
                      ${row.cost_usd.toFixed(6)} ({row.latency_ms}ms)
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Append-Only Audit Log Section */}
      <section className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/60 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-amber-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Immutable Security &amp; Operations Audit Log
              </h2>
              <p className="text-[11px] text-slate-400">
                Tracks access denials, audited TokenVault unmasks, leakage blocks, and approval transitions
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <select
              value={eventTypeFilter}
              onChange={(e) => setEventTypeFilter(e.target.value)}
              aria-label="Filter audit logs by event type"
              className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
            >
              <option value="">All event_types</option>
              {AUDIT_EVENT_FILTERS.filter(Boolean).map((ev) => (
                <option key={ev} value={ev}>
                  {ev}
                </option>
              ))}
            </select>

            <button
              type="button"
              onClick={auditLogsState.reload}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
            >
              <Activity className="h-3.5 w-3.5" />
              Refresh
            </button>
          </div>
        </div>

        {auditLogsState.loading ? (
          <LoadingState compact label="Loading audit logs..." />
        ) : auditLogsState.error ? (
          <ErrorBanner
            compact
            title="Unable to load audit logs"
            message={auditLogsState.error}
            onRetry={auditLogsState.reload}
          />
        ) : (auditLogsState.data ?? []).length === 0 ? (
          <EmptyState compact title="No audit log events match this filter" />
        ) : (
          <div className="max-h-[460px] space-y-2 overflow-y-auto pr-1">
            {(auditLogsState.data ?? []).map((log) => (
              <div
                key={log.event_id}
                className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <SeverityPill severity={log.severity} />
                    <span className="font-mono font-semibold text-sky-300">
                      {log.event_type}
                    </span>
                    <span className="font-mono text-[10px] text-slate-400">
                      {log.source}
                    </span>
                  </div>
                  <span className="font-mono text-[10px] text-slate-400">{log.ts_utc}</span>
                </div>
                <p className="mt-1.5 text-slate-200">{log.detail}</p>
                <div className="mt-1 flex flex-wrap gap-3 font-mono text-[10px] text-slate-400">
                  <span>
                    Actor: {log.actor_id} ({log.actor_role})
                  </span>
                  {log.target_id && <span>Target: {log.target_id}</span>}
                  <span>ID: {log.event_id}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
