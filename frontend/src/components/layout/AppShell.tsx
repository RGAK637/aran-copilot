import type { ReactNode } from 'react'
import { Bot, X } from 'lucide-react'
import type { RoleCapabilities } from '../../hooks/useAuthSession'
import type { UiTheme } from '../../hooks/useTheme'
import type { HealthResponse, PrincipalView } from '../../types/api'
import { DemoIdentityBar } from './DemoIdentityBar'
import { getVisibleNavItems, type NavTabId } from './nav'

interface AppShellProps {
  activeTab: NavTabId
  onSelectTab: (tab: NavTabId) => void
  capabilities: RoleCapabilities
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
  showCopilotRail: boolean
  mobileCopilotOpen: boolean
  onToggleMobileCopilot: () => void
  copilotPanel?: ReactNode
  children: ReactNode
}

export function AppShell({
  activeTab,
  onSelectTab,
  capabilities,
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
  showCopilotRail,
  mobileCopilotOpen,
  onToggleMobileCopilot,
  copilotPanel,
  children,
}: AppShellProps) {
  const navItems = getVisibleNavItems(capabilities)

  return (
    <div className="flex min-h-screen flex-col bg-canvas text-ink transition-colors duration-200">
      <DemoIdentityBar
        principals={principals}
        principal={principal}
        switching={switching}
        health={health}
        healthLoading={healthLoading}
        healthError={healthError}
        onSwitchPrincipal={onSwitchPrincipal}
        onRefreshMe={onRefreshMe}
        onRefreshHealth={onRefreshHealth}
        theme={theme}
        onToggleTheme={onToggleTheme}
      />

      <div className="mx-auto flex w-full max-w-[1680px] flex-1 flex-col lg:flex-row">
        <aside className="border-b border-border-subtle bg-surface/75 px-3 py-3 lg:w-60 lg:shrink-0 lg:border-b-0 lg:border-r lg:py-4">
          <nav aria-label="Operations console navigation" className="flex gap-1.5 overflow-x-auto lg:flex-col">
            {navItems.map((item) => {
              const Icon = item.icon
              const isActive = activeTab === item.id
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => onSelectTab(item.id)}
                  className={`flex shrink-0 items-center gap-2.5 rounded-xl border px-3 py-2 text-left transition ${
                    isActive
                      ? 'border-accent-border bg-accent-soft text-accent-text shadow-xs'
                      : 'border-transparent text-ink-secondary hover:border-border-subtle hover:bg-surface-subtle hover:text-ink'
                  }`}
                >
                  <Icon className={`h-4 w-4 shrink-0 ${isActive ? 'text-accent' : 'text-ink-muted'}`} />
                  <div className="min-w-0">
                    <div className="text-xs font-medium">{item.label}</div>
                    <div className="hidden truncate text-[10px] text-ink-muted lg:block">
                      {item.description}
                    </div>
                  </div>
                </button>
              )
            })}
          </nav>

          {showCopilotRail && copilotPanel && (
            <div className="mt-3 lg:hidden">
              <button
                type="button"
                onClick={onToggleMobileCopilot}
                className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-accent-border bg-accent-soft px-3 py-2 text-xs font-medium text-accent-text transition hover:bg-surface-hover"
              >
                <Bot className="h-4 w-4" />
                {mobileCopilotOpen ? 'Hide Case Copilot' : 'Open Case Copilot'}
              </button>
            </div>
          )}
        </aside>

        <main className="min-w-0 flex-1 p-4 lg:p-6">{children}</main>

        {showCopilotRail && copilotPanel && (
          <aside
            aria-label="Case-scoped AI Copilot"
            className="hidden lg:block lg:w-[400px] lg:shrink-0 lg:border-l lg:border-border-subtle lg:bg-surface/75 xl:w-[430px]"
          >
            <div className="sticky top-[57px] h-[calc(100vh-57px)]">{copilotPanel}</div>
          </aside>
        )}
      </div>

      {showCopilotRail && copilotPanel && mobileCopilotOpen && (
        <div className="fixed inset-0 z-40 flex justify-end bg-overlay backdrop-blur-[2px] lg:hidden">
          <div className="flex h-full w-full max-w-md flex-col border-l border-border-subtle bg-surface shadow-xl">
            <div className="flex items-center justify-between border-b border-border-subtle px-4 py-2.5">
              <span className="inline-flex items-center gap-2 text-xs font-semibold text-ink">
                <Bot className="h-4 w-4 text-accent" />
                Case Copilot Drawer
              </span>
              <button
                type="button"
                onClick={onToggleMobileCopilot}
                aria-label="Close Copilot Drawer"
                className="rounded-lg p-1 text-ink-muted hover:bg-surface-subtle hover:text-ink"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="min-h-0 flex-1">{copilotPanel}</div>
          </div>
        </div>
      )}
    </div>
  )
}
