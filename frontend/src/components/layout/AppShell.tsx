import type { ReactNode } from 'react'
import { Bot, X } from 'lucide-react'
import type { RoleCapabilities } from '../../hooks/useAuthSession'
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
  showCopilotRail,
  mobileCopilotOpen,
  onToggleMobileCopilot,
  copilotPanel,
  children,
}: AppShellProps) {
  const navItems = getVisibleNavItems(capabilities)

  return (
    <div className="flex min-h-screen flex-col bg-slate-950 text-slate-100">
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
      />

      <div className="mx-auto flex w-full max-w-[1680px] flex-1 flex-col lg:flex-row">
        <aside className="border-b border-slate-800 bg-slate-900/50 px-3 py-3 lg:w-60 lg:shrink-0 lg:border-b-0 lg:border-r lg:py-4">
          <nav aria-label="Operations console navigation" className="flex gap-1.5 overflow-x-auto lg:flex-col">
            {navItems.map((item) => {
              const Icon = item.icon
              const isActive = activeTab === item.id
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => onSelectTab(item.id)}
                  className={`flex shrink-0 items-center gap-2.5 rounded-lg border px-3 py-2 text-left transition ${
                    isActive
                      ? 'border-sky-500/40 bg-sky-500/10 text-sky-200'
                      : 'border-transparent text-slate-300 hover:border-slate-800 hover:bg-slate-800/60 hover:text-slate-100'
                  }`}
                >
                  <Icon className={`h-4 w-4 shrink-0 ${isActive ? 'text-sky-400' : 'text-slate-400'}`} />
                  <div className="min-w-0">
                    <div className="text-xs font-medium">{item.label}</div>
                    <div className="hidden truncate text-[10px] text-slate-400 lg:block">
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
                className="inline-flex w-full items-center justify-center gap-2 rounded-lg border border-sky-500/40 bg-sky-500/10 px-3 py-2 text-xs font-medium text-sky-200 hover:bg-sky-500/20"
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
            className="hidden lg:block lg:w-[400px] lg:shrink-0 lg:border-l lg:border-slate-800 lg:bg-slate-900/40 xl:w-[430px]"
          >
            <div className="sticky top-[57px] h-[calc(100vh-57px)]">{copilotPanel}</div>
          </aside>
        )}
      </div>

      {showCopilotRail && copilotPanel && mobileCopilotOpen && (
        <div className="fixed inset-0 z-40 flex justify-end bg-slate-950/75 backdrop-blur-sm lg:hidden">
          <div className="flex h-full w-full max-w-md flex-col border-l border-slate-800 bg-slate-900 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-2.5">
              <span className="inline-flex items-center gap-2 text-xs font-semibold text-slate-200">
                <Bot className="h-4 w-4 text-sky-400" />
                Case Copilot Drawer
              </span>
              <button
                type="button"
                onClick={onToggleMobileCopilot}
                aria-label="Close Copilot Drawer"
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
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
