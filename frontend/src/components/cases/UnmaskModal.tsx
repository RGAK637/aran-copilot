import { useEffect, useState } from 'react'
import { Eye, EyeOff, Lock, ShieldAlert, X } from 'lucide-react'
import { ApiError, apiClient } from '../../api/client'
import type { UnmaskTokenResponse } from '../../types/api'

interface UnmaskModalProps {
  isOpen: boolean
  tokenValue: string
  tokenLabel: string
  authToken: string | null
  principalId: string | null
  caseId: string
  disputeId?: string
  onClose: () => void
}

const AUTO_CLEAR_SECONDS = 15

export function UnmaskModal({
  isOpen,
  tokenValue,
  tokenLabel,
  authToken,
  principalId,
  caseId,
  disputeId = '',
  onClose,
}: UnmaskModalProps) {
  const [reason, setReason] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<UnmaskTokenResponse | null>(null)
  const [secondsLeft, setSecondsLeft] = useState<number>(0)

  // Clear all unmasked state immediately on close or principal/case/token change
  useEffect(() => {
    setReason('')
    setError(null)
    setResult(null)
    setSecondsLeft(0)
    setSubmitting(false)
  }, [isOpen, tokenValue, principalId, caseId])

  useEffect(() => {
    if (!result) return
    setSecondsLeft(AUTO_CLEAR_SECONDS)
    const interval = window.setInterval(() => {
      setSecondsLeft((prev) => {
        if (prev <= 1) {
          window.clearInterval(interval)
          setResult(null)
          return 0
        }
        return prev - 1
      })
    }, 1000)

    return () => {
      window.clearInterval(interval)
    }
  }, [result])

  if (!isOpen) return null

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    const cleanedReason = reason.trim()
    if (!cleanedReason || !authToken) {
      setError('A non-empty audit reason is required to unmask a vault token.')
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      const res = await apiClient.unmaskToken(authToken, {
        token: tokenValue,
        reason: cleanedReason,
        case_id: caseId,
        dispute_id: disputeId,
      })
      setResult(res)
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `${err.detail} (HTTP ${err.status})`
          : err instanceof Error
            ? err.message
            : 'Unable to unmask token',
      )
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="unmask-modal-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-4 backdrop-blur-[2px]"
    >
      <div className="w-full max-w-md rounded-xl border border-border-strong bg-surface shadow-xl">
        <div className="flex items-center justify-between border-b border-border-subtle px-4 py-3">
          <div className="flex items-center gap-2">
            <Lock className="h-4 w-4 text-ochre" />
            <h3 id="unmask-modal-title" className="text-sm font-semibold text-ink">
              Audited TokenVault Unmask
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close unmask modal"
            className="rounded-lg p-1 text-ink-muted hover:bg-surface-subtle hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 p-4">
          <div className="rounded-lg border border-ochre-border bg-ochre-soft p-3 text-xs text-ochre-text">
            <div className="flex items-start gap-2">
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-ochre" />
              <p>
                Every unmask request is permanently recorded in the append-only audit log
                (actor, role, token, case, and justification). Cleared values auto-hide after{' '}
                {AUTO_CLEAR_SECONDS}s and clear immediately on close.
              </p>
            </div>
          </div>

          <div className="rounded-lg border border-border-subtle bg-surface-subtle/60 p-3 text-xs">
            <div className="text-ink-muted">{tokenLabel}</div>
            <div className="mt-1 font-mono text-accent-text">{tokenValue}</div>
            <div className="mt-1 text-[11px] text-ink-muted">
              Case: <span className="font-mono text-ink-secondary">{caseId || '—'}</span>
              {disputeId ? (
                <>
                  {' '}
                  &bull; Dispute: <span className="font-mono text-ink-secondary">{disputeId}</span>
                </>
              ) : null}
            </div>
          </div>

          {result ? (
            <div className="space-y-3 rounded-lg border border-sage-border bg-sage-soft p-3.5">
              <div className="flex items-center justify-between text-xs">
                <span className="inline-flex items-center gap-1.5 font-medium text-sage-text">
                  <Eye className="h-3.5 w-3.5" />
                  Clear Value (Auto-clears in {secondsLeft}s)
                </span>
                <button
                  type="button"
                  onClick={() => setResult(null)}
                  className="inline-flex items-center gap-1 rounded-md border border-border-strong bg-surface px-2 py-0.5 text-[11px] text-ink-secondary hover:bg-surface-hover"
                >
                  <EyeOff className="h-3 w-3" />
                  Hide Now
                </button>
              </div>
              <div className="break-all rounded-md border border-sage-border bg-surface px-3 py-2 font-mono text-sm font-semibold text-ink">
                {result.clear_value}
              </div>
              <div className="text-[11px] text-ink-muted">
                Audit Event ID:{' '}
                <span className="font-mono text-ink-secondary">{result.audit_event_id}</span>
              </div>
            </div>
          ) : (
            <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3">
              <div>
                <label
                  htmlFor="unmask-reason-input"
                  className="block text-xs font-medium text-ink"
                >
                  Justification / Audit Reason <span className="text-clay">*</span>
                </label>
                <textarea
                  id="unmask-reason-input"
                  rows={2}
                  required
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="e.g., Verify cardholder/entity ownership for POL-07 escalation"
                  className="mt-1.5 w-full rounded-lg border border-border-strong bg-canvas px-3 py-2 text-xs text-ink placeholder:text-ink-muted focus:border-accent focus:outline-none"
                />
              </div>

              {error && (
                <p role="alert" className="rounded-lg border border-clay-border bg-clay-soft px-3 py-2 text-xs text-clay-text">
                  {error}
                </p>
              )}

              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-lg border border-border-strong bg-surface-subtle px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submitting || !reason.trim()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-ochre px-3 py-1.5 text-xs font-semibold text-ink-inverse transition hover:bg-ochre-hover disabled:opacity-50"
                >
                  <Eye className="h-3.5 w-3.5" />
                  {submitting ? 'Unmasking...' : 'Reveal Clear Value'}
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  )
}
