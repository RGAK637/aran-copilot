export type RoleName =
  | 'fraud_analyst'
  | 'fraud_lead'
  | 'dispute_analyst'
  | 'compliance_officer'
  | 'readonly_viewer'
  | 'merchant_user'

export interface HealthResponse {
  status: string
  service: string
  version: string
  llm_model: string
  embedding_model: string
  llm_configured: boolean
  langsmith_tracing: boolean
  sqlite_fts5_available: boolean
  sqlite_vec_available: boolean
}

export interface LoginRequest {
  principal_id: string
}

export interface LoginResponse {
  access_token: string
  token_type: string
  principal_id: string
  display_name: string
  role: string
  merchant_scope: string
}

export interface PrincipalView {
  principal_id: string
  display_name: string
  role: string
  merchant_scope: string
}

export type PaymentMethod = 'card' | 'upi' | 'wallet' | 'netbanking'

export interface StoredTransaction {
  txn_id: string
  timestamp_utc: string
  amount_inr: number
  currency: string
  payment_method: PaymentMethod
  card_token: string
  bin: string
  last4: string
  payment_token: string
  customer_id: string
  customer_token: string
  merchant_id: string
  device_id: string
  ip_token: string
  subnet_token: string
  fraud_score: number | null
  reason_codes: string[]
  gt_fraud: boolean
  gt_ring_id: string
}

export interface StoredChargeback {
  dispute_id: string
  txn_id: string
  network: string
  card_token: string
  bin: string
  last4: string
  cardholder_token: string
  reason_code: string
  reason_desc: string
  amount_inr: number
  currency: string
  received_at: string
  due_at: string
  status: string
  outcome: '' | 'won' | 'lost'
  evidence_refs: string[]
}

export interface DisputeQueueItem {
  dispute_id: string
  txn_id: string
  merchant_id: string
  network: string
  bin: string
  last4: string
  reason_code: string
  reason_desc: string
  amount_inr: number
  currency: string
  received_at: string
  due_at: string
  hours_remaining: number | null
  within_48h: boolean
  status: string
  outcome: string
  evidence_refs: string[]
}

export interface MerchantProfile {
  merchant_id: string
  display_name: string
  category: string
  risk_tier: 'low' | 'medium' | 'high'
  chargeback_rate_pct: number
  payout_hold_active: boolean
  notes: string
  updated_at: string
}

export interface CaseRecord {
  case_id: string
  title: string
  case_type: 'fraud_ring' | 'chargeback' | 'mixed'
  ring_id: string
  primary_txn_id: string
  dispute_id: string
  status: string
  risk_score: number | null
  summary: string
  restricted: boolean
  origin: 'operational' | 'ground_truth_seed'
  created_at: string
  updated_at: string
}

export type EntityType =
  | 'customer'
  | 'card'
  | 'upi'
  | 'wallet'
  | 'device'
  | 'ip'
  | 'subnet'
  | 'merchant'
  | 'dispute'

export interface CaseEntity {
  case_id: string
  entity_type: EntityType
  entity_id: string
  label: string
  risk_flag: boolean
}

export interface CaseRelationship {
  case_id: string
  src_type: string
  src_id: string
  relation: string
  dst_type: string
  dst_id: string
  weight: number
  evidence: string
}

export interface DocumentRecord {
  doc_id: string
  doc_type: 'evidence' | 'complaint' | 'policy' | 'internal_note' | 'case_summary'
  title: string
  source_path: string
  extraction_method: 'pdf_text' | 'ocr' | 'eml' | 'text' | 'system'
  text: string
  merchant_id: string
  reason_code: string
  payment_method: string
  doc_date: string
  case_id: string
  untrusted_data: boolean
  restricted: boolean
  metadata: Record<string, string>
}

export interface CaseDetail {
  case: CaseRecord
  transactions: StoredTransaction[]
  entities: CaseEntity[]
  relationships: CaseRelationship[]
  chargebacks: StoredChargeback[]
  documents: DocumentRecord[]
}

export interface GraphNode {
  node_id: string
  entity_type: EntityType
  entity_id: string
  label: string
  risk_flag: boolean
  ring_id: string
  case_id: string
  degree: number
  metadata: Record<string, unknown>
}

export interface GraphEdge {
  src_id: string
  dst_id: string
  src_type: string
  src_entity_id: string
  relation: string
  dst_type: string
  dst_entity_id: string
  weight: number
  evidence: string
  ring_id: string
}

export interface DetectedRing {
  ring_id: string
  ring_fingerprint: string
  fingerprint_version: number
  case_id: string
  anchor_txn_id: string
  lifecycle_status: 'active' | 'merged' | 'split' | 'ambiguous_review'
  transaction_ids: string[]
  customer_ids: string[]
  merchant_ids: string[]
  shared_devices: string[]
  shared_subnets: string[]
  shared_instruments: string[]
  shared_bins: string[]
  dispute_ids: string[]
  ring_risk_score: number
  reason_codes: string[]
  summary: string
}

export interface RingGraphExport {
  nodes: GraphNode[]
  edges: GraphEdge[]
  rings: DetectedRing[]
  non_ring_entities: GraphNode[]
}

export interface SearchFilters {
  doc_type?: string | null
  merchant_id?: string | null
  reason_code?: string | null
  payment_method?: string | null
  date_from?: string | null
  date_to?: string | null
  case_id?: string | null
}

export interface SearchRequestBody {
  query: string
  filters?: SearchFilters
  limit?: number
}

export interface HybridSearchHit {
  doc_id: string
  doc_type: string
  title: string
  snippet: string
  text: string
  rrf_score: number
  bm25_score: number | null
  bm25_rank: number | null
  vec_distance: number | null
  vec_similarity: number | null
  vec_rank: number | null
  merchant_id: string
  reason_code: string
  payment_method: string
  doc_date: string
  case_id: string
  untrusted_data: boolean
  restricted: boolean
  metadata: Record<string, string>
}

export interface HybridSearchResponse {
  query: string
  mode: 'hybrid' | 'bm25_fallback'
  fallback_used: boolean
  warning: string | null
  rrf_k: number
  hits: HybridSearchHit[]
  bm25_candidates: number
  vec_candidates: number
}

export type ActionType =
  | 'submit_representment'
  | 'accept_chargeback'
  | 'hold_merchant_payout'
  | 'release_merchant_payout'

export type ApprovalStatus =
  | 'proposed'
  | 'approved'
  | 'rejected'
  | 'executed'
  | 'verified'
  | 'reversed'
  | 'failed'

export type ApprovalStage =
  | 'awaiting_fraud_signoff'
  | 'awaiting_approval'
  | 'awaiting_second_approval'
  | 'approved'
  | 'rejected'
  | 'executed'
  | 'verified'
  | 'reversed'
  | 'failed'

export interface EvidenceVerification {
  doc_id: string
  verified_recipient_signed: boolean
  verified_by?: string
  verified_role?: string
  verified_at?: string
  notes?: string
}

export interface ApiProposeApprovalRequest {
  action_type: ActionType
  case_id?: string
  dispute_id?: string
  merchant_id?: string
  target?: string
  amount?: string | number | null
  amount_inr?: number | null
  currency?: string
  reason?: string
  expected_impact?: string
  rollback_plan?: string
  cited_evidence_ids?: string[]
  evidence_verification?: EvidenceVerification | null
  payload?: Record<string, unknown>
  idempotency_key?: string | null
}

export interface ApprovalRecord {
  approval_id: string
  action_id: string
  case_id: string
  dispute_id: string
  target: string
  action_type: ActionType | string
  amount: string | number
  amount_inr: number
  currency: string
  reason: string
  evidence: string
  expected_impact: string
  rollback_plan: string
  payload: Record<string, unknown>
  status: ApprovalStatus
  approval_stage: ApprovalStage
  requires_fraud_signoff: boolean
  requires_second_approver: boolean
  requested_by: string
  requested_role: string
  requested_at: string
  fraud_signoff_by: string
  fraud_signoff_role: string
  fraud_signoff_at: string
  approved_by: string
  approved_role: string
  approved_at: string
  second_approver_by: string
  second_approver_role: string
  second_approver_at: string
  rejected_by: string
  rejected_role: string
  rejected_at: string
  rejection_reason: string
  idempotency_key: string | null
  executed_at: string
  execution_result: Record<string, unknown>
  verified_by: string
  verified_role: string
  verified_at: string
  verification_result: Record<string, unknown>
  reversed_by: string
  reversed_role: string
  reversed_at: string
  reversal_reason: string
  reversal_result: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface ApiUnmaskRequest {
  token: string
  reason: string
  case_id?: string
  dispute_id?: string
}

export interface UnmaskTokenResponse {
  token: string
  clear_value: string
  audit_event_id: string
  case_id: string
  dispute_id: string
}

export interface AuditLogRecord {
  event_id: string
  ts_utc: string
  actor_id: string
  actor_role: string
  event_type: string
  severity: 'HIGH' | 'MEDIUM' | 'LOW' | 'INFO'
  source: string
  target_id: string
  detail: string
  metadata: Record<string, unknown>
}

export interface AiUsageRecord {
  usage_id: string
  invocation_id: string
  run_id: string
  ts_utc: string
  request_type: 'chat' | 'embedding'
  model: string
  case_id: string
  session_id: string
  actor_id: string
  actor_role: string
  status: 'reserved' | 'ok' | 'fallback' | 'blocked' | 'budget_blocked' | 'error'
  input_tokens: number
  output_tokens: number
  cached_tokens: number
  total_tokens: number
  reserved_cost_usd: number
  cost_usd: number
  pricing_known: boolean
  latency_ms: number
  error_category: string
  updated_at: string
}

export interface AiUsageSummary {
  total_calls: number
  successful_calls: number
  reserved_calls: number
  blocked_calls: number
  error_calls: number
  input_tokens: number
  output_tokens: number
  cached_tokens: number
  total_tokens: number
  total_cost_usd: number
  reserved_cost_usd: number
  by_model: Record<string, { calls: number; tokens: number; cost_usd: number }>
  by_request_type: Record<string, { calls: number; tokens: number; cost_usd: number }>
}

export type CitationSourceType =
  | 'document'
  | 'transaction'
  | 'chargeback'
  | 'case'
  | 'merchant'
  | 'policy'
  | 'ring'

export interface Citation {
  source_id: string
  source_type: CitationSourceType
  title: string
  detail: string
}

export interface ProposedActionSummary {
  approval_id: string
  action_id: string
  action_type: string
  target: string
  status: string
  approval_stage: string
  requires_fraud_signoff: boolean
  requires_second_approver: boolean
  reason: string
}

export interface FraudAssessment {
  assessment: 'suspected_fraud' | 'low_risk' | 'insufficient_evidence'
  authoritative_confirmed: boolean
  max_fraud_score: number | null
  reason_codes: string[]
  key_txn_ids: string[]
  summary: string
  cited_source_ids: string[]
}

export interface RingFindings {
  ring_detected: boolean
  ring_id: string
  shared_hubs: string[]
  linked_merchants: string[]
  linked_customers: string[]
  similar_case_ids: string[]
  summary: string
  cited_source_ids: string[]
}

export interface CaseDisputeSyncEvent {
  triggered: boolean
  trigger_basis: 'authoritative_confirmed_fraud' | 'suspected_fraud_with_ring_signals' | 'none'
  affected_dispute_ids: string[]
  pol07_fraud_signoff_required: boolean
  audit_event_id: string
  detail: string
}

export interface DisputeFindings {
  dispute_ids: string[]
  due_at: string
  pol07_ready: boolean
  requires_fraud_signoff: boolean
  requires_second_approver: boolean
  draft_representment: string
  missing_evidence: string[]
  summary: string
  cited_source_ids: string[]
}

export interface MerchantRiskFindings {
  merchant_id: string
  risk_tier: string
  chargeback_rate_pct: number | null
  payout_hold_active: boolean
  diagnosis: 'fraud_ring_exposure' | 'operational_issue' | 'merchant_abuse' | 'insufficient_evidence'
  summary: string
  cited_source_ids: string[]
}

export interface CopilotRequest {
  user_query: string
  case_id?: string
  dispute_id?: string
  merchant_id?: string
  session_id?: string
}

export interface CopilotResponse {
  session_id: string
  run_id: string
  case_id: string
  answer: string
  abstained: boolean
  refused: boolean
  degraded_mode: boolean
  citations: Citation[]
  missing_evidence: string[]
  proposed_actions: ProposedActionSummary[]
  fraud_assessment: FraudAssessment | null
  ring_findings: RingFindings | null
  dispute_sync_event: CaseDisputeSyncEvent | null
  dispute_findings: DisputeFindings | null
  merchant_risk_findings: MerchantRiskFindings | null
  agents_executed: string[]
  warnings: string[]
}

export interface CopilotSessionMessage {
  role: 'user' | 'assistant' | string
  content: string
  run_id?: string
  ts_utc?: string
  abstained?: boolean
  refused?: boolean
  degraded_mode?: boolean
  citations?: Citation[]
  missing_evidence?: string[]
  proposed_actions?: ProposedActionSummary[]
  fraud_assessment?: FraudAssessment | null
  ring_findings?: RingFindings | null
  dispute_sync_event?: CaseDisputeSyncEvent | null
  dispute_findings?: DisputeFindings | null
  merchant_risk_findings?: MerchantRiskFindings | null
  agents_executed?: string[]
  warnings?: string[]
}

export interface CopilotSessionRecord {
  session_id: string
  case_id: string
  actor_id: string
  actor_role: string
  messages: CopilotSessionMessage[]
  created_at: string
  updated_at: string
}
