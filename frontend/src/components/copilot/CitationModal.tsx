import { BookOpen, X } from 'lucide-react'
import type { CaseDetail, Citation, DisputeQueueItem, HybridSearchHit } from '../../types/api'

interface CitationModalProps {
  citation: Citation | null
  caseDetail: CaseDetail | null
  disputes: DisputeQueueItem[]
  searchHits: HybridSearchHit[]
  onClose: () => void
}

export function CitationModal({
  citation,
  caseDetail,
  disputes,
  searchHits,
  onClose,
}: CitationModalProps) {
  if (!citation) return null

  const matchedDoc =
    caseDetail?.documents.find((d) => d.doc_id === citation.source_id) ??
    searchHits.find((h) => h.doc_id === citation.source_id)
  const matchedTxn = caseDetail?.transactions.find((t) => t.txn_id === citation.source_id)
  const matchedCb =
    caseDetail?.chargebacks.find((c) => c.dispute_id === citation.source_id) ??
    disputes.find((d) => d.dispute_id === citation.source_id)

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="citation-modal-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
    >
      <div className="w-full max-w-lg rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
          <div className="flex items-center gap-2">
            <BookOpen className="h-4 w-4 text-sky-400" />
            <h3 id="citation-modal-title" className="text-sm font-semibold text-slate-100">
              Verified Source Citation
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close citation detail"
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="max-h-[70vh] space-y-3 overflow-y-auto p-4 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded bg-sky-500/15 px-2 py-0.5 font-mono font-semibold text-sky-200">
              {citation.source_id}
            </span>
            <span className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 font-mono text-[11px] uppercase text-slate-300">
              {citation.source_type}
            </span>
          </div>

          {citation.title && (
            <p className="text-sm font-medium text-slate-100">{citation.title}</p>
          )}

          {citation.detail && (
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 text-slate-300">
              {citation.detail}
            </div>
          )}

          {matchedDoc && (
            <div className="space-y-1.5 rounded-lg border border-slate-800 bg-slate-950/80 p-3">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Loaded Document Content ({matchedDoc.doc_type})
              </div>
              <p className="whitespace-pre-wrap leading-relaxed text-slate-200">
                {matchedDoc.text}
              </p>
            </div>
          )}

          {matchedTxn && (
            <div className="space-y-1 rounded-lg border border-slate-800 bg-slate-950/80 p-3 font-mono text-[11px] text-slate-200">
              <div>
                Amount: {matchedTxn.currency} {matchedTxn.amount_inr.toLocaleString('en-IN')} | Method:{' '}
                {matchedTxn.payment_method}
              </div>
              <div>
                Merchant: {matchedTxn.merchant_id} | Fraud Score:{' '}
                {matchedTxn.fraud_score ?? 'unscored'}
              </div>
              <div>Reasons: {matchedTxn.reason_codes.join(', ') || 'none'}</div>
            </div>
          )}

          {matchedCb && (
            <div className="space-y-1 rounded-lg border border-slate-800 bg-slate-950/80 p-3 text-[11px] text-slate-200">
              <div>
                {matchedCb.network} &bull; {matchedCb.reason_code}: {matchedCb.reason_desc}
              </div>
              <div className="font-mono">
                Amount: {matchedCb.currency} {matchedCb.amount_inr.toLocaleString('en-IN')} | Status:{' '}
                {matchedCb.status} | Due: {matchedCb.due_at}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
