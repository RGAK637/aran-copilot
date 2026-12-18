import { useCallback, useEffect, useState } from 'react'
import { apiClient } from './api/client'
import { EmptyState, ErrorBanner, LoadingState } from './components/common/StateViews'
import { CopilotDrawer } from './components/copilot/CopilotDrawer'
import { AppShell } from './components/layout/AppShell'
import { getVisibleNavItems, type NavTabId } from './components/layout/nav'
import { useAsyncResource } from './hooks/useAsyncResource'
import { useAuthSession } from './hooks/useAuthSession'
import { useCopilotSession } from './hooks/useCopilotSession'
import { useTheme } from './hooks/useTheme'
import { ApprovalsPage } from './pages/ApprovalsPage'
import { CasesPage } from './pages/CasesPage'
import { DisputesPage } from './pages/DisputesPage'
import { MerchantPortalPage } from './pages/MerchantPortalPage'
import { SecurityUsagePage } from './pages/SecurityUsagePage'
import type { DisputeQueueItem, HybridSearchHit } from './types/api'

export function App() {
  const auth = useAuthSession()
  const { theme, toggleTheme } = useTheme()
  const healthFetcher = useCallback((signal: AbortSignal) => apiClient.getHealth(signal), [])
  const healthState = useAsyncResource(healthFetcher, [])

  const [activeTab, setActiveTab] = useState<NavTabId>('cases')
  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(null)
  const [mobileCopilotOpen, setMobileCopilotOpen] = useState(false)
  const [loadedDisputes, setLoadedDisputes] = useState<DisputeQueueItem[]>([])
  const [loadedSearchHits, setLoadedSearchHits] = useState<HybridSearchHit[]>([])
  const [approvalsRefreshNonce, setApprovalsRefreshNonce] = useState(0)

  useEffect(() => {
    const visible = getVisibleNavItems(auth.capabilities)
    if (visible.length > 0 && !visible.some((item) => item.id === activeTab)) {
      setActiveTab(visible[0].id)
    }
  }, [auth.capabilities, activeTab])

  useEffect(() => {
    setLoadedDisputes([])
    setLoadedSearchHits([])
  }, [auth.principal?.principal_id])

  const casesFetcher = useCallback(
    (signal: AbortSignal) =>
      auth.token ? apiClient.listCases(auth.token, signal) : Promise.resolve([]),
    [auth.token],
  )
  const casesState = useAsyncResource(casesFetcher, [auth.token, auth.principal?.principal_id], {
    enabled: Boolean(auth.token && auth.capabilities.isInternalOps),
  })

  useEffect(() => {
    const list = casesState.data ?? []
    if (list.length === 0) {
      setSelectedCaseId(null)
      return
    }
    if (!selectedCaseId || !list.some((c) => c.case_id === selectedCaseId)) {
      setSelectedCaseId(list[0].case_id)
    }
  }, [casesState.data, selectedCaseId])

  const caseDetailFetcher = useCallback(
    (signal: AbortSignal) =>
      auth.token && selectedCaseId
        ? apiClient.getCaseDetail(auth.token, selectedCaseId, signal)
        : Promise.reject(new Error('No case selected')),
    [auth.token, selectedCaseId],
  )
  const caseDetailState = useAsyncResource(
    caseDetailFetcher,
    [auth.token, auth.principal?.principal_id, selectedCaseId],
    { enabled: Boolean(auth.token && auth.capabilities.isInternalOps && selectedCaseId) },
  )

  const copilot = useCopilotSession({
    token: auth.token,
    principalId: auth.principal?.principal_id ?? null,
    activeCaseId: selectedCaseId,
    enabled: Boolean(auth.token && auth.capabilities.isInternalOps && selectedCaseId),
  })

  const activeMerchantId = caseDetailState.data?.transactions[0]?.merchant_id ?? ''
  const activeDisputeId = caseDetailState.data?.case.dispute_id ?? ''

  const showCopilotRail = Boolean(
    auth.token && auth.principal && auth.capabilities.isInternalOps,
  )

  return (
    <AppShell
      activeTab={activeTab}
      onSelectTab={setActiveTab}
      capabilities={auth.capabilities}
      principals={auth.principals}
      principal={auth.principal}
      switching={auth.switching}
      health={healthState.data}
      healthLoading={healthState.loading}
      healthError={healthState.error}
      onSwitchPrincipal={(id) => void auth.switchPrincipal(id)}
      onRefreshMe={() => void auth.refreshMe()}
      onRefreshHealth={healthState.reload}
      theme={theme}
      onToggleTheme={toggleTheme}
      showCopilotRail={showCopilotRail}
      mobileCopilotOpen={mobileCopilotOpen}
      onToggleMobileCopilot={() => setMobileCopilotOpen((v) => !v)}
      copilotPanel={
        showCopilotRail ? (
          <CopilotDrawer
            activeCaseId={selectedCaseId}
            activeDisputeId={activeDisputeId}
            activeMerchantId={activeMerchantId}
            caseDetail={caseDetailState.data}
            disputes={loadedDisputes}
            searchHits={loadedSearchHits}
            canAccessRestricted={auth.capabilities.canAccessRestricted}
            copilot={copilot}
          />
        ) : undefined
      }
    >
      {auth.loading ? (
        <LoadingState label="Initializing demo identity session..." />
      ) : auth.error ? (
        <ErrorBanner
          title="Authentication Bootstrap Error"
          message={auth.error}
          onRetry={auth.retryBootstrap}
        />
      ) : !auth.principal || !auth.token ? (
        <EmptyState
          title="No active principal"
          description="Select a demo principal from the header switcher to start."
        />
      ) : activeTab === 'cases' && auth.capabilities.isInternalOps ? (
        <CasesPage
          token={auth.token}
          principal={auth.principal}
          capabilities={auth.capabilities}
          cases={casesState.data ?? []}
          casesLoading={casesState.loading}
          casesError={casesState.error}
          onRetryCases={casesState.reload}
          selectedCaseId={selectedCaseId}
          onSelectCase={setSelectedCaseId}
          caseDetail={caseDetailState.data}
          caseDetailLoading={caseDetailState.loading}
          caseDetailError={caseDetailState.error}
          onRetryCaseDetail={caseDetailState.reload}
        />
      ) : activeTab === 'disputes' && auth.capabilities.isInternalOps ? (
        <DisputesPage
          token={auth.token}
          principal={auth.principal}
          capabilities={auth.capabilities}
          onDisputesLoaded={setLoadedDisputes}
          onSearchHitsLoaded={setLoadedSearchHits}
          onApprovalCreated={() => setApprovalsRefreshNonce((n) => n + 1)}
        />
      ) : activeTab === 'approvals' && auth.capabilities.isInternalOps ? (
        <ApprovalsPage
          token={auth.token}
          principal={auth.principal}
          refreshNonce={approvalsRefreshNonce}
        />
      ) : activeTab === 'security' && auth.capabilities.canViewSecurityUsage ? (
        <SecurityUsagePage
          token={auth.token}
          principal={auth.principal}
          capabilities={auth.capabilities}
        />
      ) : activeTab === 'merchant' && auth.capabilities.isMerchantUser ? (
        <MerchantPortalPage token={auth.token} principal={auth.principal} />
      ) : (
        <EmptyState
          title="Unauthorized workspace"
          description="Your current demo identity does not have access to this workspace."
        />
      )}
    </AppShell>
  )
}

export default App
