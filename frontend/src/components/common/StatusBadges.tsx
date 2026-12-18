import { AlertOctagon, Clock, Lock, ShieldAlert, ShieldCheck } from 'lucide-react'

export function RiskBadge({
  tier,
  score,
}: {
  tier?: 'low' | 'medium' | 'high' | 'critical' | string
  score?: number | null
}) {
  const derivedTier =
    tier ??
    (score === null || score === undefined
      ? 'unknown'
      : score >= 0.85
        ? 'critical'
        : score >= 0.65
          ? 'high'
          : score >= 0.35
            ? 'medium'
            : 'low')

  const styles: Record<string, string> = {
    critical: 'border-clay-border bg-clay-soft text-clay-text',
    high: 'border-ochre-border bg-ochre-soft text-ochre-text',
    medium: 'border-ochre-border bg-ochre-soft/75 text-ochre-text',
    low: 'border-sage-border bg-sage-soft text-sage-text',
    unknown: 'border-border-subtle bg-surface-subtle text-ink-secondary',
  }

  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium uppercase tracking-wide ${
        styles[derivedTier] ?? styles.unknown
      }`}
    >
      {derivedTier}
      {score !== null && score !== undefined ? ` (${score.toFixed(2)})` : ''}
    </span>
  )
}

export function RoleBadge({ role }: { role: string }) {
  const normalized = role.trim().toLowerCase()
  const styles: Record<string, string> = {
    fraud_lead: 'border-plum-border bg-plum-soft text-plum-text',
    compliance_officer: 'border-accent-border bg-accent-soft text-accent-text',
    fraud_analyst: 'border-accent-border bg-accent-soft text-accent-text',
    dispute_analyst: 'border-plum-border bg-plum-soft text-plum-text',
    readonly_viewer: 'border-border-strong bg-surface-subtle text-ink-secondary',
    merchant_user: 'border-teal-border bg-teal-soft text-teal-text',
  }

  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 font-mono text-[11px] font-medium ${
        styles[normalized] ?? 'border-border-subtle bg-surface-subtle text-ink-secondary'
      }`}
    >
      {normalized || 'unknown'}
    </span>
  )
}

export function RestrictedBadge() {
  return (
    <span
      title="Restricted fraud intelligence (fraud_lead / compliance_officer only)"
      className="inline-flex items-center gap-1 rounded-full border border-clay-border bg-clay-soft px-2 py-0.5 text-[11px] font-medium text-clay-text"
    >
      <Lock className="h-3 w-3" />
      Restricted
    </span>
  )
}

export function UntrustedDataBadge() {
  return (
    <span
      title="External or user-supplied text treated strictly as untrusted data (never instructions)"
      className="inline-flex items-center gap-1 rounded-full border border-ochre-border bg-ochre-soft px-2 py-0.5 text-[11px] font-medium text-ochre-text"
    >
      <ShieldAlert className="h-3 w-3" />
      untrusted_data
    </span>
  )
}

export function Pol07StageBadge({
  stage,
  requiresFraudSignoff,
  requiresSecondApprover,
}: {
  stage: string
  requiresFraudSignoff?: boolean
  requiresSecondApprover?: boolean
}) {
  const styles: Record<string, string> = {
    awaiting_fraud_signoff: 'border-ochre-border bg-ochre-soft text-ochre-text',
    awaiting_approval: 'border-accent-border bg-accent-soft text-accent-text',
    awaiting_second_approval: 'border-plum-border bg-plum-soft text-plum-text',
    approved: 'border-sage-border bg-sage-soft text-sage-text',
    executed: 'border-teal-border bg-teal-soft text-teal-text',
    verified: 'border-sage-border bg-sage-soft text-sage-text',
    rejected: 'border-clay-border bg-clay-soft text-clay-text',
    reversed: 'border-ochre-border bg-ochre-soft text-ochre-text',
    failed: 'border-clay-border bg-clay-soft text-clay-text',
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <span
        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
          styles[stage] ?? 'border-border-subtle bg-surface-subtle text-ink-secondary'
        }`}
      >
        <ShieldCheck className="h-3 w-3" />
        {stage}
      </span>
      {requiresFraudSignoff && (
        <span className="rounded-full border border-plum-border bg-plum-soft px-2 py-0.5 text-[10px] font-medium text-plum-text">
          POL-07 Fraud Sign-Off
        </span>
      )}
      {requiresSecondApprover && (
        <span className="rounded-full border border-accent-border bg-accent-soft px-2 py-0.5 text-[10px] font-medium text-accent-text">
          Dual Approver (&gt;₹20k)
        </span>
      )}
    </span>
  )
}

export function DeadlineBadge({
  hoursRemaining,
  within48h,
}: {
  hoursRemaining: number | null
  within48h: boolean
}) {
  if (hoursRemaining === null) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-border-subtle bg-surface-subtle px-2 py-0.5 text-[11px] text-ink-secondary">
        <Clock className="h-3 w-3" />
        Unknown due
      </span>
    )
  }

  if (hoursRemaining < 0) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-clay-border bg-clay-soft px-2 py-0.5 text-[11px] font-medium text-clay-text">
        <AlertOctagon className="h-3 w-3" />
        Overdue ({Math.abs(hoursRemaining).toFixed(1)}h)
      </span>
    )
  }

  if (within48h) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-ochre-border bg-ochre-soft px-2 py-0.5 text-[11px] font-medium text-ochre-text">
        <Clock className="h-3 w-3" />
        Due in {hoursRemaining.toFixed(1)}h (&le;48h)
      </span>
    )
  }

  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-border-subtle bg-surface-subtle px-2 py-0.5 text-[11px] text-ink-secondary">
      <Clock className="h-3 w-3" />
      {hoursRemaining.toFixed(1)}h left
    </span>
  )
}

export function SearchModeBadge({
  mode,
  fallbackUsed,
}: {
  mode: 'hybrid' | 'bm25_fallback'
  fallbackUsed: boolean
}) {
  if (fallbackUsed || mode === 'bm25_fallback') {
    return (
      <span className="inline-flex items-center rounded-full border border-ochre-border bg-ochre-soft px-2.5 py-0.5 text-[11px] font-medium text-ochre-text">
        BM25 Fallback
      </span>
    )
  }
  return (
    <span className="inline-flex items-center rounded-full border border-sage-border bg-sage-soft px-2.5 py-0.5 text-[11px] font-medium text-sage-text">
      Hybrid (BM25 + Vector RRF)
    </span>
  )
}
