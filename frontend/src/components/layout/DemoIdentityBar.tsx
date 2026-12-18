import { Activity, AlertTriangle, CheckCircle2, KeyRound, RefreshCw, ShieldCheck } from 'lucide-react'
import type { HealthResponse, PrincipalView } from '../../types/api'
import { RoleBadge } from '../common/StatusBadges'

interface DemoIdentityBarProps {
  principals: PrincipalView[]
  principal: PrincipalView | null
  switching: boolean
  health: HealthResponse | null
  healthLoading: boolean
  healthError: string | null
  onSwitchPrincipal: (principalId: string) => void
  onRefreshMe: () => void
  onRefreshHealth: () => void
}

export function DemoIdentityBar({
  principals,
  principal,
  switching,
  health,
  healthLoading,
  healthError,
  onSwitchPrincipal,
  onRefreshMe,
  onRefreshHealth,
}: DemoIdentityBarProps) {
  return (
    <header className="sticky top-0 z-30 border-b border-slate-800 bg-slate-900/95 px-4 py-2.5 backdrop-blur">
      <div className="mx-auto flex max-w-[1680px] flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-emerald-500/30 bg-emerald-500/10">
            <ShieldCheck className="h-4 w-4 text-emerald-400" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold tracking-tight text-slate-100">
                AranPay Risk &amp; Dispute Operations Console
              </span>
              <span className="hidden rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300 sm:inline-block">
                POL-07 Enforced
              </span>
            </div>
            <p className="text-[11px] text-slate-400">
              Masked Operational Store &bull; TokenVault-Isolated &bull; Server-Authoritative RBAC
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/5 px-2.5 py-1.5">
            <span className="inline-flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wide text-amber-300">
              <KeyRound className="h-3 w-3" />
              Demo Identity Switcher (Dev Auth)
            </span>

            <label htmlFor="demo-principal-select" className="sr-only">
              Select demo principal
            </label>
            <select
              id="demo-principal-select"
              value={principal?.principal_id ?? ''}
              disabled={switching || principals.length === 0}
              onChange={(e) => {
                if (e.target.value) {
                  onSwitchPrincipal(e.target.value)
                }
              }}
              className="rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-100 focus:border-sky-500 focus:outline-none disabled:opacity-60"
            >
              {principals.length === 0 ? (
                <option value="">Loading principals...</option>
              ) : (
                principals.map((p) => (
                  <option key={p.principal_id} value={p.principal_id}>
                    {p.display_name} ({p.role})
                  </option>
                ))
              )}
            </select>

            {principal && (
              <div className="flex items-center gap-1.5">
                <RoleBadge role={principal.role} />
                {principal.merchant_scope && (
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-teal-300">
                    scope:{principal.merchant_scope}
                  </span>
                )}
              </div>
            )}

            <button
              type="button"
              onClick={onRefreshMe}
              disabled={switching || !principal}
              title="Verify caller identity via GET /api/auth/me"
              className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-slate-200 transition hover:bg-slate-700 disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${switching ? 'animate-spin' : ''}`} />
              Sync
            </button>
          </div>

          <div
            className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/70 px-2.5 py-1.5 text-[11px]"
            title={
              health
                ? `Model: ${health.llm_model} | Embed: ${health.embedding_model} | FTS5: ${health.sqlite_fts5_available} | Vec: ${health.sqlite_vec_available}`
                : healthError ?? 'Checking backend health'
            }
          >
            <Activity className="h-3.5 w-3.5 text-sky-400" />
            {health ? (
              <span className="inline-flex items-center gap-1 text-emerald-300">
                <CheckCircle2 className="h-3.5 w-3.5" />
                API Healthy
                <span className="hidden font-mono text-[10px] text-slate-400 xl:inline">
                  ({health.llm_model})
                </span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 text-amber-300">
                <AlertTriangle className="h-3.5 w-3.5" />
                {healthLoading ? 'Checking API...' : 'API Offline'}
              </span>
            )}
            <button
              type="button"
              onClick={onRefreshHealth}
              aria-label="Refresh backend health"
              className="rounded p-0.5 text-slate-400 transition hover:bg-slate-800 hover:text-slate-200"
            >
              <RefreshCw className={`h-3 w-3 ${healthLoading ? 'animate-spin' : ''}`} />
            </button>
          </div>
        </div>
      </div>
    </header>
  )
}
