"""Approvals, append-only audit logs, copilot sessions, and AI usage persistence."""

import json
import sqlite3
import uuid

from app.store.models import (
    AiUsageRecord,
    AiUsageSummary,
    ApprovalRecord,
    AuditLogRecord,
    CopilotSessionRecord,
)
from app.store.repository.base import (
    AccessDeniedError,
    can_access_restricted,
    row_to_approval,
    row_to_audit_log,
    utc_now_iso,
)


def _row_to_ai_usage(row: sqlite3.Row) -> AiUsageRecord:
    return AiUsageRecord(
        usage_id=str(row["usage_id"]),
        invocation_id=str(row["invocation_id"]),
        run_id=str(row["run_id"]),
        ts_utc=str(row["ts_utc"]),
        request_type=row["request_type"],
        model=str(row["model"]),
        case_id=str(row["case_id"]),
        session_id=str(row["session_id"]),
        actor_id=str(row["actor_id"]),
        actor_role=str(row["actor_role"]),
        status=row["status"],
        input_tokens=int(row["input_tokens"]),
        output_tokens=int(row["output_tokens"]),
        cached_tokens=int(row["cached_tokens"]),
        total_tokens=int(row["total_tokens"]),
        reserved_cost_usd=float(row["reserved_cost_usd"]),
        cost_usd=float(row["cost_usd"]),
        pricing_known=bool(row["pricing_known"]),
        latency_ms=int(row["latency_ms"]),
        error_category=str(row["error_category"]),
        updated_at=str(row["updated_at"]),
    )


class ConcurrentTransitionError(RuntimeError):
    """Raised when an atomic compare-and-swap state transition fails."""


class GovernanceRepositoryMixin:
    """Repository methods for approvals, audit_logs, copilot_sessions, and ai_usage_logs."""

    _conn: sqlite3.Connection

    def create_approval(
        self,
        record: ApprovalRecord,
        *,
        commit: bool = True,
    ) -> ApprovalRecord:
        self._conn.execute(
            """
            INSERT INTO approvals (
                approval_id, action_id, case_id, dispute_id, target, action_type,
                amount, amount_inr, currency, reason, evidence, expected_impact,
                rollback_plan, payload_json, status, approval_stage,
                requires_fraud_signoff, requires_second_approver,
                requested_by, requested_role, requested_at,
                fraud_signoff_by, fraud_signoff_role, fraud_signoff_at,
                approved_by, approved_role, approved_at,
                second_approver_by, second_approver_role, second_approver_at,
                rejected_by, rejected_role, rejected_at, rejection_reason,
                idempotency_key, executed_at, execution_result_json,
                verified_by, verified_role, verified_at, verification_result_json,
                reversed_by, reversed_role, reversed_at, reversal_reason, reversal_result_json,
                created_at, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?
            )
            """,
            (
                record.approval_id,
                record.action_id,
                record.case_id,
                record.dispute_id,
                record.target,
                record.action_type,
                str(record.amount),
                record.amount_inr,
                record.currency,
                record.reason,
                record.evidence,
                record.expected_impact,
                record.rollback_plan,
                json.dumps(record.payload),
                record.status,
                record.approval_stage,
                int(record.requires_fraud_signoff),
                int(record.requires_second_approver),
                record.requested_by,
                record.requested_role,
                record.requested_at,
                record.fraud_signoff_by,
                record.fraud_signoff_role,
                record.fraud_signoff_at,
                record.approved_by,
                record.approved_role,
                record.approved_at,
                record.second_approver_by,
                record.second_approver_role,
                record.second_approver_at,
                record.rejected_by,
                record.rejected_role,
                record.rejected_at,
                record.rejection_reason,
                record.idempotency_key,
                record.executed_at,
                json.dumps(record.execution_result),
                record.verified_by,
                record.verified_role,
                record.verified_at,
                json.dumps(record.verification_result),
                record.reversed_by,
                record.reversed_role,
                record.reversed_at,
                record.reversal_reason,
                json.dumps(record.reversal_result),
                record.created_at,
                record.updated_at,
            ),
        )
        if commit:
            self._conn.commit()
        return record

    def get_approval(self, approval_id: str) -> ApprovalRecord | None:
        row = self._conn.execute(
            "SELECT * FROM approvals WHERE approval_id = ? OR action_id = ?",
            (approval_id, approval_id),
        ).fetchone()
        return row_to_approval(row) if row else None

    def get_approval_by_idempotency_key(self, idempotency_key: str) -> ApprovalRecord | None:
        row = self._conn.execute(
            "SELECT * FROM approvals WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        return row_to_approval(row) if row else None

    def list_approvals(
        self,
        *,
        case_id: str | None = None,
        status: str | None = None,
    ) -> list[ApprovalRecord]:
        clauses: list[str] = []
        params: list[object] = []
        if case_id:
            clauses.append("case_id = ?")
            params.append(case_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM approvals {where} ORDER BY created_at DESC",
            params,
        ).fetchall()
        return [row_to_approval(row) for row in rows]

    def update_approval(
        self,
        record: ApprovalRecord,
        *,
        expected_status: str | None = None,
        expected_stage: str | None = None,
        commit: bool = True,
    ) -> ApprovalRecord:
        params: list[object] = [
            record.status,
            record.approval_stage,
            record.fraud_signoff_by,
            record.fraud_signoff_role,
            record.fraud_signoff_at,
            record.approved_by,
            record.approved_role,
            record.approved_at,
            record.second_approver_by,
            record.second_approver_role,
            record.second_approver_at,
            record.rejected_by,
            record.rejected_role,
            record.rejected_at,
            record.rejection_reason,
            record.executed_at,
            json.dumps(record.execution_result),
            record.verified_by,
            record.verified_role,
            record.verified_at,
            json.dumps(record.verification_result),
            record.reversed_by,
            record.reversed_role,
            record.reversed_at,
            record.reversal_reason,
            json.dumps(record.reversal_result),
            record.updated_at,
            record.approval_id,
        ]
        where_extra = ""
        if expected_status is not None:
            where_extra += " AND status = ?"
            params.append(expected_status)
        if expected_stage is not None:
            where_extra += " AND approval_stage = ?"
            params.append(expected_stage)

        cursor = self._conn.execute(
            f"""
            UPDATE approvals SET
                status = ?,
                approval_stage = ?,
                fraud_signoff_by = ?,
                fraud_signoff_role = ?,
                fraud_signoff_at = ?,
                approved_by = ?,
                approved_role = ?,
                approved_at = ?,
                second_approver_by = ?,
                second_approver_role = ?,
                second_approver_at = ?,
                rejected_by = ?,
                rejected_role = ?,
                rejected_at = ?,
                rejection_reason = ?,
                executed_at = ?,
                execution_result_json = ?,
                verified_by = ?,
                verified_role = ?,
                verified_at = ?,
                verification_result_json = ?,
                reversed_by = ?,
                reversed_role = ?,
                reversed_at = ?,
                reversal_reason = ?,
                reversal_result_json = ?,
                updated_at = ?
            WHERE approval_id = ?{where_extra}
            """,
            params,
        )
        if (expected_status is not None or expected_stage is not None) and cursor.rowcount != 1:
            raise ConcurrentTransitionError(
                f"Approval '{record.approval_id}' is no longer in expected status/stage "
                f"('{expected_status}' / '{expected_stage}')."
            )
        if commit:
            self._conn.commit()
        return record

    def append_audit_log(
        self,
        *,
        event_type: str,
        source: str,
        detail: str,
        actor_id: str = "system",
        actor_role: str = "system",
        severity: str = "INFO",
        target_id: str = "",
        metadata: dict[str, object] | None = None,
        event_id: str | None = None,
        ts_utc: str | None = None,
        commit: bool = True,
    ) -> AuditLogRecord:
        record = AuditLogRecord(
            event_id=event_id or f"AUD-{uuid.uuid4().hex[:8].upper()}",
            ts_utc=ts_utc or utc_now_iso(),
            actor_id=actor_id,
            actor_role=actor_role,
            event_type=event_type,
            severity=severity,  # type: ignore[arg-type]
            source=source,
            target_id=target_id,
            detail=detail,
            metadata=metadata or {},
        )
        self._conn.execute(
            """
            INSERT OR IGNORE INTO audit_logs (
                event_id, ts_utc, actor_id, actor_role, event_type,
                severity, source, target_id, detail, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.event_id,
                record.ts_utc,
                record.actor_id,
                record.actor_role,
                record.event_type,
                record.severity,
                record.source,
                record.target_id,
                record.detail,
                json.dumps(record.metadata),
            ),
        )
        if commit:
            self._conn.commit()
        return record

    def list_audit_logs(
        self,
        *,
        event_type: str | None = None,
        limit: int = 100,
    ) -> list[AuditLogRecord]:
        if event_type:
            rows = self._conn.execute(
                "SELECT * FROM audit_logs WHERE event_type = ? ORDER BY ts_utc DESC LIMIT ?",
                (event_type, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM audit_logs ORDER BY ts_utc DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [row_to_audit_log(row) for row in rows]

    def get_session(self, session_id: str) -> CopilotSessionRecord | None:
        row = self._conn.execute(
            "SELECT * FROM copilot_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if not row:
            return None
        return CopilotSessionRecord(
            session_id=str(row["session_id"]),
            case_id=str(row["case_id"]),
            actor_id=str(row["actor_id"]),
            actor_role=str(row["actor_role"]),
            messages=json.loads(str(row["messages_json"])),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def upsert_session(self, record: CopilotSessionRecord) -> CopilotSessionRecord:
        self._conn.execute(
            """
            INSERT INTO copilot_sessions (
                session_id, case_id, actor_id, actor_role, messages_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                case_id = excluded.case_id,
                actor_id = excluded.actor_id,
                actor_role = excluded.actor_role,
                messages_json = excluded.messages_json,
                updated_at = excluded.updated_at
            """,
            (
                record.session_id,
                record.case_id,
                record.actor_id,
                record.actor_role,
                json.dumps(record.messages),
                record.created_at,
                record.updated_at,
            ),
        )
        self._conn.commit()
        return record

    def reserve_ai_budget(
        self,
        *,
        invocation_id: str,
        request_type: str,
        model: str,
        reserve_cost_usd: float,
        daily_budget_usd: float = 0.0,
        session_budget_usd: float = 0.0,
        pricing_known: bool = True,
        run_id: str = "",
        case_id: str = "",
        session_id: str = "",
        actor_id: str = "system",
        actor_role: str = "system",
    ) -> tuple[bool, AiUsageRecord, str]:
        """Atomically check daily/session caps and reserve budget via BEGIN IMMEDIATE."""
        started_tx = not self._conn.in_transaction
        if started_tx:
            self._conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self._conn.execute(
                "SELECT * FROM ai_usage_logs WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            if existing is not None:
                rec = _row_to_ai_usage(existing)
                if started_tx:
                    self._conn.commit()
                if rec.status == "reserved":
                    return True, rec, ""
                return False, rec, rec.error_category or "duplicate_invocation"

            now = utc_now_iso()
            day_start = f"{now[:10]}T00:00:00Z"

            daily_spend = float(
                self._conn.execute(
                    """
                    SELECT COALESCE(SUM(
                        CASE
                            WHEN status = 'reserved' THEN reserved_cost_usd
                            WHEN status = 'ok' THEN cost_usd
                            ELSE 0.0
                        END
                    ), 0.0)
                    FROM ai_usage_logs
                    WHERE ts_utc >= ?
                    """,
                    (day_start,),
                ).fetchone()[0]
            )

            blocked_reason = ""
            if daily_budget_usd > 0.0 and (daily_spend + reserve_cost_usd) > (
                daily_budget_usd + 1e-12
            ):
                blocked_reason = "daily_budget_exceeded"
            elif session_budget_usd > 0.0 and session_id:
                session_spend = float(
                    self._conn.execute(
                        """
                        SELECT COALESCE(SUM(
                            CASE
                                WHEN status = 'reserved' THEN reserved_cost_usd
                                WHEN status = 'ok' THEN cost_usd
                                ELSE 0.0
                            END
                        ), 0.0)
                        FROM ai_usage_logs
                        WHERE session_id = ?
                        """,
                        (session_id,),
                    ).fetchone()[0]
                )
                if (session_spend + reserve_cost_usd) > (session_budget_usd + 1e-12):
                    blocked_reason = "session_budget_exceeded"

            status = "budget_blocked" if blocked_reason else "reserved"
            applied_reserve = 0.0 if blocked_reason else round(float(reserve_cost_usd), 8)
            record = AiUsageRecord(
                usage_id=f"AIU-{uuid.uuid4().hex[:10].upper()}",
                invocation_id=invocation_id,
                run_id=run_id,
                ts_utc=now,
                request_type=request_type,  # type: ignore[arg-type]
                model=model,
                case_id=case_id,
                session_id=session_id,
                actor_id=actor_id,
                actor_role=actor_role,
                status=status,  # type: ignore[arg-type]
                reserved_cost_usd=applied_reserve,
                cost_usd=0.0,
                pricing_known=pricing_known,
                error_category=blocked_reason,
                updated_at=now,
            )
            self._conn.execute(
                """
                INSERT INTO ai_usage_logs (
                    usage_id, invocation_id, run_id, ts_utc, request_type, model,
                    case_id, session_id, actor_id, actor_role, status,
                    input_tokens, output_tokens, cached_tokens, total_tokens,
                    reserved_cost_usd, cost_usd, pricing_known, latency_ms,
                    error_category, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, ?, 0.0, ?, 0, ?, ?)
                """,
                (
                    record.usage_id,
                    record.invocation_id,
                    record.run_id,
                    record.ts_utc,
                    record.request_type,
                    record.model,
                    record.case_id,
                    record.session_id,
                    record.actor_id,
                    record.actor_role,
                    record.status,
                    record.reserved_cost_usd,
                    int(record.pricing_known),
                    record.error_category,
                    record.updated_at,
                ),
            )
            if started_tx:
                self._conn.commit()
            return (not blocked_reason), record, blocked_reason
        except Exception:
            if started_tx and self._conn.in_transaction:
                self._conn.rollback()
            raise

    def record_or_finalize_ai_usage(
        self,
        *,
        invocation_id: str,
        status: str,
        request_type: str,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
        total_tokens: int = 0,
        cost_usd: float = 0.0,
        pricing_known: bool = True,
        latency_ms: int = 0,
        error_category: str = "",
        run_id: str = "",
        case_id: str = "",
        session_id: str = "",
        actor_id: str = "system",
        actor_role: str = "system",
    ) -> tuple[AiUsageRecord, bool]:
        """Reconcile a reserved call or insert a usage record, deduplicated by invocation_id."""
        started_tx = not self._conn.in_transaction
        if started_tx:
            self._conn.execute("BEGIN IMMEDIATE")
        try:
            now = utc_now_iso()
            existing = self._conn.execute(
                "SELECT * FROM ai_usage_logs WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            if existing is not None:
                existing_rec = _row_to_ai_usage(existing)
                if existing_rec.status != "reserved":
                    if started_tx:
                        self._conn.commit()
                    return existing_rec, False

                self._conn.execute(
                    """
                    UPDATE ai_usage_logs SET
                        run_id = CASE WHEN ? != '' THEN ? ELSE run_id END,
                        status = ?,
                        input_tokens = ?,
                        output_tokens = ?,
                        cached_tokens = ?,
                        total_tokens = ?,
                        reserved_cost_usd = 0.0,
                        cost_usd = ?,
                        pricing_known = ?,
                        latency_ms = ?,
                        error_category = ?,
                        updated_at = ?
                    WHERE invocation_id = ? AND status = 'reserved'
                    """,
                    (
                        run_id,
                        run_id,
                        status,
                        input_tokens,
                        output_tokens,
                        cached_tokens,
                        total_tokens,
                        round(float(cost_usd), 8),
                        int(pricing_known),
                        latency_ms,
                        error_category,
                        now,
                        invocation_id,
                    ),
                )
                updated_row = self._conn.execute(
                    "SELECT * FROM ai_usage_logs WHERE invocation_id = ?",
                    (invocation_id,),
                ).fetchone()
                if started_tx:
                    self._conn.commit()
                return _row_to_ai_usage(updated_row), True

            record = AiUsageRecord(
                usage_id=f"AIU-{uuid.uuid4().hex[:10].upper()}",
                invocation_id=invocation_id,
                run_id=run_id,
                ts_utc=now,
                request_type=request_type,  # type: ignore[arg-type]
                model=model,
                case_id=case_id,
                session_id=session_id,
                actor_id=actor_id,
                actor_role=actor_role,
                status=status,  # type: ignore[arg-type]
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_tokens=cached_tokens,
                total_tokens=total_tokens,
                reserved_cost_usd=0.0,
                cost_usd=round(float(cost_usd), 8),
                pricing_known=pricing_known,
                latency_ms=latency_ms,
                error_category=error_category,
                updated_at=now,
            )
            self._conn.execute(
                """
                INSERT INTO ai_usage_logs (
                    usage_id, invocation_id, run_id, ts_utc, request_type, model,
                    case_id, session_id, actor_id, actor_role, status,
                    input_tokens, output_tokens, cached_tokens, total_tokens,
                    reserved_cost_usd, cost_usd, pricing_known, latency_ms,
                    error_category, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, ?, ?, ?)
                """,
                (
                    record.usage_id,
                    record.invocation_id,
                    record.run_id,
                    record.ts_utc,
                    record.request_type,
                    record.model,
                    record.case_id,
                    record.session_id,
                    record.actor_id,
                    record.actor_role,
                    record.status,
                    record.input_tokens,
                    record.output_tokens,
                    record.cached_tokens,
                    record.total_tokens,
                    record.cost_usd,
                    int(record.pricing_known),
                    record.latency_ms,
                    record.error_category,
                    record.updated_at,
                ),
            )
            if started_tx:
                self._conn.commit()
            return record, True
        except Exception:
            if started_tx and self._conn.in_transaction:
                self._conn.rollback()
            raise

    def _require_usage_access(
        self,
        *,
        actor_role: str,
        actor_id: str,
        source: str,
        target_id: str,
    ) -> None:
        if not can_access_restricted(actor_role):
            self.append_audit_log(
                actor_id=actor_id,
                actor_role=actor_role,
                event_type="ACCESS_DENIED",
                severity="MEDIUM",
                source=source,
                target_id=target_id,
                detail=f"Role '{actor_role}' denied access to AI gateway usage telemetry.",
            )
            raise AccessDeniedError(
                f"Role '{actor_role}' is not entitled to access AI gateway usage telemetry."
            )

    def list_ai_usage_logs(
        self,
        *,
        actor_role: str,
        actor_id: str = "unknown",
        case_id: str | None = None,
        session_id: str | None = None,
        run_id: str | None = None,
        limit: int = 100,
    ) -> list[AiUsageRecord]:
        """List AI usage telemetry records (restricted to entitled lead/compliance roles)."""
        self._require_usage_access(
            actor_role=actor_role,
            actor_id=actor_id,
            source="store.list_ai_usage_logs",
            target_id=case_id or session_id or "gateway_usage",
        )
        clauses: list[str] = []
        params: list[object] = []
        if case_id:
            clauses.append("case_id = ?")
            params.append(case_id)
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if run_id:
            clauses.append("run_id = ?")
            params.append(run_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = self._conn.execute(
            f"SELECT * FROM ai_usage_logs {where} ORDER BY ts_utc DESC LIMIT ?",
            params,
        ).fetchall()
        return [_row_to_ai_usage(row) for row in rows]

    def get_ai_usage_summary(
        self,
        *,
        actor_role: str,
        actor_id: str = "unknown",
        case_id: str | None = None,
        session_id: str | None = None,
        since_utc: str | None = None,
    ) -> AiUsageSummary:
        """Aggregate AI token and cost totals (restricted to entitled lead/compliance roles)."""
        self._require_usage_access(
            actor_role=actor_role,
            actor_id=actor_id,
            source="store.get_ai_usage_summary",
            target_id=case_id or session_id or "gateway_usage",
        )
        clauses: list[str] = []
        params: list[object] = []
        if case_id:
            clauses.append("case_id = ?")
            params.append(case_id)
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if since_utc:
            clauses.append("ts_utc >= ?")
            params.append(since_utc)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM ai_usage_logs {where}",
            params,
        ).fetchall()

        summary = AiUsageSummary()
        by_model: dict[str, dict[str, float | int]] = {}
        by_req: dict[str, dict[str, float | int]] = {}

        for row in rows:
            rec = _row_to_ai_usage(row)
            summary.total_calls += 1
            if rec.status == "ok":
                summary.successful_calls += 1
            elif rec.status == "reserved":
                summary.reserved_calls += 1
            elif rec.status in {"blocked", "budget_blocked"}:
                summary.blocked_calls += 1
            elif rec.status in {"error", "fallback"}:
                summary.error_calls += 1

            summary.input_tokens += rec.input_tokens
            summary.output_tokens += rec.output_tokens
            summary.cached_tokens += rec.cached_tokens
            summary.total_tokens += rec.total_tokens
            summary.total_cost_usd = round(summary.total_cost_usd + rec.cost_usd, 8)
            summary.reserved_cost_usd = round(summary.reserved_cost_usd + rec.reserved_cost_usd, 8)

            m_bucket = by_model.setdefault(
                rec.model,
                {"calls": 0, "tokens": 0, "cost_usd": 0.0},
            )
            m_bucket["calls"] = int(m_bucket["calls"]) + 1
            m_bucket["tokens"] = int(m_bucket["tokens"]) + rec.total_tokens
            m_bucket["cost_usd"] = round(float(m_bucket["cost_usd"]) + rec.cost_usd, 8)

            r_bucket = by_req.setdefault(
                rec.request_type,
                {"calls": 0, "tokens": 0, "cost_usd": 0.0},
            )
            r_bucket["calls"] = int(r_bucket["calls"]) + 1
            r_bucket["tokens"] = int(r_bucket["tokens"]) + rec.total_tokens
            r_bucket["cost_usd"] = round(float(r_bucket["cost_usd"]) + rec.cost_usd, 8)

        summary.by_model = by_model
        summary.by_request_type = by_req
        return summary
