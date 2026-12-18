"""Transactions, score history, device logs, chargebacks, and merchant profiles."""

import json
import sqlite3

from app.store.models import (
    MerchantProfile,
    StoredChargeback,
    StoredDeviceLog,
    StoredTransaction,
    TransactionScoreHistoryRecord,
)
from app.store.repository.base import (
    row_to_chargeback,
    row_to_score_history,
    row_to_transaction,
    utc_now_iso,
)


class TransactionsRepositoryMixin:
    """Repository methods for transactions, score versions, device logs, chargebacks, merchants."""

    _conn: sqlite3.Connection

    def list_transactions(
        self,
        *,
        merchant_id: str | None = None,
        ring_id: str | None = None,
    ) -> list[StoredTransaction]:
        clauses: list[str] = []
        params: list[object] = []
        if merchant_id:
            clauses.append("merchant_id = ?")
            params.append(merchant_id)
        if ring_id:
            clauses.append("gt_ring_id = ?")
            params.append(ring_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM transactions {where} ORDER BY timestamp_utc ASC, txn_id ASC",
            params,
        ).fetchall()
        return [row_to_transaction(row) for row in rows]

    def get_transaction(self, txn_id: str) -> StoredTransaction | None:
        row = self._conn.execute(
            "SELECT * FROM transactions WHERE txn_id = ?",
            (txn_id,),
        ).fetchone()
        return row_to_transaction(row) if row else None

    def update_transaction_scoring(
        self,
        txn_id: str,
        *,
        fraud_score: float,
        reason_codes: list[str],
        commit: bool = True,
    ) -> None:
        self._conn.execute(
            "UPDATE transactions SET fraud_score = ?, reason_codes_json = ? WHERE txn_id = ?",
            (fraud_score, json.dumps(reason_codes), txn_id),
        )
        if commit:
            self._conn.commit()

    def get_current_score_history(self, txn_id: str) -> TransactionScoreHistoryRecord | None:
        row = self._conn.execute(
            "SELECT * FROM transaction_score_history WHERE txn_id = ? AND is_current = 1",
            (txn_id,),
        ).fetchone()
        return row_to_score_history(row) if row else None

    def list_score_history(self, txn_id: str) -> list[TransactionScoreHistoryRecord]:
        rows = self._conn.execute(
            "SELECT * FROM transaction_score_history WHERE txn_id = ? ORDER BY score_version ASC",
            (txn_id,),
        ).fetchall()
        return [row_to_score_history(row) for row in rows]

    def record_transaction_score_version(
        self,
        *,
        txn_id: str,
        fraud_score: float,
        rule_score: float,
        ml_baseline_score: float,
        ml_calibrated: bool,
        model_version: str,
        reason_codes: list[str],
        rescore_reason: str = "initial_scoring",
        scored_at: str | None = None,
        commit: bool = True,
    ) -> TransactionScoreHistoryRecord:
        """Append a new score version for txn_id while keeping prior versions immutable."""
        now = scored_at or utc_now_iso()
        row = self._conn.execute(
            "SELECT COALESCE(MAX(score_version), 0) FROM transaction_score_history WHERE txn_id = ?",
            (txn_id,),
        ).fetchone()
        next_version = int(row[0]) + 1

        self._conn.execute(
            "UPDATE transaction_score_history SET is_current = 0 WHERE txn_id = ? AND is_current = 1",
            (txn_id,),
        )
        self._conn.execute(
            """
            INSERT INTO transaction_score_history (
                txn_id, score_version, fraud_score, rule_score, ml_baseline_score,
                ml_calibrated, model_version, reason_codes_json, rescore_reason,
                is_current, scored_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                txn_id,
                next_version,
                fraud_score,
                rule_score,
                ml_baseline_score,
                int(ml_calibrated),
                model_version,
                json.dumps(reason_codes),
                rescore_reason,
                now,
            ),
        )
        self.update_transaction_scoring(
            txn_id,
            fraud_score=fraud_score,
            reason_codes=reason_codes,
            commit=False,
        )
        if commit:
            self._conn.commit()
        saved = self.get_current_score_history(txn_id)
        assert saved is not None
        return saved

    def list_device_logs(
        self,
        *,
        device_id: str | None = None,
        customer_id: str | None = None,
        txn_id: str | None = None,
    ) -> list[StoredDeviceLog]:
        clauses: list[str] = []
        params: list[object] = []
        if device_id:
            clauses.append("device_id = ?")
            params.append(device_id)
        if customer_id:
            clauses.append("customer_id = ?")
            params.append(customer_id)
        if txn_id:
            clauses.append("txn_id = ?")
            params.append(txn_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM device_logs {where} ORDER BY ts ASC, id ASC",
            params,
        ).fetchall()
        return [
            StoredDeviceLog(
                ts=str(row["ts"]),
                device_id=str(row["device_id"]),
                fingerprint=str(row["fingerprint"]),
                ip_token=str(row["ip_token"]),
                subnet_token=str(row["subnet_token"]),
                event=str(row["event"]),
                customer_id=str(row["customer_id"]),
                txn_id=str(row["txn_id"]),
            )
            for row in rows
        ]

    def list_chargebacks(self, *, status: str | None = None) -> list[StoredChargeback]:
        if status:
            rows = self._conn.execute(
                "SELECT * FROM chargebacks WHERE status = ? ORDER BY received_at DESC",
                (status,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM chargebacks ORDER BY received_at DESC"
            ).fetchall()
        return [row_to_chargeback(row) for row in rows]

    def get_chargeback(self, dispute_id: str) -> StoredChargeback | None:
        row = self._conn.execute(
            "SELECT * FROM chargebacks WHERE dispute_id = ?",
            (dispute_id,),
        ).fetchone()
        return row_to_chargeback(row) if row else None

    def update_chargeback_status(
        self,
        dispute_id: str,
        *,
        status: str,
        outcome: str = "",
        commit: bool = True,
    ) -> None:
        self._conn.execute(
            "UPDATE chargebacks SET status = ?, outcome = ? WHERE dispute_id = ?",
            (status, outcome, dispute_id),
        )
        if commit:
            self._conn.commit()

    def list_merchant_profiles(self) -> list[MerchantProfile]:
        rows = self._conn.execute(
            "SELECT * FROM merchant_profiles ORDER BY merchant_id ASC"
        ).fetchall()
        return [
            MerchantProfile(
                merchant_id=str(row["merchant_id"]),
                display_name=str(row["display_name"]),
                category=str(row["category"]),
                risk_tier=row["risk_tier"],
                chargeback_rate_pct=float(row["chargeback_rate_pct"]),
                payout_hold_active=bool(row["payout_hold_active"]),
                notes=str(row["notes"]),
                updated_at=str(row["updated_at"]),
            )
            for row in rows
        ]

    def get_merchant_profile(self, merchant_id: str) -> MerchantProfile | None:
        row = self._conn.execute(
            "SELECT * FROM merchant_profiles WHERE merchant_id = ?",
            (merchant_id,),
        ).fetchone()
        if not row:
            return None
        return MerchantProfile(
            merchant_id=str(row["merchant_id"]),
            display_name=str(row["display_name"]),
            category=str(row["category"]),
            risk_tier=row["risk_tier"],
            chargeback_rate_pct=float(row["chargeback_rate_pct"]),
            payout_hold_active=bool(row["payout_hold_active"]),
            notes=str(row["notes"]),
            updated_at=str(row["updated_at"]),
        )

    def update_merchant_payout_hold(
        self,
        merchant_id: str,
        *,
        payout_hold_active: bool,
        notes: str | None = None,
        updated_at: str | None = None,
        commit: bool = True,
    ) -> MerchantProfile | None:
        now = updated_at or utc_now_iso()
        if notes is not None:
            self._conn.execute(
                """
                UPDATE merchant_profiles
                SET payout_hold_active = ?, notes = ?, updated_at = ?
                WHERE merchant_id = ?
                """,
                (int(payout_hold_active), notes, now, merchant_id),
            )
        else:
            self._conn.execute(
                """
                UPDATE merchant_profiles
                SET payout_hold_active = ?, updated_at = ?
                WHERE merchant_id = ?
                """,
                (int(payout_hold_active), now, merchant_id),
            )
        if commit:
            self._conn.commit()
        return self.get_merchant_profile(merchant_id)
