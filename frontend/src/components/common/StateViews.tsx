import type { ReactNode } from 'react'
import { AlertTriangle, Inbox, Loader2, RefreshCw } from 'lucide-react'

interface LoadingStateProps {
  label?: string
  compact?: boolean
}

export function LoadingState({ label = 'Loading operational data...', compact = false }: LoadingStateProps) {
  return (
    <div
      role="status"
      aria-live="polite"
      className={`flex items-center justify-center gap-2.5 rounded-xl border border-border-subtle bg-surface text-ink-secondary ${
        compact ? 'px-4 py-4 text-xs' : 'px-6 py-12 text-sm'
      }`}
    >
      <Loader2 className="h-4 w-4 animate-spin text-accent" />
      <span>{label}</span>
    </div>
  )
}

interface EmptyStateProps {
  title: string
  description?: string
  action?: ReactNode
  compact?: boolean
}

export function EmptyState({ title, description, action, compact = false }: EmptyStateProps) {
  return (
    <div
      className={`flex flex-col items-center justify-center rounded-xl border border-dashed border-border-strong bg-surface/60 text-center ${
        compact ? 'px-4 py-6' : 'px-6 py-12'
      }`}
    >
      <Inbox className="mb-2 h-6 w-6 text-ink-muted" />
      <p className="text-sm font-medium text-ink">{title}</p>
      {description && <p className="mt-1 max-w-md text-xs text-ink-muted">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

interface ErrorBannerProps {
  title?: string
  message: string
  onRetry?: () => void
  compact?: boolean
}

export function ErrorBanner({
  title = 'Request failed',
  message,
  onRetry,
  compact = false,
}: ErrorBannerProps) {
  return (
    <div
      role="alert"
      className={`flex flex-wrap items-start justify-between gap-3 rounded-xl border border-clay-border bg-clay-soft text-clay-text ${
        compact ? 'px-3.5 py-2.5 text-xs' : 'px-4 py-3.5 text-sm'
      }`}
    >
      <div className="flex items-start gap-2.5">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-clay" />
        <div>
          <p className="font-medium text-clay-text">{title}</p>
          <p className="mt-0.5 text-xs opacity-90">{message}</p>
        </div>
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex items-center gap-1.5 rounded-lg border border-clay-border bg-surface px-2.5 py-1 text-xs font-medium text-clay-text transition hover:bg-surface-hover"
        >
          <RefreshCw className="h-3 w-3" />
          Retry
        </button>
      )}
    </div>
  )
}
