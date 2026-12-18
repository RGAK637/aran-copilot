import { useMemo, useState } from 'react'
import { Bot, RotateCcw, Send, Sparkles } from 'lucide-react'
import type { CopilotSessionState } from '../../hooks/useCopilotSession'
import type {
  CaseDetail,
  Citation,
  DisputeQueueItem,
  HybridSearchHit,
} from '../../types/api'
import { EmptyState, ErrorBanner, LoadingState } from '../common/StateViews'
import { CitationModal } from './CitationModal'
import { CopilotMessage } from './CopilotMessage'

interface CopilotDrawerProps {
  activeCaseId: string | null
  activeDisputeId?: string
  activeMerchantId?: string
  caseDetail: CaseDetail | null
  disputes: DisputeQueueItem[]
  searchHits: HybridSearchHit[]
  canAccessRestricted: boolean
  copilot: CopilotSessionState
}

const QUICK_PROMPTS = [
  {
    label: 'Triage & Ring',
    prompt: 'Summarize fraud triage signals, shared hubs, and ring risk for this case.',
  },
  {
    label: 'POL-07 Check',
    prompt: 'Evaluate POL-07 representment readiness, due date, and missing evidence.',
  },
  {
    label: 'Merchant Risk',
    prompt: 'Assess merchant chargeback exposure and whether payout hold is warranted.',
  },
  {
    label: 'Full Review',
    prompt: 'Run a full case review across fraud triage, ring graph, disputes, and policy.',
  },
]

export function CopilotDrawer({
  activeCaseId,
  activeDisputeId = '',
  activeMerchantId = '',
  caseDetail,
  disputes,
  searchHits,
  canAccessRestricted,
  copilot,
}: CopilotDrawerProps) {
  const [input, setInput] = useState('')
  const [selectedCitation, setSelectedCitation] = useState<Citation | null>(null)

  const accessibleCitationIds = useMemo(() => {
    const ids = new Set<string>()
    if (caseDetail) {
      ids.add(caseDetail.case.case_id)
      if (caseDetail.case.ring_id) ids.add(caseDetail.case.ring_id)
      if (caseDetail.case.dispute_id) ids.add(caseDetail.case.dispute_id)
      caseDetail.transactions.forEach((t) => {
        ids.add(t.txn_id)
        if (t.merchant_id) ids.add(t.merchant_id)
      })
      caseDetail.chargebacks.forEach((cb) => ids.add(cb.dispute_id))
      caseDetail.documents.forEach((doc) => {
        if (!doc.restricted || canAccessRestricted) {
          ids.add(doc.doc_id)
        }
      })
    }
    disputes.forEach((d) => {
      ids.add(d.dispute_id)
      if (d.txn_id) ids.add(d.txn_id)
      if (d.merchant_id) ids.add(d.merchant_id)
    })
    searchHits.forEach((h) => {
      if (!h.restricted || canAccessRestricted) {
        ids.add(h.doc_id)
      }
    })
    // Allow backend-validated citations from messages unless explicitly known to be restricted
    const blockedRestrictedIds = new Set<string>()
    caseDetail?.documents.forEach((doc) => {
      if (doc.restricted && !canAccessRestricted) blockedRestrictedIds.add(doc.doc_id)
    })
    searchHits.forEach((h) => {
      if (h.restricted && !canAccessRestricted) blockedRestrictedIds.add(h.doc_id)
    })
    copilot.messages.forEach((m) => {
      m.citations?.forEach((c) => {
        if (!blockedRestrictedIds.has(c.source_id)) {
          ids.add(c.source_id)
        }
      })
    })
    return ids
  }, [caseDetail, disputes, searchHits, canAccessRestricted, copilot.messages])

  const handleSend = async (textToSend: string) => {
    const trimmed = textToSend.trim()
    if (!trimmed || copilot.sending || !activeCaseId) return
    setInput('')
    await copilot.sendMessage(trimmed, {
      disputeId: activeDisputeId,
      merchantId: activeMerchantId,
    })
  }

  return (
    <div className="flex h-full flex-col">
      {/* Header */}
      <div className="border-b border-border-subtle px-4 py-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Bot className="h-4 w-4 text-accent" />
            <div>
              <h2 className="text-xs font-semibold text-ink">
                Case-Scoped Copilot
              </h2>
              <p className="font-mono text-[10px] text-ink-muted">
                {activeCaseId ? `Case: ${activeCaseId}` : 'Select a case'}
                {copilot.sessionId ? ` • ${copilot.sessionId}` : ''}
              </p>
            </div>
          </div>

          {activeCaseId && (
            <button
              type="button"
              onClick={copilot.resetSession}
              disabled={copilot.sending}
              title="Start a fresh case-scoped session"
              className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-subtle px-2 py-1 text-[11px] text-ink-secondary hover:bg-surface-hover hover:text-ink disabled:opacity-50"
            >
              <RotateCcw className="h-3 w-3" />
              New
            </button>
          )}
        </div>

        {activeCaseId && (
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            {QUICK_PROMPTS.map((qp) => (
              <button
                key={qp.label}
                type="button"
                disabled={copilot.sending}
                onClick={() => void handleSend(qp.prompt)}
                className="inline-flex items-center gap-1 rounded-full border border-border-subtle bg-surface-subtle/70 px-2.5 py-1 text-[10px] font-medium text-ink-secondary transition hover:border-accent-border hover:bg-accent-soft hover:text-accent-text disabled:opacity-50"
              >
                <Sparkles className="h-2.5 w-2.5 text-accent" />
                {qp.label}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Messages Body */}
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
        {!activeCaseId ? (
          <EmptyState
            compact
            title="No case selected"
            description="Select an operational case to open its scoped Copilot session."
          />
        ) : copilot.loadingHistory ? (
          <LoadingState compact label="Verifying & loading case session..." />
        ) : copilot.messages.length === 0 && !copilot.error ? (
          <EmptyState
            compact
            title={`Ready for ${activeCaseId}`}
            description="Ask about fraud triage, NetworkX ring hubs, POL-07 representment, or merchant risk."
          />
        ) : (
          <>
            {copilot.messages.map((msg, idx) => (
              <CopilotMessage
                key={`${msg.run_id ?? msg.role}-${idx}`}
                message={msg}
                accessibleCitationIds={accessibleCitationIds}
                onSelectCitation={setSelectedCitation}
              />
            ))}
            {copilot.sending && (
              <LoadingState compact label="Running multi-agent copilot graph..." />
            )}
          </>
        )}

        {copilot.error && (
          <ErrorBanner
            compact
            title="Copilot error"
            message={copilot.error}
            onRetry={
              copilot.lastFailedQuery
                ? () =>
                    void copilot.retryLast({
                      disputeId: activeDisputeId,
                      merchantId: activeMerchantId,
                    })
                : copilot.reloadHistory
            }
          />
        )}
      </div>

      {/* Composer */}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void handleSend(input)
        }}
        className="border-t border-border-subtle bg-surface-subtle/60 p-3"
      >
        <div className="flex gap-2">
          <label htmlFor="copilot-query-input" className="sr-only">
            Ask Copilot about the active case
          </label>
          <input
            id="copilot-query-input"
            type="text"
            value={input}
            disabled={!activeCaseId || copilot.sending}
            onChange={(e) => setInput(e.target.value)}
            placeholder={
              activeCaseId
                ? `Ask Copilot about ${activeCaseId}...`
                : 'Select a case first...'
            }
            className="min-w-0 flex-1 rounded-lg border border-border-strong bg-surface px-3 py-2 text-xs text-ink placeholder:text-ink-muted focus:border-accent focus:outline-none disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={!activeCaseId || copilot.sending || !input.trim()}
            aria-label="Send message to Copilot"
            className="inline-flex items-center gap-1 rounded-lg bg-accent px-3 py-2 text-xs font-semibold text-ink-inverse transition hover:bg-accent-hover disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" />
          </button>
        </div>
        <p className="mt-1.5 text-[10px] text-ink-muted">
          Masked data only. Sensitive credentials / raw PANs are rejected by the backend trust boundary.
        </p>
      </form>

      <CitationModal
        citation={selectedCitation}
        caseDetail={caseDetail}
        disputes={disputes}
        searchHits={searchHits}
        onClose={() => setSelectedCitation(null)}
      />
    </div>
  )
}
