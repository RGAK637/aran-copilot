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
    HIGH: 'border-clay-border bg-clay-soft text-clay-text',
    MEDIUM: 'border-ochre-border bg-ochre-soft text-ochre-text',
    LOW: 'border-accent-border bg-accent-soft text-accent-text',
    INFO: 'border-border-subtle bg-surface-subtle text-ink-secondary',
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
      <section className="space-y-4 rounded-xl border border-border-subtle bg-surface p-4 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Coins className="h-4 w-4 text-sage" />
            <div>
              <h2 className="text-sm font-semibold text-ink">
                AI Gateway Cost &amp; Token Telemetry
              </h2>
              <p className="text-[11px] text-ink-muted">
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
              className="rounded-lg border border-border-strong bg-canvas px-2.5 py-1.5 font-mono text-xs text-ink placeholder:text-ink-muted focus:border-accent focus:outline-none"
            />
            <button
              type="button"
              onClick={() => {
                usageSummaryState.reload()
                usageLogsState.reload()
              }}
              className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-subtle px-2.5 py-1.5 text-xs text-ink-secondary hover:bg-surface-hover hover:text-ink"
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
              <div className="rounded-lg border border-border-subtle bg-surface-subtle/55 p-3">
                <dt className="text-ink-muted">Total / OK Calls</dt>
                <dd className="mt-1 font-mono text-base font-semibold text-ink">
                  {usageSummaryState.data.total_calls} /{' '}
                  <span className="text-sage-text">
                    {usageSummaryState.data.successful_calls}
                  </span>
                </dd>
              </div>
              <div className="rounded-lg border border-border-subtle bg-surface-subtle/55 p-3">
                <dt className="text-ink-muted">Blocked / Error Calls</dt>
                <dd className="mt-1 font-mono text-base font-semibold text-ochre-text">
                  {usageSummaryState.data.blocked_calls} / {usageSummaryState.data.error_calls}
                </dd>
              </div>
              <div className="rounded-lg border border-border-subtle bg-surface-subtle/55 p-3">
                <dt className="text-ink-muted">Total Tokens</dt>
                <dd className="mt-1 font-mono text-base font-semibold text-accent-text">
                  {usageSummaryState.data.total_tokens.toLocaleString()}
                </dd>
                <div className="mt-0.5 font-mono text-[10px] text-ink-muted">
                  in:{usageSummaryState.data.input_tokens} out:{usageSummaryState.data.output_tokens}
                </div>
              </div>
              <div className="rounded-lg border border-border-subtle bg-surface-subtle/55 p-3">
                <dt className="text-ink-muted">Total Cost (USD)</dt>
                <dd className="mt-1 font-mono text-base font-semibold text-sage-text">
                  ${usageSummaryState.data.total_cost_usd.toFixed(6)}
                </dd>
                <div className="mt-0.5 font-mono text-[10px] text-ink-muted">
                  reserved: ${usageSummaryState.data.reserved_cost_usd.toFixed(6)}
                </div>
              </div>
            </dl>

            {Object.keys(usageSummaryState.data.by_model).length > 0 && (
              <div className="flex flex-wrap gap-2 text-[11px]">
                {Object.entries(usageSummaryState.data.by_model).map(([model, stats]) => (
                  <div
                    key={model}
                    className="rounded-lg border border-border-subtle bg-surface-subtle/50 px-3 py-1.5 font-mono text-ink-secondary"
                  >
                    <span className="font-semibold text-accent-text">{model}</span> &bull; calls:{' '}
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
                <tr className="border-b border-border-subtle text-[10px] uppercase tracking-wider text-ink-muted">
                  <th className="py-2 pr-3">Timestamp</th>
                  <th className="py-2 pr-3">Type / Model</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Case / Actor</th>
                  <th className="py-2 pr-3">Tokens</th>
                  <th className="py-2">Cost / Latency</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-subtle font-mono text-[11px]">
                {(usageLogsState.data ?? []).map((row) => (
                  <tr key={row.usage_id}>
                    <td className="py-2 pr-3 text-ink-muted">{row.ts_utc}</td>
                    <td className="py-2 pr-3 text-ink">
                      {row.request_type} &bull; {row.model}
                    </td>
                    <td className="py-2 pr-3">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] ${
                          row.status === 'ok'
                            ? 'bg-sage-soft text-sage-text'
                            : 'bg-ochre-soft text-ochre-text'
                        }`}
                      >
                        {row.status}
                      </span>
                    </td>
                    <td className="py-2 pr-3 text-ink-secondary">
                      {row.case_id || '—'} ({row.actor_id})
                    </td>
                    <td className="py-2 pr-3 text-ink">{row.total_tokens}</td>
                    <td className="py-2 text-ink-secondary">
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
      <section className="space-y-4 rounded-xl border border-border-subtle bg-surface p-4 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-ochre" />
            <div>
              <h2 className="text-sm font-semibold text-ink">
                Immutable Security &amp; Operations Audit Log
              </h2>
              <p className="text-[11px] text-ink-muted">
                Tracks access denials, audited TokenVault unmasks, leakage blocks, and approval transitions
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <select
              value={eventTypeFilter}
              onChange={(e) => setEventTypeFilter(e.target.value)}
              aria-label="Filter audit logs by event type"
              className="rounded-lg border border-border-strong bg-canvas px-2.5 py-1.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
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
              className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-subtle px-2.5 py-1.5 text-xs text-ink-secondary hover:bg-surface-hover hover:text-ink"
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
                className="rounded-lg border border-border-subtle bg-surface-subtle/50 p-3 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <SeverityPill severity={log.severity} />
                    <span className="font-mono font-semibold text-accent-text">
                      {log.event_type}
                    </span>
                    <span className="font-mono text-[10px] text-ink-muted">
                      {log.source}
                    </span>
                  </div>
                  <span className="font-mono text-[10px] text-ink-muted">{log.ts_utc}</span>
                </div>
                <p className="mt-1.5 text-ink">{log.detail}</p>
                <div className="mt-1 flex flex-wrap gap-3 font-mono text-[10px] text-ink-muted">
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
