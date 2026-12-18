import { useCallback, useEffect, useState } from 'react'
import { apiClient } from '../api/client'
import { CaseDetailView } from '../components/cases/CaseDetailView'
import { CaseList } from '../components/cases/CaseList'
import { UnmaskModal } from '../components/cases/UnmaskModal'
import { EmptyState, ErrorBanner, LoadingState } from '../components/common/StateViews'
import { useAsyncResource } from '../hooks/useAsyncResource'
import type { RoleCapabilities } from '../hooks/useAuthSession'
import type { CaseDetail, CaseRecord, PrincipalView } from '../types/api'

interface CasesPageProps {
  token: string
  principal: PrincipalView
  capabilities: RoleCapabilities
  cases: CaseRecord[]
  casesLoading: boolean
  casesError: string | null
  onRetryCases: () => void
  selectedCaseId: string | null
  onSelectCase: (caseId: string) => void
  caseDetail: CaseDetail | null
  caseDetailLoading: boolean
  caseDetailError: string | null
  onRetryCaseDetail: () => void
}

interface UnmaskTarget {
  token: string
  label: string
  disputeId?: string
}

export function CasesPage({
  token,
  principal,
  capabilities,
  cases,
  casesLoading,
  casesError,
  onRetryCases,
  selectedCaseId,
  onSelectCase,
  caseDetail,
  caseDetailLoading,
  caseDetailError,
  onRetryCaseDetail,
}: CasesPageProps) {
  const [fullNetworkGraphMode, setFullNetworkGraphMode] = useState(false)
  const [unmaskTarget, setUnmaskTarget] = useState<UnmaskTarget | null>(null)

  // Clear any active unmask dialog when principal or selected case changes
  useEffect(() => {
    setUnmaskTarget(null)
  }, [principal.principal_id, selectedCaseId])

  const ringGraphFetcher = useCallback(
    (signal: AbortSignal) => {
      if (fullNetworkGraphMode) {
        return apiClient.getFullRingGraph(token, signal)
      }
      if (!selectedCaseId) {
        return Promise.resolve({ nodes: [], edges: [], rings: [], non_ring_entities: [] })
      }
      return apiClient.getCaseRingGraph(token, selectedCaseId, signal)
    },
    [token, selectedCaseId, fullNetworkGraphMode],
  )

  const ringGraphState = useAsyncResource(
    ringGraphFetcher,
    [token, selectedCaseId, fullNetworkGraphMode],
    { enabled: Boolean(token && (fullNetworkGraphMode || selectedCaseId)) },
  )

  const similarFetcher = useCallback(
    (signal: AbortSignal) =>
      selectedCaseId
        ? apiClient.listSimilarCases(token, selectedCaseId, 5, signal)
        : Promise.resolve([]),
    [token, selectedCaseId],
  )

  const similarState = useAsyncResource(similarFetcher, [token, selectedCaseId], {
    enabled: Boolean(token && selectedCaseId),
  })

  if (casesLoading) {
    return <LoadingState label="Loading operational cases..." />
  }

  if (casesError) {
    return (
      <ErrorBanner
        title="Unable to load cases"
        message={casesError}
        onRetry={onRetryCases}
      />
    )
  }

  if (cases.length === 0) {
    return (
      <EmptyState
        title="No accessible cases"
        description="No operational cases are currently visible for your role."
      />
    )
  }

  return (
    <div className="grid grid-cols-1 gap-5 xl:grid-cols-[310px_minmax(0,1fr)]">
      <div>
        <CaseList
          cases={cases}
          selectedCaseId={selectedCaseId}
          onSelectCase={onSelectCase}
        />
      </div>

      <div className="min-w-0">
        {!selectedCaseId ? (
          <EmptyState
            title="Select a case"
            description="Choose a case from the queue to inspect masked transactions, ring graph, and documents."
          />
        ) : caseDetailLoading ? (
          <LoadingState label={`Loading ${selectedCaseId}...`} />
        ) : caseDetailError ? (
          <ErrorBanner
            title={`Unable to load case ${selectedCaseId}`}
            message={caseDetailError}
            onRetry={onRetryCaseDetail}
          />
        ) : !caseDetail ? (
          <EmptyState title="Case not found" />
        ) : (
          <CaseDetailView
            detail={caseDetail}
            ringGraph={ringGraphState.data}
            ringGraphLoading={ringGraphState.loading}
            ringGraphError={ringGraphState.error}
            onRetryRingGraph={ringGraphState.reload}
            fullNetworkGraphMode={fullNetworkGraphMode}
            onToggleFullNetworkGraph={setFullNetworkGraphMode}
            similarCases={similarState.data ?? []}
            similarLoading={similarState.loading}
            similarError={similarState.error}
            onRetrySimilar={similarState.reload}
            onSelectCase={onSelectCase}
            canUnmask={capabilities.canUnmask}
            onRequestUnmask={(tok, label, disputeId) =>
              setUnmaskTarget({ token: tok, label, disputeId })
            }
          />
        )}
      </div>

      <UnmaskModal
        isOpen={Boolean(unmaskTarget && capabilities.canUnmask)}
        tokenValue={unmaskTarget?.token ?? ''}
        tokenLabel={unmaskTarget?.label ?? ''}
        authToken={token}
        principalId={principal.principal_id}
        caseId={selectedCaseId ?? ''}
        disputeId={unmaskTarget?.disputeId ?? ''}
        onClose={() => setUnmaskTarget(null)}
      />
    </div>
  )
}
