import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, apiClient } from '../api/client'
import type {
  CopilotResponse,
  CopilotSessionMessage,
} from '../types/api'

const SESSION_MAP_KEY = 'aranpay.copilot.sessions.v1'

function makeSessionId(caseId: string): string {
  const rand = Math.random().toString(36).slice(2, 8).toUpperCase()
  const safeCase = caseId.replace(/[^A-Za-z0-9_-]/g, '') || 'GLOBAL'
  return `UI-${safeCase}-${rand}`
}

function readSessionMap(): Record<string, string> {
  try {
    const raw = window.sessionStorage.getItem(SESSION_MAP_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as unknown
    if (typeof parsed === 'object' && parsed !== null) {
      return parsed as Record<string, string>
    }
  } catch {
    // Ignore storage errors
  }
  return {}
}

function writeSessionMap(map: Record<string, string>): void {
  try {
    window.sessionStorage.setItem(SESSION_MAP_KEY, JSON.stringify(map))
  } catch {
    // Ignore storage errors
  }
}

function mapKey(principalId: string, caseId: string): string {
  return `${principalId}::${caseId}`
}

function responseToMessage(resp: CopilotResponse): CopilotSessionMessage {
  return {
    role: 'assistant',
    content: resp.answer,
    run_id: resp.run_id,
    ts_utc: new Date().toISOString(),
    abstained: resp.abstained,
    refused: resp.refused,
    degraded_mode: resp.degraded_mode,
    citations: resp.citations,
    missing_evidence: resp.missing_evidence,
    proposed_actions: resp.proposed_actions,
    fraud_assessment: resp.fraud_assessment,
    ring_findings: resp.ring_findings,
    dispute_sync_event: resp.dispute_sync_event,
    dispute_findings: resp.dispute_findings,
    merchant_risk_findings: resp.merchant_risk_findings,
    agents_executed: resp.agents_executed,
    warnings: resp.warnings,
  }
}

export interface CopilotSessionState {
  sessionId: string
  messages: CopilotSessionMessage[]
  loadingHistory: boolean
  sending: boolean
  error: string | null
  lastFailedQuery: string | null
  sendMessage: (
    userQuery: string,
    context?: { disputeId?: string; merchantId?: string },
  ) => Promise<CopilotResponse | null>
  retryLast: (context?: { disputeId?: string; merchantId?: string }) => Promise<CopilotResponse | null>
  resetSession: () => void
  reloadHistory: () => void
}

export function useCopilotSession({
  token,
  principalId,
  activeCaseId,
  enabled,
}: {
  token: string | null
  principalId: string | null
  activeCaseId: string | null
  enabled: boolean
}): CopilotSessionState {
  const [sessionId, setSessionId] = useState<string>('')
  const [messages, setMessages] = useState<CopilotSessionMessage[]>([])
  const [loadingHistory, setLoadingHistory] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [lastFailedQuery, setLastFailedQuery] = useState<string | null>(null)
  const [reloadNonce, setReloadNonce] = useState(0)

  const activeScopeRef = useRef({ token, principalId, activeCaseId })
  activeScopeRef.current = { token, principalId, activeCaseId }

  useEffect(() => {
    setMessages([])
    setError(null)
    setLastFailedQuery(null)

    if (!enabled || !token || !principalId || !activeCaseId) {
      setSessionId('')
      setLoadingHistory(false)
      return
    }

    const map = readSessionMap()
    const key = mapKey(principalId, activeCaseId)
    const existingSessionId = map[key]
    if (!existingSessionId) {
      const freshId = makeSessionId(activeCaseId)
      map[key] = freshId
      writeSessionMap(map)
      setSessionId(freshId)
      setLoadingHistory(false)
      return
    }

    setSessionId(existingSessionId)
    const controller = new AbortController()
    setLoadingHistory(true)

    apiClient
      .getCopilotSession(token, existingSessionId, activeCaseId, controller.signal)
      .then((session) => {
        if (controller.signal.aborted) return
        // Client-side case-scope assertion in addition to ?case_id= server guard
        if (session.case_id !== activeCaseId) {
          const freshId = makeSessionId(activeCaseId)
          const nextMap = readSessionMap()
          nextMap[key] = freshId
          writeSessionMap(nextMap)
          setSessionId(freshId)
          setMessages([])
          setError(
            `Session ${existingSessionId} belonged to case ${session.case_id}; started fresh session for ${activeCaseId}.`,
          )
        } else {
          setMessages(session.messages ?? [])
        }
        setLoadingHistory(false)
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        if (err instanceof DOMException && err.name === 'AbortError') return
        if (err instanceof ApiError && err.status === 404) {
          // Session ID not yet persisted on server (no turns sent yet)
          setMessages([])
          setLoadingHistory(false)
          return
        }
        if (err instanceof ApiError && err.status === 409) {
          const freshId = makeSessionId(activeCaseId)
          const nextMap = readSessionMap()
          nextMap[key] = freshId
          writeSessionMap(nextMap)
          setSessionId(freshId)
          setMessages([])
          setLoadingHistory(false)
          return
        }
        setError(
          err instanceof ApiError
            ? `${err.detail} (HTTP ${err.status})`
            : err instanceof Error
              ? err.message
              : 'Failed to load copilot session history',
        )
        setLoadingHistory(false)
      })

    return () => {
      controller.abort()
    }
  }, [enabled, token, principalId, activeCaseId, reloadNonce])

  const sendMessage = useCallback(
    async (
      userQuery: string,
      context: { disputeId?: string; merchantId?: string } = {},
    ): Promise<CopilotResponse | null> => {
      const trimmed = userQuery.trim()
      if (!trimmed || !token || !principalId || !activeCaseId || !sessionId) {
        return null
      }

      const targetScope = { token, principalId, activeCaseId, sessionId }
      setError(null)
      setLastFailedQuery(null)
      setSending(true)

      const optimisticUserMsg: CopilotSessionMessage = {
        role: 'user',
        content: trimmed,
        ts_utc: new Date().toISOString(),
      }
      setMessages((prev) => [...prev, optimisticUserMsg])

      try {
        const resp = await apiClient.copilotChat(token, {
          user_query: trimmed,
          case_id: activeCaseId,
          dispute_id: context.disputeId ?? '',
          merchant_id: context.merchantId ?? '',
          session_id: sessionId,
        })

        // Ignore response if user switched case/principal mid-flight
        const current = activeScopeRef.current
        if (
          current.token !== targetScope.token ||
          current.principalId !== targetScope.principalId ||
          current.activeCaseId !== targetScope.activeCaseId
        ) {
          return null
        }

        if (resp.case_id && resp.case_id !== activeCaseId) {
          setError(
            `Copilot response case mismatch (expected ${activeCaseId}, received ${resp.case_id}).`,
          )
          return null
        }

        const assistantMsg = responseToMessage(resp)
        setMessages((prev) => [...prev, assistantMsg])
        return resp
      } catch (err) {
        const current = activeScopeRef.current
        if (
          current.token !== targetScope.token ||
          current.principalId !== targetScope.principalId ||
          current.activeCaseId !== targetScope.activeCaseId
        ) {
          return null
        }
        // Remove optimistic user message so retry doesn't duplicate
        setMessages((prev) => prev.slice(0, -1))
        setLastFailedQuery(trimmed)
        setError(
          err instanceof ApiError
            ? `${err.detail} (HTTP ${err.status})`
            : err instanceof Error
              ? err.message
              : 'Copilot request failed',
        )
        return null
      } finally {
        setSending(false)
      }
    },
    [token, principalId, activeCaseId, sessionId],
  )

  const retryLast = useCallback(
    async (context: { disputeId?: string; merchantId?: string } = {}) => {
      if (!lastFailedQuery) return null
      return sendMessage(lastFailedQuery, context)
    },
    [lastFailedQuery, sendMessage],
  )

  const resetSession = useCallback(() => {
    if (!principalId || !activeCaseId) return
    const freshId = makeSessionId(activeCaseId)
    const map = readSessionMap()
    map[mapKey(principalId, activeCaseId)] = freshId
    writeSessionMap(map)
    setSessionId(freshId)
    setMessages([])
    setError(null)
    setLastFailedQuery(null)
  }, [principalId, activeCaseId])

  const reloadHistory = useCallback(() => {
    setReloadNonce((n) => n + 1)
  }, [])

  return {
    sessionId,
    messages,
    loadingHistory,
    sending,
    error,
    lastFailedQuery,
    sendMessage,
    retryLast,
    resetSession,
    reloadHistory,
  }
}
