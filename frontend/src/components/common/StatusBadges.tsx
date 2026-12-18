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
    critical: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
    high: 'border-amber-500/40 bg-amber-500/15 text-amber-300',
    medium: 'border-yellow-500/40 bg-yellow-500/15 text-yellow-200',
    low: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
    unknown: 'border-slate-700 bg-slate-800 text-slate-300',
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
    fraud_lead: 'border-violet-500/40 bg-violet-500/15 text-violet-200',
    compliance_officer: 'border-cyan-500/40 bg-cyan-500/15 text-cyan-200',
    fraud_analyst: 'border-sky-500/40 bg-sky-500/15 text-sky-200',
    dispute_analyst: 'border-indigo-500/40 bg-indigo-500/15 text-indigo-200',
    readonly_viewer: 'border-slate-600 bg-slate-800 text-slate-300',
    merchant_user: 'border-teal-500/40 bg-teal-500/15 text-teal-200',
  }

  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 font-mono text-[11px] font-medium ${
        styles[normalized] ?? 'border-slate-700 bg-slate-800 text-slate-300'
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
      className="inline-flex items-center gap-1 rounded-full border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[11px] font-medium text-rose-200"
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
      className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[11px] font-medium text-amber-200"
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
    awaiting_fraud_signoff: 'border-amber-500/40 bg-amber-500/15 text-amber-200',
    awaiting_approval: 'border-sky-500/40 bg-sky-500/15 text-sky-200',
    awaiting_second_approval: 'border-indigo-500/40 bg-indigo-500/15 text-indigo-200',
    approved: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-200',
    executed: 'border-teal-500/40 bg-teal-500/15 text-teal-200',
    verified: 'border-emerald-400/50 bg-emerald-500/20 text-emerald-100',
    rejected: 'border-rose-500/40 bg-rose-500/15 text-rose-200',
    reversed: 'border-orange-500/40 bg-orange-500/15 text-orange-200',
    failed: 'border-rose-600/50 bg-rose-900/40 text-rose-200',
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <span
        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
          styles[stage] ?? 'border-slate-700 bg-slate-800 text-slate-300'
        }`}
      >
        <ShieldCheck className="h-3 w-3" />
        {stage}
      </span>
      {requiresFraudSignoff && (
        <span className="rounded-full border border-violet-500/40 bg-violet-500/15 px-2 py-0.5 text-[10px] font-medium text-violet-200">
          POL-07 Fraud Sign-Off
        </span>
      )}
      {requiresSecondApprover && (
        <span className="rounded-full border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 text-[10px] font-medium text-cyan-200">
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
      <span className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
        <Clock className="h-3 w-3" />
        Unknown due
      </span>
    )
  }

  if (hoursRemaining < 0) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-rose-500/50 bg-rose-500/20 px-2 py-0.5 text-[11px] font-medium text-rose-200">
        <AlertOctagon className="h-3 w-3" />
        Overdue ({Math.abs(hoursRemaining).toFixed(1)}h)
      </span>
    )
  }

  if (within48h) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-200">
        <Clock className="h-3 w-3" />
        Due in {hoursRemaining.toFixed(1)}h (&le;48h)
      </span>
    )
  }

  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-[11px] text-slate-300">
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
      <span className="inline-flex items-center rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-200">
        BM25 Fallback
      </span>
    )
  }
  return (
    <span className="inline-flex items-center rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-200">
      Hybrid (BM25 + Vector RRF)
    </span>
  )
}
