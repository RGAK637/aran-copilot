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
    <article className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-sm font-semibold text-sky-300">
              {record.action_type}
            </span>
            <span className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-200">
              target: {record.target || record.dispute_id || record.case_id}
            </span>
            <span className="font-mono font-semibold text-slate-100">
              {record.currency} {Number(record.amount_inr).toLocaleString('en-IN')}
            </span>
          </div>
          <div className="mt-1 font-mono text-[10px] text-slate-400">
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

      <div className="mt-3 grid grid-cols-1 gap-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3 sm:grid-cols-3">
        <div>
          <div className="text-[10px] uppercase tracking-wider text-slate-400">Reason</div>
          <p className="mt-0.5 text-slate-200">{record.reason || '—'}</p>
        </div>
        <div>
          <div className="text-[10px] uppercase tracking-wider text-slate-400">
            Expected Impact
          </div>
          <p className="mt-0.5 text-slate-300">{record.expected_impact || '—'}</p>
        </div>
        <div>
          <div className="text-[10px] uppercase tracking-wider text-slate-400">
            Rollback Plan
          </div>
          <p className="mt-0.5 text-slate-300">{record.rollback_plan || '—'}</p>
        </div>
      </div>

      {/* Audit Trail */}
      <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-400">
        <span>
          Proposed: <span className="font-mono text-slate-200">{record.requested_by}</span> (
          {record.requested_role})
        </span>
        {record.fraud_signoff_by && (
          <span>
            Fraud Sign-Off:{' '}
            <span className="font-mono text-violet-200">{record.fraud_signoff_by}</span>
          </span>
        )}
        {record.approved_by && (
          <span>
            Approved: <span className="font-mono text-emerald-200">{record.approved_by}</span>
          </span>
        )}
        {record.second_approver_by && (
          <span>
            2nd Approver:{' '}
            <span className="font-mono text-cyan-200">{record.second_approver_by}</span>
          </span>
        )}
        {record.executed_at && (
          <span>
            Executed: <span className="font-mono text-teal-200">{record.executed_at}</span>
          </span>
        )}
        {record.verified_by && (
          <span>
            Verified: <span className="font-mono text-emerald-200">{record.verified_by}</span>
          </span>
        )}
        {record.rejected_by && (
          <span className="text-rose-300">
            Rejected by {record.rejected_by}: {record.rejection_reason}
          </span>
        )}
        {record.reversed_by && (
          <span className="text-amber-300">
            Reversed by {record.reversed_by}: {record.reversal_reason}
          </span>
        )}
      </div>

      {record.evidence && (
        <div className="mt-2 text-[11px] text-slate-400">
          Evidence: <span className="font-mono text-sky-300">{record.evidence}</span>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="mt-3 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200"
        >
          {error}
        </div>
      )}

      {/* Lifecycle Controls */}
      {(canFraudSignoff || canApprove || canReject || canExecute || canVerify || canReverse) && (
        <div className="mt-3 space-y-2.5 border-t border-slate-800 pt-3">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {(canFraudSignoff || canApprove || canVerify) && (
              <input
                type="text"
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                placeholder="Optional sign-off / approval / verification notes..."
                aria-label="Approval comment or verification notes"
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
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
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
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
                className="inline-flex items-center gap-1 rounded-lg bg-violet-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-violet-500 disabled:opacity-50"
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
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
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
                className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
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
                className="inline-flex items-center gap-1 rounded-lg bg-teal-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-500 disabled:opacity-50"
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
                className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-900/40 px-3 py-1.5 text-xs font-semibold text-rose-100 hover:bg-rose-800/60 disabled:opacity-50"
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
                className="inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-amber-900/40 px-3 py-1.5 text-xs font-semibold text-amber-100 hover:bg-amber-800/60 disabled:opacity-50"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                {busyAction === 'reverse' ? 'Reversing...' : 'Reverse Action'}
              </button>
            )}
          </div>
        </div>
      )}

      {record.status === 'proposed' && isApproverRole && isSelfActor && (
        <p className="mt-2.5 border-t border-slate-800 pt-2 text-[11px] text-amber-300">
          Dual-control separation: switch to a different entitled demo principal to sign off or approve this step.
        </p>
      )}
    </article>
  )
}
