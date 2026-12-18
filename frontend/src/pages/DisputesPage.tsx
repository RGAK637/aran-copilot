import { useCallback, useEffect, useState } from 'react'
import { apiClient } from '../api/client'
import { EmptyState, ErrorBanner, LoadingState } from '../components/common/StateViews'
import { ActionProposalForm } from '../components/disputes/ActionProposalForm'
import { DisputeDetailCard } from '../components/disputes/DisputeDetailCard'
import { DisputeQueueList } from '../components/disputes/DisputeQueueList'
import { HybridSearchBox } from '../components/disputes/HybridSearchBox'
import { useAsyncResource } from '../hooks/useAsyncResource'
import type { RoleCapabilities } from '../hooks/useAuthSession'
import type {
  DisputeQueueItem,
  HybridSearchHit,
  PrincipalView,
} from '../types/api'

interface DisputesPageProps {
  token: string
  principal: PrincipalView
  capabilities: RoleCapabilities
  onDisputesLoaded?: (disputes: DisputeQueueItem[]) => void
  onSearchHitsLoaded?: (hits: HybridSearchHit[]) => void
  onApprovalCreated?: () => void
}

export function DisputesPage({
  token,
  principal,
  capabilities,
  onDisputesLoaded,
  onSearchHitsLoaded,
  onApprovalCreated,
}: DisputesPageProps) {
  const [selectedDisputeId, setSelectedDisputeId] = useState<string | null>(null)

  const disputesFetcher = useCallback(
    (signal: AbortSignal) => apiClient.listDisputes(token, undefined, signal),
    [token],
  )
  const disputesState = useAsyncResource(
    disputesFetcher,
    [token, principal.principal_id],
  )

  useEffect(() => {
    const items = disputesState.data ?? []
    onDisputesLoaded?.(items)
    if (items.length === 0) {
      setSelectedDisputeId(null)
      return
    }
    if (!selectedDisputeId || !items.some((d) => d.dispute_id === selectedDisputeId)) {
      setSelectedDisputeId(items[0].dispute_id)
    }
  }, [disputesState.data, selectedDisputeId, onDisputesLoaded])

  const selectedDispute =
    (disputesState.data ?? []).find((d) => d.dispute_id === selectedDisputeId) ?? null

  const merchantFetcher = useCallback(
    (signal: AbortSignal) =>
      selectedDispute?.merchant_id
        ? apiClient.getMerchant(token, selectedDispute.merchant_id, signal)
        : Promise.reject(new Error('No merchant')),
    [token, selectedDispute?.merchant_id],
  )
  const merchantState = useAsyncResource(
    merchantFetcher,
    [token, principal.principal_id, selectedDispute?.merchant_id],
    { enabled: Boolean(token && selectedDispute?.merchant_id) },
  )

  if (disputesState.loading) {
    return <LoadingState label="Loading deadline-sorted dispute queue..." />
  }

  if (disputesState.error) {
    return (
      <ErrorBanner
        title="Unable to load disputes"
        message={disputesState.error}
        onRetry={disputesState.reload}
      />
    )
  }

  const disputes = disputesState.data ?? []
  if (disputes.length === 0) {
    return (
      <EmptyState
        title="No disputes in queue"
        description="There are currently no chargebacks to review."
      />
    )
  }

  return (
    <div className="grid grid-cols-1 gap-5 xl:grid-cols-[310px_minmax(0,1fr)]">
      <div>
        <DisputeQueueList
          disputes={disputes}
          selectedDisputeId={selectedDisputeId}
          onSelectDispute={setSelectedDisputeId}
        />
      </div>

      <div className="min-w-0 space-y-5">
        {!selectedDispute ? (
          <EmptyState
            title="Select a dispute"
            description="Choose a chargeback from the queue to inspect merchant exposure, run hybrid search, or propose a POL-07 action."
          />
        ) : (
          <>
            <DisputeDetailCard
              dispute={selectedDispute}
              merchant={merchantState.data}
              merchantLoading={merchantState.loading}
              merchantError={merchantState.error}
              onRetryMerchant={merchantState.reload}
            />

            <HybridSearchBox
              key={selectedDispute.dispute_id}
              token={token}
              defaultMerchantId={selectedDispute.merchant_id}
              defaultReasonCode={selectedDispute.reason_code}
              onHitsLoaded={onSearchHitsLoaded}
            />

            <ActionProposalForm
              token={token}
              principal={principal}
              dispute={selectedDispute}
              canPropose={capabilities.canProposeActions}
              onProposalCreated={() => onApprovalCreated?.()}
            />
          </>
        )}
      </div>
    </div>
  )
}
