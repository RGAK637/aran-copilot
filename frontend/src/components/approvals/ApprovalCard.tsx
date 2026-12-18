import { useState } from 'react'
import {
  Ban,
  Check,
  CheckCheck,
  Play,
  RotateCcw,
  ShieldCheck,
} from 'lucide-react'
import { ApiError, apiClient } from '../../api/client'
import type { ApprovalRecord, PrincipalView } from '../../types/api'
import { Pol07StageBadge } from '../common/StatusBadges'

interface ApprovalCardProps {
  record: ApprovalRecord
  token: string
  principal: PrincipalView
  onUpdated: (updated: ApprovalRecord) => void
}

const APPROVER_ROLES_BY_ACTION: Record<string, Set<string>> = {
  submit_representment: new Set(['dispute_analyst', 'fraud_lead', 'compliance_officer']),
  accept_chargeback: new Set(['dispute_analyst', 'fraud_lead', 'compliance_officer']),
  hold_merchant_payout: new Set(['fraud_lead', 'compliance_officer']),
  release_merchant_payout: new Set(['fraud_lead', 'compliance_officer']),
}

export function ApprovalCard({
  record,
  token,
  principal,
  onUpdated,
}: ApprovalCardProps) {
  const [comment, setComment] = useState('')
  const [reasonInput, setReasonInput] = useState('')
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const role = principal.role.trim().toLowerCase()
  const approverRoles = APPROVER_ROLES_BY_ACTION[record.action_type] ?? new Set<string>()
  const isApproverRole = approverRoles.has(role)

  const priorActors = new Set(
    [record.requested_by, record.fraud_signoff_by, record.approved_by].filter(Boolean),
  )
  const isSelfActor = priorActors.has(principal.principal_id)

  const canFraudSignoff =
    record.status === 'proposed' &&
    record.approval_stage === 'awaiting_fraud_signoff' &&
    role === 'fraud_lead' &&
    principal.principal_id !== record.requested_by

  const canApprove =
    record.status === 'proposed' &&
    (record.approval_stage === 'awaiting_approval' ||
      record.approval_stage === 'awaiting_second_approval') &&
    isApproverRole &&
    !isSelfActor

  const canReject =
    (record.status === 'proposed' || record.status === 'approved') && isApproverRole

  const canExecute = record.status === 'approved' && isApproverRole
  const canVerify = record.status === 'executed' && isApproverRole
  const canReverse =
    (record.status === 'executed' || record.status === 'verified') && isApproverRole

  const runTransition = async (
    label: string,
    fn: () => Promise<ApprovalRecord>,
  ) => {
    setBusyAction(label)
    setError(null)
    try {
      const updated = await fn()
      setComment('')
      setReasonInput('')
      onUpdated(updated)
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `${err.detail} (HTTP ${err.status})`
          : err instanceof Error
            ? err.message
            : `Action '${label}' failed`,
      )
    } finally {
      setBusyAction(null)
    }
  }

  return (
    <article className="rounded-xl border border-border-subtle bg-surface p-4 text-xs shadow-xs">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-sm font-semibold text-accent-text">
              {record.action_type}
            </span>
            <span className="rounded-md border border-border-subtle bg-surface-subtle px-2 py-0.5 font-mono text-[11px] text-ink-secondary">
              target: {record.target || record.dispute_id || record.case_id}
            </span>
            <span className="font-mono font-semibold text-ink">
              {record.currency} {Number(record.amount_inr).toLocaleString('en-IN')}
            </span>
          </div>
          <div className="mt-1 font-mono text-[10px] text-ink-muted">
            ID: {record.approval_id}
            {record.case_id ? ` • Case: ${record.case_id}` : ''}
            {record.dispute_id ? ` • Dispute: ${record.dispute_id}` : ''}
          </div>
        </div>

        <Pol07StageBadge
          stage={record.approval_stage}
          requiresFraudSignoff={record.requires_fraud_signoff}
          requiresSecondApprover={record.requires_second_approver}
        />
      </div>

      <div className="mt-3 grid grid-cols-1 gap-2 rounded-lg border border-border-subtle bg-surface-subtle/55 p-3 sm:grid-cols-3">
        <div>
          <div className="text-[10px] uppercase tracking-wider text-ink-muted">Reason</div>
          <p className="mt-0.5 text-ink">{record.reason || '—'}</p>
        </div>
        <div>
          <div className="text-[10px] uppercase tracking-wider text-ink-muted">
            Expected Impact
          </div>
          <p className="mt-0.5 text-ink-secondary">{record.expected_impact || '—'}</p>
        </div>
        <div>
          <div className="text-[10px] uppercase tracking-wider text-ink-muted">
            Rollback Plan
          </div>
          <p className="mt-0.5 text-ink-secondary">{record.rollback_plan || '—'}</p>
        </div>
      </div>

      {/* Audit Trail */}
      <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-muted">
        <span>
          Proposed: <span className="font-mono text-ink">{record.requested_by}</span> (
          {record.requested_role})
        </span>
        {record.fraud_signoff_by && (
          <span>
            Fraud Sign-Off:{' '}
            <span className="font-mono text-plum-text">{record.fraud_signoff_by}</span>
          </span>
        )}
        {record.approved_by && (
          <span>
            Approved: <span className="font-mono text-sage-text">{record.approved_by}</span>
          </span>
        )}
        {record.second_approver_by && (
          <span>
            2nd Approver:{' '}
            <span className="font-mono text-accent-text">{record.second_approver_by}</span>
          </span>
        )}
        {record.executed_at && (
          <span>
            Executed: <span className="font-mono text-teal-text">{record.executed_at}</span>
          </span>
        )}
        {record.verified_by && (
          <span>
            Verified: <span className="font-mono text-sage-text">{record.verified_by}</span>
          </span>
        )}
        {record.rejected_by && (
          <span className="text-clay-text">
            Rejected by {record.rejected_by}: {record.rejection_reason}
          </span>
        )}
        {record.reversed_by && (
          <span className="text-ochre-text">
            Reversed by {record.reversed_by}: {record.reversal_reason}
          </span>
        )}
      </div>

      {record.evidence && (
        <div className="mt-2 text-[11px] text-ink-muted">
          Evidence: <span className="font-mono text-accent-text">{record.evidence}</span>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="mt-3 rounded-lg border border-clay-border bg-clay-soft px-3 py-2 text-xs text-clay-text"
        >
          {error}
        </div>
      )}

      {/* Lifecycle Controls */}
      {(canFraudSignoff || canApprove || canReject || canExecute || canVerify || canReverse) && (
        <div className="mt-3 space-y-2.5 border-t border-border-subtle pt-3">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {(canFraudSignoff || canApprove || canVerify) && (
              <input
                type="text"
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                placeholder="Optional sign-off / approval / verification notes..."
                aria-label="Approval comment or verification notes"
                className="rounded-lg border border-border-strong bg-canvas px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />
            )}

            {(canReject || canReverse) && (
              <input
                type="text"
                value={reasonInput}
                onChange={(e) => setReasonInput(e.target.value)}
                placeholder={
                  canReverse
                    ? 'Mandatory reversal reason...'
                    : 'Mandatory rejection reason...'
                }
                aria-label="Mandatory rejection or reversal reason"
                className="rounded-lg border border-border-strong bg-canvas px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />
            )}
          </div>

          <div className="flex flex-wrap gap-2">
            {canFraudSignoff && (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() =>
                  void runTransition('fraud-signoff', () =>
                    apiClient.grantFraudSignoff(token, record.approval_id, comment),
                  )
                }
                className="inline-flex items-center gap-1 rounded-lg bg-plum px-3 py-1.5 text-xs font-semibold text-ink-inverse transition hover:bg-plum-hover disabled:opacity-50"
              >
                <ShieldCheck className="h-3.5 w-3.5" />
                {busyAction === 'fraud-signoff' ? 'Signing Off...' : 'Grant Fraud Sign-Off'}
              </button>
            )}

            {canApprove && (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() =>
                  void runTransition('approve', () =>
                    apiClient.approveAction(token, record.approval_id, comment),
                  )
                }
                className="inline-flex items-center gap-1 rounded-lg bg-sage px-3 py-1.5 text-xs font-semibold text-ink-inverse transition hover:bg-sage-hover disabled:opacity-50"
              >
                <Check className="h-3.5 w-3.5" />
                {busyAction === 'approve'
                  ? 'Approving...'
                  : record.approval_stage === 'awaiting_second_approval'
                    ? 'Grant 2nd Approval'
                    : 'Approve'}
              </button>
            )}

            {canExecute && (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() =>
                  void runTransition('execute', () =>
                    apiClient.executeApproval(token, record.approval_id),
                  )
                }
                className="inline-flex items-center gap-1 rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-ink-inverse transition hover:bg-accent-hover disabled:opacity-50"
              >
                <Play className="h-3.5 w-3.5" />
                {busyAction === 'execute' ? 'Executing...' : 'Execute Action'}
              </button>
            )}

            {canVerify && (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() =>
                  void runTransition('verify', () =>
                    apiClient.verifyApproval(token, record.approval_id, comment),
                  )
                }
                className="inline-flex items-center gap-1 rounded-lg bg-teal px-3 py-1.5 text-xs font-semibold text-ink-inverse transition hover:bg-teal-hover disabled:opacity-50"
              >
                <CheckCheck className="h-3.5 w-3.5" />
                {busyAction === 'verify' ? 'Verifying...' : 'Verify Execution'}
              </button>
            )}

            {canReject && (
              <button
                type="button"
                disabled={busyAction !== null || !reasonInput.trim()}
                onClick={() =>
                  void runTransition('reject', () =>
                    apiClient.rejectAction(token, record.approval_id, reasonInput.trim()),
                  )
                }
                className="inline-flex items-center gap-1 rounded-lg border border-clay-border bg-clay-soft px-3 py-1.5 text-xs font-semibold text-clay-text transition hover:bg-surface-hover disabled:opacity-50"
              >
                <Ban className="h-3.5 w-3.5" />
                {busyAction === 'reject' ? 'Rejecting...' : 'Reject'}
              </button>
            )}

            {canReverse && (
              <button
                type="button"
                disabled={busyAction !== null || !reasonInput.trim()}
                onClick={() =>
                  void runTransition('reverse', () =>
                    apiClient.reverseApproval(token, record.approval_id, reasonInput.trim()),
                  )
                }
                className="inline-flex items-center gap-1 rounded-lg border border-ochre-border bg-ochre-soft px-3 py-1.5 text-xs font-semibold text-ochre-text transition hover:bg-surface-hover disabled:opacity-50"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                {busyAction === 'reverse' ? 'Reversing...' : 'Reverse Action'}
              </button>
            )}
          </div>
        </div>
      )}

      {record.status === 'proposed' && isApproverRole && isSelfActor && (
        <p className="mt-2.5 border-t border-border-subtle pt-2 text-[11px] text-ochre-text">
          Dual-control separation: switch to a different entitled demo principal to sign off or approve this step.
        </p>
      )}
    </article>
  )
}
