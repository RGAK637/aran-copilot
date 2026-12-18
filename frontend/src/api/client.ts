import type {
  AiUsageRecord,
  AiUsageSummary,
  ApiProposeApprovalRequest,
  ApiUnmaskRequest,
  ApprovalRecord,
  AuditLogRecord,
  CaseDetail,
  CaseRecord,
  CopilotRequest,
  CopilotResponse,
  CopilotSessionRecord,
  DisputeQueueItem,
  HealthResponse,
  HybridSearchResponse,
  LoginResponse,
  MerchantProfile,
  PrincipalView,
  RingGraphExport,
  SearchRequestBody,
  StoredTransaction,
  UnmaskTokenResponse,
} from '../types/api'

export class ApiError extends Error {
  readonly status: number
  readonly detail: string

  constructor(status: number, detail: string) {
    super(detail || `HTTP ${status}`)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail || `HTTP ${status}`
  }
}

export interface RequestOptions {
  method?: 'GET' | 'POST'
  token?: string | null
  body?: unknown
  idempotencyKey?: string
  signal?: AbortSignal
}

async function parseErrorDetail(res: Response): Promise<string> {
  const text = await res.text()
  if (!text) {
    return res.statusText || `HTTP ${res.status}`
  }
  try {
    const parsed = JSON.parse(text) as { detail?: unknown; message?: unknown }
    if (typeof parsed.detail === 'string') {
      return parsed.detail
    }
    if (Array.isArray(parsed.detail)) {
      return parsed.detail
        .map((item) => {
          if (typeof item === 'object' && item !== null && 'msg' in item) {
            return String((item as { msg: unknown }).msg)
          }
          return JSON.stringify(item)
        })
        .join('; ')
    }
    if (typeof parsed.message === 'string') {
      return parsed.message
    }
  } catch {
    // Non-JSON error body
  }
  return text
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = {
    Accept: 'application/json',
  }
  if (options.token) {
    headers.Authorization = `Bearer ${options.token}`
  }
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json'
  }
  if (options.idempotencyKey) {
    headers['Idempotency-Key'] = options.idempotencyKey
  }

  const res = await fetch(path, {
    method: options.method ?? 'GET',
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    signal: options.signal,
  })

  if (!res.ok) {
    const detail = await parseErrorDetail(res)
    throw new ApiError(res.status, detail)
  }

  return (await res.json()) as T
}

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const usp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && String(v).trim() !== '') {
      usp.set(k, String(v))
    }
  }
  const qs = usp.toString()
  return qs ? `?${qs}` : ''
}

export const apiClient = {
  getHealth(signal?: AbortSignal): Promise<HealthResponse> {
    return apiFetch<HealthResponse>('/api/health', { signal })
  },

  listPrincipals(signal?: AbortSignal): Promise<PrincipalView[]> {
    return apiFetch<PrincipalView[]>('/api/auth/principals', { signal })
  },

  login(principalId: string, signal?: AbortSignal): Promise<LoginResponse> {
    return apiFetch<LoginResponse>('/api/auth/login', {
      method: 'POST',
      body: { principal_id: principalId },
      signal,
    })
  },

  getMe(token: string, signal?: AbortSignal): Promise<PrincipalView> {
    return apiFetch<PrincipalView>('/api/auth/me', { token, signal })
  },

  listCases(token: string, signal?: AbortSignal): Promise<CaseRecord[]> {
    return apiFetch<CaseRecord[]>('/api/cases', { token, signal })
  },

  getCaseDetail(token: string, caseId: string, signal?: AbortSignal): Promise<CaseDetail> {
    return apiFetch<CaseDetail>(`/api/cases/${encodeURIComponent(caseId)}`, { token, signal })
  },

  listSimilarCases(
    token: string,
    caseId: string,
    limit = 5,
    signal?: AbortSignal,
  ): Promise<CaseRecord[]> {
    return apiFetch<CaseRecord[]>(
      `/api/cases/${encodeURIComponent(caseId)}/similar${buildQuery({ limit })}`,
      { token, signal },
    )
  },

  getCaseRingGraph(token: string, caseId: string, signal?: AbortSignal): Promise<RingGraphExport> {
    return apiFetch<RingGraphExport>(
      `/api/cases/${encodeURIComponent(caseId)}/ring-graph`,
      { token, signal },
    )
  },

  getFullRingGraph(token: string, signal?: AbortSignal): Promise<RingGraphExport> {
    return apiFetch<RingGraphExport>('/api/ring-graph', { token, signal })
  },

  listDisputes(
    token: string,
    status?: string,
    signal?: AbortSignal,
  ): Promise<DisputeQueueItem[]> {
    return apiFetch<DisputeQueueItem[]>(`/api/disputes${buildQuery({ status })}`, {
      token,
      signal,
    })
  },

  getDispute(token: string, disputeId: string, signal?: AbortSignal): Promise<DisputeQueueItem> {
    return apiFetch<DisputeQueueItem>(`/api/disputes/${encodeURIComponent(disputeId)}`, {
      token,
      signal,
    })
  },

  listMerchants(token: string, signal?: AbortSignal): Promise<MerchantProfile[]> {
    return apiFetch<MerchantProfile[]>('/api/merchants', { token, signal })
  },

  getMerchant(
    token: string,
    merchantId: string,
    signal?: AbortSignal,
  ): Promise<MerchantProfile> {
    return apiFetch<MerchantProfile>(`/api/merchants/${encodeURIComponent(merchantId)}`, {
      token,
      signal,
    })
  },

  getTransaction(
    token: string,
    txnId: string,
    signal?: AbortSignal,
  ): Promise<StoredTransaction> {
    return apiFetch<StoredTransaction>(`/api/transactions/${encodeURIComponent(txnId)}`, {
      token,
      signal,
    })
  },

  hybridSearch(
    token: string,
    body: SearchRequestBody,
    signal?: AbortSignal,
  ): Promise<HybridSearchResponse> {
    return apiFetch<HybridSearchResponse>('/api/search', {
      method: 'POST',
      token,
      body,
      signal,
    })
  },

  copilotChat(
    token: string,
    body: CopilotRequest,
    signal?: AbortSignal,
  ): Promise<CopilotResponse> {
    return apiFetch<CopilotResponse>('/api/copilot/chat', {
      method: 'POST',
      token,
      body,
      signal,
    })
  },

  getCopilotSession(
    token: string,
    sessionId: string,
    caseId?: string,
    signal?: AbortSignal,
  ): Promise<CopilotSessionRecord> {
    return apiFetch<CopilotSessionRecord>(
      `/api/copilot/sessions/${encodeURIComponent(sessionId)}${buildQuery({ case_id: caseId })}`,
      { token, signal },
    )
  },

  listApprovals(
    token: string,
    filters: { case_id?: string; status?: string } = {},
    signal?: AbortSignal,
  ): Promise<ApprovalRecord[]> {
    return apiFetch<ApprovalRecord[]>(
      `/api/approvals${buildQuery({ case_id: filters.case_id, status: filters.status })}`,
      { token, signal },
    )
  },

  proposeApproval(
    token: string,
    body: ApiProposeApprovalRequest,
    idempotencyKey?: string,
    signal?: AbortSignal,
  ): Promise<ApprovalRecord> {
    return apiFetch<ApprovalRecord>('/api/approvals', {
      method: 'POST',
      token,
      body,
      idempotencyKey,
      signal,
    })
  },

  grantFraudSignoff(
    token: string,
    approvalId: string,
    comment = '',
    signal?: AbortSignal,
  ): Promise<ApprovalRecord> {
    return apiFetch<ApprovalRecord>(
      `/api/approvals/${encodeURIComponent(approvalId)}/fraud-signoff`,
      {
        method: 'POST',
        token,
        body: { comment },
        signal,
      },
    )
  },

  approveAction(
    token: string,
    approvalId: string,
    comment = '',
    signal?: AbortSignal,
  ): Promise<ApprovalRecord> {
    return apiFetch<ApprovalRecord>(
      `/api/approvals/${encodeURIComponent(approvalId)}/approve`,
      {
        method: 'POST',
        token,
        body: { comment },
        signal,
      },
    )
  },

  rejectAction(
    token: string,
    approvalId: string,
    rejectionReason: string,
    signal?: AbortSignal,
  ): Promise<ApprovalRecord> {
    return apiFetch<ApprovalRecord>(
      `/api/approvals/${encodeURIComponent(approvalId)}/reject`,
      {
        method: 'POST',
        token,
        body: { rejection_reason: rejectionReason },
        signal,
      },
    )
  },

  executeApproval(
    token: string,
    approvalId: string,
    signal?: AbortSignal,
  ): Promise<ApprovalRecord> {
    return apiFetch<ApprovalRecord>(
      `/api/approvals/${encodeURIComponent(approvalId)}/execute`,
      {
        method: 'POST',
        token,
        signal,
      },
    )
  },

  verifyApproval(
    token: string,
    approvalId: string,
    notes = '',
    signal?: AbortSignal,
  ): Promise<ApprovalRecord> {
    return apiFetch<ApprovalRecord>(
      `/api/approvals/${encodeURIComponent(approvalId)}/verify`,
      {
        method: 'POST',
        token,
        body: { notes },
        signal,
      },
    )
  },

  reverseApproval(
    token: string,
    approvalId: string,
    reversalReason: string,
    signal?: AbortSignal,
  ): Promise<ApprovalRecord> {
    return apiFetch<ApprovalRecord>(
      `/api/approvals/${encodeURIComponent(approvalId)}/reverse`,
      {
        method: 'POST',
        token,
        body: { reversal_reason: reversalReason },
        signal,
      },
    )
  },

  unmaskToken(
    token: string,
    body: ApiUnmaskRequest,
    signal?: AbortSignal,
  ): Promise<UnmaskTokenResponse> {
    return apiFetch<UnmaskTokenResponse>('/api/unmask', {
      method: 'POST',
      token,
      body,
      signal,
    })
  },

  listAuditLogs(
    token: string,
    filters: { event_type?: string; limit?: number } = {},
    signal?: AbortSignal,
  ): Promise<AuditLogRecord[]> {
    return apiFetch<AuditLogRecord[]>(
      `/api/audit-logs${buildQuery({ event_type: filters.event_type, limit: filters.limit })}`,
      { token, signal },
    )
  },

  getGatewayUsageSummary(
    token: string,
    filters: { case_id?: string; session_id?: string } = {},
    signal?: AbortSignal,
  ): Promise<AiUsageSummary> {
    return apiFetch<AiUsageSummary>(
      `/api/gateway/usage${buildQuery({ case_id: filters.case_id, session_id: filters.session_id })}`,
      { token, signal },
    )
  },

  listGatewayUsageLogs(
    token: string,
    filters: { case_id?: string; session_id?: string; limit?: number } = {},
    signal?: AbortSignal,
  ): Promise<AiUsageRecord[]> {
    return apiFetch<AiUsageRecord[]>(
      `/api/gateway/usage/logs${buildQuery({
        case_id: filters.case_id,
        session_id: filters.session_id,
        limit: filters.limit,
      })}`,
      { token, signal },
    )
  },
}
