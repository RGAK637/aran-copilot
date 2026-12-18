import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError, apiClient } from '../api/client'
import type { PrincipalView } from '../types/api'

const STORAGE_KEY = 'aranpay.dev.session.v1'

interface StoredSession {
  accessToken: string
  principalId: string
}

function readStoredSession(): StoredSession | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<StoredSession>
    if (typeof parsed.accessToken === 'string' && parsed.accessToken.trim()) {
      return {
        accessToken: parsed.accessToken,
        principalId: typeof parsed.principalId === 'string' ? parsed.principalId : '',
      }
    }
  } catch {
    // Ignore storage errors
  }
  return null
}

function writeStoredSession(session: StoredSession | null): void {
  try {
    if (!session) {
      window.sessionStorage.removeItem(STORAGE_KEY)
    } else {
      window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(session))
    }
  } catch {
    // Ignore storage errors
  }
}

export interface RoleCapabilities {
  isInternalOps: boolean
  isMerchantUser: boolean
  canAccessRestricted: boolean
  canViewSecurityUsage: boolean
  canUnmask: boolean
  canProposeActions: boolean
  canFraudSignoff: boolean
  canVerifyEvidence: boolean
}

export interface AuthSessionState {
  principals: PrincipalView[]
  principal: PrincipalView | null
  token: string | null
  loading: boolean
  switching: boolean
  error: string | null
  capabilities: RoleCapabilities
  switchPrincipal: (principalId: string) => Promise<void>
  refreshMe: () => Promise<void>
  retryBootstrap: () => void
}

const INTERNAL_OPS_ROLES = new Set([
  'fraud_analyst',
  'fraud_lead',
  'dispute_analyst',
  'compliance_officer',
  'readonly_viewer',
])

const PRIVILEGED_ROLES = new Set(['fraud_lead', 'compliance_officer'])
const PROPOSE_ROLES = new Set([
  'fraud_analyst',
  'fraud_lead',
  'dispute_analyst',
  'compliance_officer',
])

export function deriveCapabilities(role: string | undefined): RoleCapabilities {
  const normalized = (role ?? '').trim().toLowerCase()
  const isInternalOps = INTERNAL_OPS_ROLES.has(normalized)
  const isPrivileged = PRIVILEGED_ROLES.has(normalized)
  return {
    isInternalOps,
    isMerchantUser: normalized === 'merchant_user',
    canAccessRestricted: isPrivileged,
    canViewSecurityUsage: isPrivileged,
    canUnmask: isPrivileged,
    canProposeActions: PROPOSE_ROLES.has(normalized),
    canFraudSignoff: normalized === 'fraud_lead',
    canVerifyEvidence: PROPOSE_ROLES.has(normalized),
  }
}

export function useAuthSession(): AuthSessionState {
  const [principals, setPrincipals] = useState<PrincipalView[]>([])
  const [principal, setPrincipal] = useState<PrincipalView | null>(null)
  const [token, setToken] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [switching, setSwitching] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [bootstrapNonce, setBootstrapNonce] = useState(0)

  const loginAndSync = useCallback(async (principalId: string, signal?: AbortSignal) => {
    const loginRes = await apiClient.login(principalId, signal)
    const me = await apiClient.getMe(loginRes.access_token, signal)
    writeStoredSession({
      accessToken: loginRes.access_token,
      principalId: me.principal_id,
    })
    setToken(loginRes.access_token)
    setPrincipal(me)
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError(null)

    const bootstrap = async () => {
      try {
        const available = await apiClient.listPrincipals(controller.signal)
        if (controller.signal.aborted) return
        setPrincipals(available)

        const stored = readStoredSession()
        if (stored?.accessToken) {
          try {
            const me = await apiClient.getMe(stored.accessToken, controller.signal)
            if (controller.signal.aborted) return
            setToken(stored.accessToken)
            setPrincipal(me)
            setLoading(false)
            return
          } catch (err) {
            if (controller.signal.aborted) return
            // Stale/revoked token -> clear and fall back to default demo principal login
            if (!(err instanceof ApiError && err.status === 401)) {
              throw err
            }
            writeStoredSession(null)
          }
        }

        const defaultPrincipal =
          available.find((p) => p.principal_id === 'analyst-fraud-1') ?? available[0]
        if (defaultPrincipal) {
          await loginAndSync(defaultPrincipal.principal_id, controller.signal)
        }
        if (!controller.signal.aborted) {
          setLoading(false)
        }
      } catch (err) {
        if (controller.signal.aborted) return
        if (err instanceof DOMException && err.name === 'AbortError') return
        setError(
          err instanceof ApiError
            ? `${err.detail} (HTTP ${err.status})`
            : err instanceof Error
              ? err.message
              : 'Failed to initialize demo auth session',
        )
        setLoading(false)
      }
    }

    void bootstrap()
    return () => {
      controller.abort()
    }
  }, [bootstrapNonce, loginAndSync])

  const switchPrincipal = useCallback(
    async (principalId: string) => {
      setSwitching(true)
      setError(null)
      try {
        await loginAndSync(principalId)
      } catch (err) {
        setError(
          err instanceof ApiError
            ? `${err.detail} (HTTP ${err.status})`
            : err instanceof Error
              ? err.message
              : 'Unable to switch demo identity',
        )
      } finally {
        setSwitching(false)
      }
    },
    [loginAndSync],
  )

  const refreshMe = useCallback(async () => {
    if (!token) return
    setError(null)
    try {
      const me = await apiClient.getMe(token)
      setPrincipal(me)
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        writeStoredSession(null)
        setToken(null)
        setPrincipal(null)
      }
      setError(
        err instanceof ApiError
          ? `${err.detail} (HTTP ${err.status})`
          : err instanceof Error
            ? err.message
            : 'Unable to refresh caller identity',
      )
    }
  }, [token])

  const retryBootstrap = useCallback(() => {
    setBootstrapNonce((n) => n + 1)
  }, [])

  const capabilities = useMemo(
    () => deriveCapabilities(principal?.role),
    [principal?.role],
  )

  return {
    principals,
    principal,
    token,
    loading,
    switching,
    error,
    capabilities,
    switchPrincipal,
    refreshMe,
    retryBootstrap,
  }
}
