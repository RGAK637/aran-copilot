import { Activity, AlertTriangle, CheckCircle2, KeyRound, Moon, RefreshCw, ShieldCheck, Sun } from 'lucide-react'
import type { UiTheme } from '../../hooks/useTheme'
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
  theme: UiTheme
  onToggleTheme: () => void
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
  theme,
  onToggleTheme,
}: DemoIdentityBarProps) {
  return (
    <header className="sticky top-0 z-30 border-b border-border-subtle bg-surface/95 px-4 py-2.5 backdrop-blur-sm">
      <div className="mx-auto flex max-w-[1680px] flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-xl border border-sage-border bg-sage-soft">
            <ShieldCheck className="h-4 w-4 text-sage-text" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold tracking-tight text-ink">
                Aran Copilot — Fraud &amp; Dispute Operations
              </span>
              <span className="hidden rounded-md border border-border-subtle bg-surface-subtle px-1.5 py-0.5 font-mono text-[10px] text-ink-secondary sm:inline-block">
                POL-07 Enforced
              </span>
            </div>
            <p className="text-[11px] text-ink-muted">
              Masked Operational Store &bull; TokenVault-Isolated &bull; Server-Authoritative RBAC
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-ochre-border bg-ochre-soft/60 px-2.5 py-1.5">
            <span className="inline-flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wide text-ochre-text">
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
              className="rounded-lg border border-border-strong bg-surface px-2 py-1 text-xs text-ink focus:border-accent focus:outline-none disabled:opacity-60"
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
                  <span className="rounded-md border border-teal-border bg-teal-soft px-1.5 py-0.5 font-mono text-[10px] text-teal-text">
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
              className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface px-2 py-1 text-[11px] text-ink-secondary transition hover:bg-surface-hover hover:text-ink disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${switching ? 'animate-spin' : ''}`} />
              Sync
            </button>
          </div>

          <div
            className="flex items-center gap-2 rounded-xl border border-border-subtle bg-surface-subtle/75 px-2.5 py-1.5 text-[11px]"
            title={
              health
                ? `Model: ${health.llm_model} | Embed: ${health.embedding_model} | FTS5: ${health.sqlite_fts5_available} | Vec: ${health.sqlite_vec_available}`
                : healthError ?? 'Checking backend health'
            }
          >
            <Activity className="h-3.5 w-3.5 text-accent" />
            {health ? (
              <span className="inline-flex items-center gap-1 font-medium text-sage-text">
                <CheckCircle2 className="h-3.5 w-3.5" />
                API Healthy
                <span className="hidden font-mono text-[10px] font-normal text-ink-muted xl:inline">
                  ({health.llm_model})
                </span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 font-medium text-ochre-text">
                <AlertTriangle className="h-3.5 w-3.5" />
                {healthLoading ? 'Checking API...' : 'API Offline'}
              </span>
            )}
            <button
              type="button"
              onClick={onRefreshHealth}
              aria-label="Refresh backend health"
              className="rounded-md p-0.5 text-ink-muted transition hover:bg-surface-hover hover:text-ink"
            >
              <RefreshCw className={`h-3 w-3 ${healthLoading ? 'animate-spin' : ''}`} />
            </button>
          </div>

          <button
            type="button"
            onClick={onToggleTheme}
            title={
              theme === 'paper'
                ? 'Switch to Warm Dusk (soft dark mode)'
                : 'Switch to Warm Paper (soft daylight mode)'
            }
            aria-label="Toggle eye-comfort color theme"
            className="inline-flex items-center gap-1.5 rounded-xl border border-border-subtle bg-surface-subtle/80 px-2.5 py-1.5 text-[11px] font-medium text-ink-secondary transition hover:border-border-strong hover:bg-surface-hover hover:text-ink"
          >
            {theme === 'paper' ? (
              <>
                <Sun className="h-3.5 w-3.5 text-ochre" />
                <span>Warm Paper</span>
              </>
            ) : (
              <>
                <Moon className="h-3.5 w-3.5 text-accent" />
                <span>Warm Dusk</span>
              </>
            )}
          </button>
        </div>
      </div>
    </header>
  )
}
