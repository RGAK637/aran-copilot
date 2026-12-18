import { Fragment } from 'react'
import {
  AlertTriangle,
  Ban,
  Bot,
  CheckCircle2,
  FileWarning,
  Link2,
  ShieldAlert,
  User,
} from 'lucide-react'
import type { Citation, CopilotSessionMessage } from '../../types/api'

interface CopilotMessageProps {
  message: CopilotSessionMessage
  accessibleCitationIds: Set<string> | null
  onSelectCitation: (citation: Citation) => void
}

const TOKEN_SPLIT_RE = /(\[[A-Za-z0-9_.:-]+\])/g

function renderVerifiedText(
  text: string,
  citationMap: Map<string, Citation>,
  accessibleCitationIds: Set<string> | null,
  onSelectCitation: (citation: Citation) => void,
) {
  const parts = text.split(TOKEN_SPLIT_RE)
  return parts.map((part, idx) => {
    if (part.startsWith('[') && part.endsWith(']')) {
      const innerId = part.slice(1, -1)
      const citation = citationMap.get(innerId)
      const isAccessible =
        citation !== undefined &&
        (accessibleCitationIds === null || accessibleCitationIds.has(citation.source_id))
      if (citation && isAccessible) {
        return (
          <button
            key={`${innerId}-${idx}`}
            type="button"
            onClick={() => onSelectCitation(citation)}
            title={`Inspect verified ${citation.source_type}: ${citation.title || citation.source_id}`}
            className="mx-0.5 inline-flex items-center gap-0.5 rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 font-mono text-[10px] font-medium text-sky-200 transition hover:bg-sky-500/30"
          >
            <Link2 className="h-2.5 w-2.5" />
            {innerId}
          </button>
        )
      }
    }
    return <Fragment key={idx}>{part}</Fragment>
  })
}

export function CopilotMessage({
  message,
  accessibleCitationIds,
  onSelectCitation,
}: CopilotMessageProps) {
  const isUser = message.role === 'user'
  const citations = message.citations ?? []
  const citationMap = new Map<string, Citation>()
  for (const c of citations) {
    citationMap.set(c.source_id, c)
  }

  if (isUser) {
    return (
      <div className="flex justify-end">
        <div className="max-w-[88%] rounded-xl border border-sky-500/30 bg-sky-500/15 px-3 py-2 text-xs text-slate-100">
          <div className="mb-1 flex items-center gap-1.5 text-[10px] font-medium text-sky-300">
            <User className="h-3 w-3" />
            Analyst
          </div>
          <p className="whitespace-pre-wrap leading-relaxed">{message.content}</p>
        </div>
      </div>
    )
  }

  const verifiedAccessibleCitations = citations.filter(
    (c) => accessibleCitationIds === null || accessibleCitationIds.has(c.source_id),
  )

  return (
    <div className="flex justify-start">
      <div className="w-full space-y-2.5 rounded-xl border border-slate-800 bg-slate-950/80 p-3 text-xs text-slate-200">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-emerald-300">
            <Bot className="h-3.5 w-3.5" />
            AranPay Copilot
          </span>
          {message.agents_executed && message.agents_executed.length > 0 && (
            <div className="flex flex-wrap gap-1">
              {message.agents_executed.map((agent) => (
                <span
                  key={agent}
                  className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[9px] text-slate-300"
                >
                  {agent}
                </span>
              ))}
            </div>
          )}
        </div>

        {/* Status Banners */}
        {message.refused && (
          <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-2.5 py-2 text-[11px] text-rose-200">
            <Ban className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
            <span>Sensitive credential/raw PAN request refused at trust boundary.</span>
          </div>
        )}

        {message.abstained && (
          <div className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-950/30 px-2.5 py-2 text-[11px] text-amber-200">
            <FileWarning className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
            <span>Abstained due to missing verified evidence.</span>
          </div>
        )}

        {message.degraded_mode && (
          <div className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-2 text-[11px] text-amber-200">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
            <span>Degraded deterministic mode active (LLM fallback).</span>
          </div>
        )}

        {message.warnings && message.warnings.length > 0 && (
          <div className="space-y-1 rounded-lg border border-amber-500/30 bg-amber-500/5 px-2.5 py-2 text-[11px] text-amber-200">
            {message.warnings.map((w, idx) => (
              <div key={idx} className="flex items-start gap-1.5">
                <ShieldAlert className="mt-0.5 h-3 w-3 shrink-0" />
                <span>{w}</span>
              </div>
            ))}
          </div>
        )}

        {/* Main Answer with verified citation links */}
        <div className="whitespace-pre-wrap leading-relaxed text-slate-100">
          {renderVerifiedText(
            message.content,
            citationMap,
            accessibleCitationIds,
            onSelectCitation,
          )}
        </div>

        {/* Missing Evidence */}
        {message.missing_evidence && message.missing_evidence.length > 0 && (
          <div className="rounded-lg border border-amber-500/30 bg-slate-900 p-2 text-[11px]">
            <div className="font-semibold text-amber-300">Missing Evidence</div>
            <ul className="mt-1 list-disc space-y-0.5 pl-4 text-slate-300">
              {message.missing_evidence.map((m, idx) => (
                <li key={idx}>{m}</li>
              ))}
            </ul>
          </div>
        )}

        {/* Specialist Cards */}
        {message.fraud_assessment && (
          <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5 text-[11px]">
            <div className="flex items-center justify-between font-semibold text-sky-300">
              <span>Fraud Triage</span>
              <span className="font-mono text-[10px] uppercase">
                {message.fraud_assessment.assessment}
                {message.fraud_assessment.authoritative_confirmed ? ' (confirmed)' : ''}
              </span>
            </div>
            {message.fraud_assessment.summary && (
              <p className="mt-1 text-slate-300">{message.fraud_assessment.summary}</p>
            )}
          </div>
        )}

        {message.ring_findings && (
          <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5 text-[11px]">
            <div className="flex items-center justify-between font-semibold text-violet-300">
              <span>Ring Investigation</span>
              <span className="font-mono text-[10px]">
                {message.ring_findings.ring_detected
                  ? message.ring_findings.ring_id || 'Ring detected'
                  : 'No ring'}
              </span>
            </div>
            {message.ring_findings.summary && (
              <p className="mt-1 text-slate-300">{message.ring_findings.summary}</p>
            )}
          </div>
        )}

        {message.dispute_sync_event && message.dispute_sync_event.triggered && (
          <div className="rounded-lg border border-violet-500/40 bg-violet-950/30 p-2.5 text-[11px] text-violet-100">
            <div className="font-semibold text-violet-200">
              Fraud-to-Dispute Sync Triggered
            </div>
            <p className="mt-0.5 text-violet-100/90">{message.dispute_sync_event.detail}</p>
            {message.dispute_sync_event.pol07_fraud_signoff_required && (
              <span className="mt-1 inline-block rounded bg-violet-500/20 px-1.5 py-0.5 font-mono text-[10px]">
                POL-07 Fraud Lead Sign-Off Required
              </span>
            )}
          </div>
        )}

        {message.dispute_findings && (
          <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5 text-[11px]">
            <div className="flex items-center justify-between font-semibold text-rose-300">
              <span>Dispute &amp; POL-07 Readiness</span>
              <span className="font-mono text-[10px]">
                {message.dispute_findings.pol07_ready ? 'POL-07 Ready' : 'Gated / Incomplete'}
              </span>
            </div>
            {message.dispute_findings.summary && (
              <p className="mt-1 text-slate-300">{message.dispute_findings.summary}</p>
            )}
          </div>
        )}

        {message.merchant_risk_findings && (
          <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5 text-[11px]">
            <div className="flex items-center justify-between font-semibold text-emerald-300">
              <span>Merchant Risk ({message.merchant_risk_findings.merchant_id})</span>
              <span className="font-mono text-[10px]">
                {message.merchant_risk_findings.diagnosis}
              </span>
            </div>
            {message.merchant_risk_findings.summary && (
              <p className="mt-1 text-slate-300">{message.merchant_risk_findings.summary}</p>
            )}
          </div>
        )}

        {message.proposed_actions && message.proposed_actions.length > 0 && (
          <div className="space-y-1 rounded-lg border border-emerald-500/30 bg-emerald-950/20 p-2.5 text-[11px]">
            <div className="inline-flex items-center gap-1 font-semibold text-emerald-300">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Approval-Gated Proposals Created ({message.proposed_actions.length})
            </div>
            {message.proposed_actions.map((act) => (
              <div
                key={act.approval_id}
                className="flex flex-wrap items-center justify-between gap-1 rounded border border-slate-800 bg-slate-950/60 px-2 py-1 font-mono text-[10px]"
              >
                <span className="text-slate-100">
                  {act.action_type} &rarr; {act.target}
                </span>
                <span className="text-amber-300">{act.approval_stage}</span>
              </div>
            ))}
          </div>
        )}

        {/* Verified Citations Footer */}
        {verifiedAccessibleCitations.length > 0 && (
          <div className="border-t border-slate-800 pt-2">
            <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
              Verified Citations ({verifiedAccessibleCitations.length})
            </div>
            <div className="flex flex-wrap gap-1.5">
              {verifiedAccessibleCitations.map((c) => (
                <button
                  key={`${c.source_type}-${c.source_id}`}
                  type="button"
                  onClick={() => onSelectCitation(c)}
                  className="inline-flex items-center gap-1 rounded-md border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 font-mono text-[10px] text-sky-200 transition hover:bg-sky-500/20"
                >
                  <Link2 className="h-2.5 w-2.5" />
                  {c.source_id}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
