import { useEffect, useState } from 'react'
import { CheckCircle2, ShieldCheck } from 'lucide-react'
import { ApiError, apiClient } from '../../api/client'
import type {
  ActionType,
  ApprovalRecord,
  DisputeQueueItem,
  PrincipalView,
} from '../../types/api'
import { Pol07StageBadge } from '../common/StatusBadges'

interface ActionProposalFormProps {
  token: string
  principal: PrincipalView
  dispute: DisputeQueueItem
  canPropose: boolean
  onProposalCreated?: (record: ApprovalRecord) => void
}

function generateIdempotencyKey(disputeId: string, actionType: ActionType): string {
  const rand = Math.random().toString(36).slice(2, 8)
  return `ui-${disputeId}-${actionType}-${rand}`
}

export function ActionProposalForm({
  token,
  principal,
  dispute,
  canPropose,
  onProposalCreated,
}: ActionProposalFormProps) {
  const [actionType, setActionType] = useState<ActionType>('submit_representment')
  const [caseId, setCaseId] = useState('')
  const [amountInr, setAmountInr] = useState(String(dispute.amount_inr))
  const [reason, setReason] = useState('')
  const [expectedImpact, setExpectedImpact] = useState('')
  const [rollbackPlan, setRollbackPlan] = useState('')
  const [citedDocs, setCitedDocs] = useState(dispute.evidence_refs.join(', '))
  const [proofDocId, setProofDocId] = useState(dispute.evidence_refs[0] ?? '')
  const [verifiedRecipientSigned, setVerifiedRecipientSigned] = useState(false)
  const [proofNotes, setProofNotes] = useState('')
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    generateIdempotencyKey(dispute.dispute_id, 'submit_representment'),
  )
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [createdRecord, setCreatedRecord] = useState<ApprovalRecord | null>(null)

  useEffect(() => {
    setAmountInr(String(dispute.amount_inr))
    setCitedDocs(dispute.evidence_refs.join(', '))
    setProofDocId(dispute.evidence_refs[0] ?? '')
    setIdempotencyKey(generateIdempotencyKey(dispute.dispute_id, actionType))
    setError(null)
    setCreatedRecord(null)
  }, [dispute.dispute_id, dispute.amount_inr, dispute.evidence_refs, actionType])

  if (!canPropose) {
    return (
      <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-4 text-xs text-slate-400">
        Proposing privileged POL-07 actions is disabled for role{' '}
        <span className="font-mono text-slate-200">{principal.role}</span>.
      </section>
    )
  }

  const isMerchantAction =
    actionType === 'hold_merchant_payout' || actionType === 'release_merchant_payout'
  const isRepresentment = actionType === 'submit_representment'

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSubmitting(true)
    setError(null)
    setCreatedRecord(null)

    const citedList = citedDocs
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)

    const parsedAmount = Number(amountInr)
    try {
      const record = await apiClient.proposeApproval(
        token,
        {
          action_type: actionType,
          case_id: caseId.trim(),
          dispute_id: isMerchantAction ? '' : dispute.dispute_id,
          merchant_id: dispute.merchant_id,
          target: isMerchantAction ? dispute.merchant_id : dispute.dispute_id,
          amount_inr: Number.isFinite(parsedAmount) && parsedAmount >= 0 ? parsedAmount : 0,
          currency: dispute.currency || 'INR',
          reason: reason.trim(),
          expected_impact: expectedImpact.trim(),
          rollback_plan: rollbackPlan.trim(),
          cited_evidence_ids: citedList,
          evidence_verification: isRepresentment && proofDocId.trim()
            ? {
                doc_id: proofDocId.trim(),
                verified_recipient_signed: verifiedRecipientSigned,
                verified_by: principal.principal_id,
                verified_role: principal.role,
                notes: proofNotes.trim(),
              }
            : null,
          idempotency_key: idempotencyKey.trim() || null,
        },
        idempotencyKey.trim() || undefined,
      )
      setCreatedRecord(record)
      onProposalCreated?.(record)
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `${err.detail} (HTTP ${err.status})`
          : err instanceof Error
            ? err.message
            : 'Unable to submit approval proposal',
      )
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-emerald-400" />
          <div>
            <h3 className="text-sm font-semibold text-slate-100">
              Propose Privileged Action (POL-07 Gated)
            </h3>
            <p className="text-[11px] text-slate-400">
              Proposals never auto-execute; all transitions pass through human approval gates.
            </p>
          </div>
        </div>
      </div>

      <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="proposal-action-type" className="block text-[11px] text-slate-300">
              Action Type
            </label>
            <select
              id="proposal-action-type"
              value={actionType}
              onChange={(e) => setActionType(e.target.value as ActionType)}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
            >
              <option value="submit_representment">submit_representment</option>
              <option value="accept_chargeback">accept_chargeback</option>
              <option value="hold_merchant_payout">hold_merchant_payout</option>
              <option value="release_merchant_payout">release_merchant_payout</option>
            </select>
          </div>

          <div>
            <label htmlFor="proposal-case-id" className="block text-[11px] text-slate-300">
              Linked Case ID (optional)
            </label>
            <input
              id="proposal-case-id"
              type="text"
              value={caseId}
              onChange={(e) => setCaseId(e.target.value)}
              placeholder="e.g., CASE-R03"
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="proposal-amount" className="block text-[11px] text-slate-300">
              Amount ({dispute.currency})
            </label>
            <input
              id="proposal-amount"
              type="number"
              min="0"
              step="0.01"
              value={amountInr}
              onChange={(e) => setAmountInr(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="proposal-cited" className="block text-[11px] text-slate-300">
              Cited Evidence Doc IDs (comma-separated)
            </label>
            <input
              id="proposal-cited"
              type="text"
              value={citedDocs}
              onChange={(e) => setCitedDocs(e.target.value)}
              placeholder="DOC-EV-01, DOC-POL-07"
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="proposal-idempotency" className="block text-[11px] text-slate-300">
              Idempotency-Key Header
            </label>
            <div className="mt-1 flex gap-1.5">
              <input
                id="proposal-idempotency"
                type="text"
                value={idempotencyKey}
                onChange={(e) => setIdempotencyKey(e.target.value)}
                className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={() =>
                  setIdempotencyKey(generateIdempotencyKey(dispute.dispute_id, actionType))
                }
                className="rounded-lg border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-700"
              >
                New Key
              </button>
            </div>
          </div>
        </div>

        {isRepresentment && (
          <div className="space-y-2.5 rounded-lg border border-sky-500/30 bg-sky-500/5 p-3">
            <div className="text-[11px] font-semibold text-sky-200">
              POL-07 Delivery Proof Attestation (Required for Representment)
            </div>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              <div>
                <label htmlFor="proof-doc-id" className="block text-[11px] text-slate-300">
                  Delivery Proof Doc ID
                </label>
                <input
                  id="proof-doc-id"
                  type="text"
                  value={proofDocId}
                  onChange={(e) => setProofDocId(e.target.value)}
                  placeholder="DOC-EV-..."
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <div>
                <label htmlFor="proof-notes" className="block text-[11px] text-slate-300">
                  Attestation Notes
                </label>
                <input
                  id="proof-notes"
                  type="text"
                  value={proofNotes}
                  onChange={(e) => setProofNotes(e.target.value)}
                  placeholder="Confirmed recipient signature & tracking match"
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>

            <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] text-slate-200">
              <input
                type="checkbox"
                checked={verifiedRecipientSigned}
                onChange={(e) => setVerifiedRecipientSigned(e.target.checked)}
                className="rounded border-slate-600 bg-slate-900 text-sky-500"
              />
              I attest ({principal.principal_id}, {principal.role}) that this document proves
              recipient-signed delivery.
            </label>
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="proposal-reason" className="block text-[11px] text-slate-300">
              Justification / Reason
            </label>
            <textarea
              id="proposal-reason"
              rows={2}
              required
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Why this action is recommended..."
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="proposal-impact" className="block text-[11px] text-slate-300">
              Expected Impact
            </label>
            <textarea
              id="proposal-impact"
              rows={2}
              value={expectedImpact}
              onChange={(e) => setExpectedImpact(e.target.value)}
              placeholder="Financial / merchant settlement impact..."
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="proposal-rollback" className="block text-[11px] text-slate-300">
              Rollback Plan
            </label>
            <textarea
              id="proposal-rollback"
              rows={2}
              value={rollbackPlan}
              onChange={(e) => setRollbackPlan(e.target.value)}
              placeholder="How to reverse if needed..."
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
            />
          </div>
        </div>

        {error && (
          <div
            role="alert"
            className="rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200"
          >
            {error}
          </div>
        )}

        {createdRecord && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-500/40 bg-emerald-950/30 px-3 py-2 text-xs text-emerald-100">
            <div className="inline-flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
              <span>
                Proposal created:{' '}
                <span className="font-mono font-semibold">{createdRecord.approval_id}</span>
              </span>
            </div>
            <Pol07StageBadge
              stage={createdRecord.approval_stage}
              requiresFraudSignoff={createdRecord.requires_fraud_signoff}
              requiresSecondApprover={createdRecord.requires_second_approver}
            />
          </div>
        )}

        <div className="flex justify-end">
          <button
            type="submit"
            disabled={submitting || !reason.trim()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-50"
          >
            {submitting ? 'Submitting Proposal...' : 'Submit Approval Proposal'}
          </button>
        </div>
      </form>
    </section>
  )
}
