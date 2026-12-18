"""NetworkX entity display graph, structural ring detection, and lifecycle reconciliation.

Never reads ground-truth labels (gt_fraud, gt_ring_id) or ground-truth-seeded cases.
"""

import hashlib
from collections import defaultdict

import networkx as nx

from app.scoring.features import parse_utc_timestamp
from app.scoring.models import (
    DetectedRing,
    GraphEdge,
    GraphNode,
    ReconciliationDecision,
    RingGraphExport,
    TransactionScoreResult,
)
from app.store.models import (
    CaseEntity,
    CaseRelationship,
    RingRegistryRecord,
    StoredChargeback,
    StoredDeviceLog,
    StoredTransaction,
)


def _node_key(entity_type: str, entity_id: str) -> str:
    return f"{entity_type}:{entity_id}"


def _ring_hubs_for_ring(ring: DetectedRing) -> list[str]:
    hubs = (
        [f"device:{d}" for d in ring.shared_devices]
        + [f"subnet:{s}" for s in ring.shared_subnets]
        + list(ring.shared_instruments)
    )
    return sorted(set(hubs))


def compute_ring_fingerprint(shared_hubs: list[str]) -> str:
    """Compute deterministic structural fingerprint from sorted shared hubs."""
    canonical = "|".join(sorted(set(shared_hubs)))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8].upper()
    return f"RING-{digest}"


def build_display_graph(
    transactions: list[StoredTransaction],
    device_logs: list[StoredDeviceLog],
    chargebacks: list[StoredChargeback],
) -> nx.MultiGraph:
    """Build full entity display graph including login-only events and all observed links."""
    graph = nx.MultiGraph()

    def ensure_node(entity_type: str, entity_id: str, label: str = "") -> str:
        nid = _node_key(entity_type, entity_id)
        if nid not in graph:
            graph.add_node(
                nid,
                entity_type=entity_type,
                entity_id=entity_id,
                label=label or entity_id,
            )
        return nid

    def add_link(
        src_type: str,
        src_id: str,
        relation: str,
        dst_type: str,
        dst_id: str,
        evidence: str,
        src_label: str = "",
        dst_label: str = "",
    ) -> None:
        if not src_id or not dst_id:
            return
        u = ensure_node(src_type, src_id, src_label)
        v = ensure_node(dst_type, dst_id, dst_label)
        # Avoid duplicate identical (u, v, relation, evidence) edges
        for _, _, data in graph.edges(u, data=True):
            if (
                data.get("dst_id") == v
                and data.get("src_id") == u
                and data.get("relation") == relation
                and data.get("evidence") == evidence
            ):
                return
        graph.add_edge(
            u,
            v,
            src_id=u,
            dst_id=v,
            src_type=src_type,
            src_entity_id=src_id,
            relation=relation,
            dst_type=dst_type,
            dst_entity_id=dst_id,
            weight=1.0,
            evidence=evidence,
        )

    for txn in transactions:
        add_link(
            "customer",
            txn.customer_id,
            "USED_DEVICE",
            "device",
            txn.device_id,
            txn.txn_id,
            src_label=txn.customer_token,
        )
        add_link(
            "device",
            txn.device_id,
            "CONNECTED_FROM",
            "ip",
            txn.ip_token,
            txn.txn_id,
        )
        add_link(
            "ip",
            txn.ip_token,
            "IN_SUBNET",
            "subnet",
            txn.subnet_token,
            txn.txn_id,
        )
        add_link(
            "customer",
            txn.customer_id,
            "PAID_MERCHANT",
            "merchant",
            txn.merchant_id,
            txn.txn_id,
            src_label=txn.customer_token,
        )
        if txn.card_token:
            add_link(
                "customer",
                txn.customer_id,
                "USED_CARD",
                "card",
                txn.card_token,
                txn.txn_id,
                src_label=txn.customer_token,
                dst_label=f"BIN {txn.bin}..{txn.last4}" if txn.bin else txn.card_token,
            )
        elif txn.payment_token and txn.payment_method in {"upi", "wallet"}:
            add_link(
                "customer",
                txn.customer_id,
                "USED_PAYMENT",
                txn.payment_method,
                txn.payment_token,
                txn.txn_id,
                src_label=txn.customer_token,
            )

    for log in device_logs:
        ev_label = log.txn_id or f"{log.event}@{log.ts}"
        rel = "USED_DEVICE" if log.txn_id else "LOGGED_IN_ON"
        add_link("customer", log.customer_id, rel, "device", log.device_id, ev_label)
        add_link("device", log.device_id, "CONNECTED_FROM", "ip", log.ip_token, ev_label)
        add_link("ip", log.ip_token, "IN_SUBNET", "subnet", log.subnet_token, ev_label)

    for cb in chargebacks:
        cb_label = f"{cb.reason_code} ({cb.amount_inr} {cb.currency})"
        if cb.card_token:
            add_link(
                "dispute",
                cb.dispute_id,
                "DISPUTES_CARD",
                "card",
                cb.card_token,
                cb.txn_id,
                src_label=cb_label,
            )
        else:
            ensure_node("dispute", cb.dispute_id, cb_label)

    return graph


def detect_rings(
    transactions: list[StoredTransaction],
    *,
    chargebacks: list[StoredChargeback] | None = None,
    score_results: dict[str, TransactionScoreResult] | None = None,
) -> list[DetectedRing]:
    """Detect structural fraud rings over qualifying shared transaction hubs.

    - Connects transactions ONLY via shared device, subnet, or payment-instrument hubs
      used by >= 2 distinct customers across transactions.
    - Shared merchants and login-only events never form ring links.
    - Never reads gt_fraud or gt_ring_id.
    """
    if not transactions:
        return []

    device_customers: dict[str, set[str]] = defaultdict(set)
    subnet_customers: dict[str, set[str]] = defaultdict(set)
    instrument_customers: dict[str, set[str]] = defaultdict(set)

    for txn in transactions:
        if txn.device_id:
            device_customers[txn.device_id].add(txn.customer_id)
        if txn.subnet_token:
            subnet_customers[txn.subnet_token].add(txn.customer_id)
        if txn.card_token:
            instrument_customers[_node_key("card", txn.card_token)].add(txn.customer_id)
        elif txn.payment_token and txn.payment_method in {"upi", "wallet"}:
            instrument_customers[_node_key(txn.payment_method, txn.payment_token)].add(
                txn.customer_id
            )

    shared_devices = {d for d, custs in device_customers.items() if len(custs) >= 2}
    shared_subnets = {s for s, custs in subnet_customers.items() if len(custs) >= 2}
    shared_instruments = {inst for inst, custs in instrument_customers.items() if len(custs) >= 2}

    ring_graph = nx.Graph()
    txns_by_id: dict[str, StoredTransaction] = {}
    for txn in transactions:
        txns_by_id[txn.txn_id] = txn
        txn_node = _node_key("txn", txn.txn_id)
        ring_graph.add_node(txn_node, kind="txn", txn_id=txn.txn_id)

        if txn.device_id in shared_devices:
            hub = _node_key("device", txn.device_id)
            ring_graph.add_node(hub, kind="hub", hub_type="device", hub_id=txn.device_id)
            ring_graph.add_edge(txn_node, hub)

        if txn.subnet_token in shared_subnets:
            hub = _node_key("subnet", txn.subnet_token)
            ring_graph.add_node(hub, kind="hub", hub_type="subnet", hub_id=txn.subnet_token)
            ring_graph.add_edge(txn_node, hub)

        inst_key = ""
        if txn.card_token:
            inst_key = _node_key("card", txn.card_token)
        elif txn.payment_token and txn.payment_method in {"upi", "wallet"}:
            inst_key = _node_key(txn.payment_method, txn.payment_token)
        if inst_key and inst_key in shared_instruments:
            ring_graph.add_node(inst_key, kind="hub", hub_type="instrument", hub_id=inst_key)
            ring_graph.add_edge(txn_node, inst_key)

    cbs_by_txn: dict[str, list[StoredChargeback]] = defaultdict(list)
    for cb in chargebacks or []:
        cbs_by_txn[cb.txn_id].append(cb)

    rings: list[DetectedRing] = []
    for component in nx.connected_components(ring_graph):
        comp_txns = [
            txns_by_id[ring_graph.nodes[n]["txn_id"]]
            for n in component
            if ring_graph.nodes[n].get("kind") == "txn"
        ]
        if len(comp_txns) < 2:
            continue
        customers = sorted({t.customer_id for t in comp_txns})
        if len(customers) < 2:
            continue

        comp_txns.sort(key=lambda t: (parse_utc_timestamp(t.timestamp_utc), t.txn_id))
        txn_ids = [t.txn_id for t in comp_txns]
        anchor_txn_id = txn_ids[0]

        comp_hubs = sorted(n for n in component if ring_graph.nodes[n].get("kind") == "hub")
        if not comp_hubs:
            continue

        ring_fp = compute_ring_fingerprint(comp_hubs)
        comp_devices = sorted(
            {ring_graph.nodes[n]["hub_id"] for n in comp_hubs if ring_graph.nodes[n]["hub_type"] == "device"}
        )
        comp_subnets = sorted(
            {ring_graph.nodes[n]["hub_id"] for n in comp_hubs if ring_graph.nodes[n]["hub_type"] == "subnet"}
        )
        comp_instruments = sorted(
            {n for n in comp_hubs if ring_graph.nodes[n]["hub_type"] == "instrument"}
        )
        comp_merchants = sorted({t.merchant_id for t in comp_txns if t.merchant_id})

        bin_counts: dict[str, set[str]] = defaultdict(set)
        for t in comp_txns:
            if t.bin:
                bin_counts[t.bin].add(t.card_token or t.customer_id)
        shared_bins = sorted(b for b, cards in bin_counts.items() if len(cards) >= 2)

        dispute_ids = sorted(
            {cb.dispute_id for tid in txn_ids for cb in cbs_by_txn.get(tid, [])}
        )

        # Structural ring risk score: derived from member scores and hub sharing (no amount/GT).
        member_scores: list[float] = []
        reason_set: set[str] = set()
        for tid in txn_ids:
            if score_results and tid in score_results:
                member_scores.append(score_results[tid].fraud_score)
                reason_set.update(score_results[tid].reason_codes)
            elif txns_by_id[tid].fraud_score is not None:
                member_scores.append(float(txns_by_id[tid].fraud_score or 0.0))
                reason_set.update(txns_by_id[tid].reason_codes)

        max_txn_score = max(member_scores) if member_scores else 0.0
        hub_bonus = 0.72 + 0.06 * min(len(comp_hubs), 4)
        ring_risk_score = round(min(1.0, max(max_txn_score, hub_bonus)), 4)

        summary = (
            f"{ring_fp} links {len(txn_ids)} transactions ({', '.join(txn_ids)}) "
            f"across {len(customers)} customers and merchants {', '.join(comp_merchants)} "
            f"via shared hubs ({', '.join(comp_devices + comp_subnets + comp_instruments)})."
        )
        if dispute_ids:
            summary += f" Linked dispute(s): {', '.join(dispute_ids)}."

        rings.append(
            DetectedRing(
                ring_id=ring_fp,
                ring_fingerprint=ring_fp,
                fingerprint_version=1,
                case_id="",
                anchor_txn_id=anchor_txn_id,
                lifecycle_status="active",
                transaction_ids=txn_ids,
                customer_ids=customers,
                merchant_ids=comp_merchants,
                shared_devices=comp_devices,
                shared_subnets=comp_subnets,
                shared_instruments=comp_instruments,
                shared_bins=shared_bins,
                dispute_ids=dispute_ids,
                ring_risk_score=ring_risk_score,
                reason_codes=sorted(reason_set),
                summary=summary,
            )
        )

    rings.sort(key=lambda r: (r.anchor_txn_id, r.ring_fingerprint))
    return rings


def _next_unique_case_id(base: str, used_ids: set[str]) -> str:
    if base not in used_ids:
        used_ids.add(base)
        return base
    idx = 2
    while f"{base}-{idx}" in used_ids:
        idx += 1
    candidate = f"{base}-{idx}"
    used_ids.add(candidate)
    return candidate


def reconcile_rings(
    candidates: list[DetectedRing],
    existing_cases: list[RingRegistryRecord],
    *,
    now_iso: str,
) -> tuple[list[DetectedRing], list[ReconciliationDecision]]:
    """Reconcile detected ring candidates with existing operational ring cases.

    Handles: created, unchanged, growth, unambiguous merge, split, and ambiguous review.
    Never reads or matches ground-truth-seeded cases.
    """
    active_existing = [e for e in existing_cases if e.lifecycle_status != "merged"]
    used_case_ids = {e.case_id for e in existing_cases}

    cand_matches: dict[int, list[RingRegistryRecord]] = defaultdict(list)
    existing_matches: dict[str, list[int]] = defaultdict(list)

    for idx, cand in enumerate(candidates):
        cand_txns = set(cand.transaction_ids)
        cand_hubs = set(_ring_hubs_for_ring(cand))
        for ex in active_existing:
            ex_txns = set(ex.member_txns)
            ex_hubs = set(ex.shared_hubs)
            overlap = ex_txns & cand_txns
            if not overlap:
                continue
            if len(overlap) >= 2 or bool(ex_hubs & cand_hubs) or len(ex_txns) == 1 or not ex_hubs:
                cand_matches[idx].append(ex)
                existing_matches[ex.case_id].append(idx)

    # Pre-assign split groups (1 existing case -> multiple candidates).
    split_assignments: dict[int, tuple[RingRegistryRecord, bool]] = {}
    for ex in active_existing:
        matched_cands = existing_matches.get(ex.case_id, [])
        if len(matched_cands) <= 1:
            continue
        # Only treat as a clean split if each matched candidate doesn't also match other existing cases.
        if all(len(cand_matches[c_idx]) == 1 for c_idx in matched_cands):
            # Pick the candidate containing ex.anchor_txn_id, else largest overlap / earliest anchor.
            ex_txns = set(ex.member_txns)
            anchor_idx = next(
                (c_idx for c_idx in matched_cands if ex.anchor_txn_id in candidates[c_idx].transaction_ids),
                None,
            )
            if anchor_idx is None:
                anchor_idx = max(
                    matched_cands,
                    key=lambda c_idx: (
                        len(ex_txns & set(candidates[c_idx].transaction_ids)),
                        candidates[c_idx].anchor_txn_id,
                    ),
                )
            for c_idx in matched_cands:
                split_assignments[c_idx] = (ex, c_idx == anchor_idx)

    reconciled_rings: list[DetectedRing] = []
    decisions: list[ReconciliationDecision] = []

    for idx, cand in enumerate(candidates):
        if idx in split_assignments:
            parent_ex, is_anchor = split_assignments[idx]
            if is_anchor:
                updated = cand.model_copy(
                    update={
                        "case_id": parent_ex.case_id,
                        "ring_id": parent_ex.ring_id,
                        "fingerprint_version": parent_ex.fingerprint_version + 1,
                        "lifecycle_status": "active",
                    }
                )
                reconciled_rings.append(updated)
                decisions.append(
                    ReconciliationDecision(
                        action="split",
                        case_id=parent_ex.case_id,
                        ring=updated,
                        related_case_ids=[parent_ex.case_id],
                        detail=(
                            f"Case {parent_ex.case_id} split; anchor transaction "
                            f"{parent_ex.anchor_txn_id} retained canonical case ID."
                        ),
                    )
                )
            else:
                new_case_id = _next_unique_case_id(f"CASE-{cand.ring_fingerprint}", used_case_ids)
                updated = cand.model_copy(
                    update={
                        "case_id": new_case_id,
                        "ring_id": cand.ring_fingerprint,
                        "fingerprint_version": 1,
                        "lifecycle_status": "active",
                    }
                )
                reconciled_rings.append(updated)
                decisions.append(
                    ReconciliationDecision(
                        action="split",
                        case_id=new_case_id,
                        ring=updated,
                        related_case_ids=[parent_ex.case_id],
                        detail=(
                            f"Split component from {parent_ex.case_id} assigned new persistent "
                            f"case ID {new_case_id}."
                        ),
                    )
                )
            continue

        matched_ex = cand_matches.get(idx, [])
        if not matched_ex:
            new_case_id = _next_unique_case_id(f"CASE-{cand.ring_fingerprint}", used_case_ids)
            updated = cand.model_copy(
                update={
                    "case_id": new_case_id,
                    "ring_id": cand.ring_fingerprint,
                    "fingerprint_version": 1,
                    "lifecycle_status": "active",
                }
            )
            reconciled_rings.append(updated)
            decisions.append(
                ReconciliationDecision(
                    action="created",
                    case_id=new_case_id,
                    ring=updated,
                    detail=f"Created new persistent ring case {new_case_id} ({cand.ring_fingerprint}).",
                )
            )
            continue

        if len(matched_ex) == 1:
            ex = matched_ex[0]
            same_members = set(cand.transaction_ids) == set(ex.member_txns)
            same_fp = cand.ring_fingerprint == ex.ring_fingerprint
            if same_members and same_fp and ex.lifecycle_status == "active":
                updated = cand.model_copy(
                    update={
                        "case_id": ex.case_id,
                        "ring_id": ex.ring_id,
                        "fingerprint_version": ex.fingerprint_version,
                        "lifecycle_status": "active",
                    }
                )
                reconciled_rings.append(updated)
                decisions.append(
                    ReconciliationDecision(
                        action="unchanged",
                        case_id=ex.case_id,
                        ring=updated,
                        related_case_ids=[ex.case_id],
                        detail=f"Ring case {ex.case_id} unchanged.",
                    )
                )
            else:
                next_ver = ex.fingerprint_version + 1
                updated = cand.model_copy(
                    update={
                        "case_id": ex.case_id,
                        "ring_id": ex.ring_id,
                        "fingerprint_version": next_ver,
                        "lifecycle_status": "active",
                    }
                )
                reconciled_rings.append(updated)
                decisions.append(
                    ReconciliationDecision(
                        action="growth",
                        case_id=ex.case_id,
                        ring=updated,
                        related_case_ids=[ex.case_id],
                        detail=(
                            f"Ring case {ex.case_id} grew to {len(cand.transaction_ids)} transactions "
                            f"(fingerprint v{next_ver}: {cand.ring_fingerprint})."
                        ),
                    )
                )
            continue

        # Multiple existing cases matched this single candidate: merge only if unambiguous.
        cand_txns = set(cand.transaction_ids)
        all_subsumed = all(set(ex.member_txns).issubset(cand_txns) for ex in matched_ex)
        exclusive_to_cand = all(len(existing_matches[ex.case_id]) == 1 for ex in matched_ex)
        if all_subsumed and exclusive_to_cand:
            canonical = min(
                matched_ex,
                key=lambda e: (e.created_at, e.anchor_txn_id, e.case_id),
            )
            merged_from = sorted(e.case_id for e in matched_ex if e.case_id != canonical.case_id)
            next_ver = canonical.fingerprint_version + 1
            updated = cand.model_copy(
                update={
                    "case_id": canonical.case_id,
                    "ring_id": canonical.ring_id,
                    "fingerprint_version": next_ver,
                    "lifecycle_status": "active",
                }
            )
            reconciled_rings.append(updated)
            decisions.append(
                ReconciliationDecision(
                    action="merged",
                    case_id=canonical.case_id,
                    ring=updated,
                    related_case_ids=[canonical.case_id, *merged_from],
                    merged_from_case_ids=merged_from,
                    detail=(
                        f"Merged {', '.join(merged_from)} into canonical case {canonical.case_id} "
                        f"({now_iso})."
                    ),
                )
            )
        else:
            # Ambiguous reconciliation: preserve existing cases untouched and flag for review.
            review_case_id = f"CASE-REVIEW-{cand.ring_fingerprint}"
            used_case_ids.add(review_case_id)
            related_ids = sorted(e.case_id for e in matched_ex)
            updated = cand.model_copy(
                update={
                    "case_id": review_case_id,
                    "ring_id": cand.ring_fingerprint,
                    "fingerprint_version": 1,
                    "lifecycle_status": "ambiguous_review",
                }
            )
            reconciled_rings.append(updated)
            decisions.append(
                ReconciliationDecision(
                    action="ambiguous_reconciliation",
                    case_id=review_case_id,
                    ring=updated,
                    related_case_ids=related_ids,
                    detail=(
                        f"Ambiguous overlap between candidate {cand.ring_fingerprint} and "
                        f"existing cases {', '.join(related_ids)}; flagged for analyst review."
                    ),
                )
            )

    return reconciled_rings, decisions


def build_case_graph_records(
    ring: DetectedRing,
    *,
    transactions: list[StoredTransaction],
    chargebacks: list[StoredChargeback],
) -> tuple[list[tuple[str, str]], list[CaseEntity], list[CaseRelationship]]:
    """Convert a DetectedRing into normalized CaseEntity & CaseRelationship rows."""
    cid = ring.case_id or f"CASE-{ring.ring_fingerprint}"
    ring_txn_ids = set(ring.transaction_ids)
    ring_txns = [t for t in transactions if t.txn_id in ring_txn_ids]
    ring_cbs = [cb for cb in chargebacks if cb.txn_id in ring_txn_ids]
    disputed_txns = {cb.txn_id for cb in ring_cbs}

    txns_with_roles = [
        (t.txn_id, "disputed_txn" if t.txn_id in disputed_txns else "ring_member")
        for t in sorted(ring_txns, key=lambda x: (parse_utc_timestamp(x.timestamp_utc), x.txn_id))
    ]

    entity_map: dict[tuple[str, str], CaseEntity] = {}
    rel_map: dict[tuple[str, str, str, str, str], CaseRelationship] = {}

    def add_ent(etype: str, eid: str, label: str = "", risk_flag: bool = True) -> None:
        if not eid:
            return
        entity_map.setdefault(
            (etype, eid),
            CaseEntity(
                case_id=cid,
                entity_type=etype,  # type: ignore[arg-type]
                entity_id=eid,
                label=label or eid,
                risk_flag=risk_flag,
            ),
        )

    def add_rel(
        src_type: str,
        src_id: str,
        relation: str,
        dst_type: str,
        dst_id: str,
        evidence: str,
    ) -> None:
        if not src_id or not dst_id:
            return
        key = (src_type, src_id, relation, dst_type, dst_id)
        rel_map.setdefault(
            key,
            CaseRelationship(
                case_id=cid,
                src_type=src_type,
                src_id=src_id,
                relation=relation,
                dst_type=dst_type,
                dst_id=dst_id,
                weight=1.0,
                evidence=evidence,
            ),
        )

    for txn in ring_txns:
        add_ent("customer", txn.customer_id, txn.customer_token)
        add_ent("merchant", txn.merchant_id, txn.merchant_id)
        add_ent("device", txn.device_id, txn.device_id)
        add_ent("ip", txn.ip_token, txn.ip_token)
        add_ent("subnet", txn.subnet_token, txn.subnet_token)

        add_rel("customer", txn.customer_id, "USED_DEVICE", "device", txn.device_id, txn.txn_id)
        add_rel("device", txn.device_id, "CONNECTED_FROM", "ip", txn.ip_token, txn.txn_id)
        add_rel("ip", txn.ip_token, "IN_SUBNET", "subnet", txn.subnet_token, txn.txn_id)
        add_rel("customer", txn.customer_id, "PAID_MERCHANT", "merchant", txn.merchant_id, txn.txn_id)

        if txn.card_token:
            add_ent("card", txn.card_token, f"BIN {txn.bin}..{txn.last4}" if txn.bin else txn.card_token)
            add_rel("customer", txn.customer_id, "USED_CARD", "card", txn.card_token, txn.txn_id)
        elif txn.payment_token and txn.payment_method in {"upi", "wallet"}:
            add_ent(txn.payment_method, txn.payment_token, txn.payment_token)
            add_rel(
                "customer",
                txn.customer_id,
                "USED_PAYMENT",
                txn.payment_method,
                txn.payment_token,
                txn.txn_id,
            )

    for cb in ring_cbs:
        add_ent("dispute", cb.dispute_id, f"{cb.reason_code} ({cb.amount_inr} {cb.currency})")
        if cb.card_token:
            add_rel("dispute", cb.dispute_id, "DISPUTES_CARD", "card", cb.card_token, cb.txn_id)

    return txns_with_roles, list(entity_map.values()), list(rel_map.values())


def export_ring_graph(
    transactions: list[StoredTransaction],
    device_logs: list[StoredDeviceLog],
    chargebacks: list[StoredChargeback],
    rings: list[DetectedRing],
    *,
    case_id: str | None = None,
) -> RingGraphExport:
    """Export display graph, detected rings, and non-ring entities (or a single case subgraph)."""
    if case_id is not None:
        matched_rings = [r for r in rings if r.case_id == case_id]
        if not matched_rings:
            return RingGraphExport(nodes=[], edges=[], rings=[], non_ring_entities=[])
        ring = matched_rings[0]
        _, entities, rels = build_case_graph_records(
            ring,
            transactions=transactions,
            chargebacks=chargebacks,
        )
        degree_counts: dict[str, int] = defaultdict(int)
        edges: list[GraphEdge] = []
        for rel in rels:
            u = _node_key(rel.src_type, rel.src_id)
            v = _node_key(rel.dst_type, rel.dst_id)
            degree_counts[u] += 1
            degree_counts[v] += 1
            edges.append(
                GraphEdge(
                    src_id=u,
                    dst_id=v,
                    src_type=rel.src_type,
                    src_entity_id=rel.src_id,
                    relation=rel.relation,
                    dst_type=rel.dst_type,
                    dst_entity_id=rel.dst_id,
                    weight=rel.weight,
                    evidence=rel.evidence,
                    ring_id=ring.ring_id,
                )
            )
        nodes = [
            GraphNode(
                node_id=_node_key(ent.entity_type, ent.entity_id),
                entity_type=ent.entity_type,
                entity_id=ent.entity_id,
                label=ent.label,
                risk_flag=ent.risk_flag,
                ring_id=ring.ring_id,
                case_id=ring.case_id,
                degree=degree_counts.get(_node_key(ent.entity_type, ent.entity_id), 0),
            )
            for ent in entities
        ]
        return RingGraphExport(nodes=nodes, edges=edges, rings=matched_rings, non_ring_entities=[])

    display_graph = build_display_graph(transactions, device_logs, chargebacks)

    # Track ring membership strictly via each ring's qualifying transaction entities.
    node_ring_meta: dict[str, tuple[str, str]] = {}
    for ring in rings:
        _, entities, _ = build_case_graph_records(
            ring,
            transactions=transactions,
            chargebacks=chargebacks,
        )
        for ent in entities:
            nid = _node_key(ent.entity_type, ent.entity_id)
            node_ring_meta.setdefault(nid, (ring.ring_id, ring.case_id))

    nodes: list[GraphNode] = []
    non_ring_entities: list[GraphNode] = []
    for nid in sorted(display_graph.nodes()):
        attrs = display_graph.nodes[nid]
        ring_id, cid = node_ring_meta.get(nid, ("", ""))
        gnode = GraphNode(
            node_id=nid,
            entity_type=attrs["entity_type"],
            entity_id=attrs["entity_id"],
            label=str(attrs.get("label", "")),
            risk_flag=bool(ring_id),
            ring_id=ring_id,
            case_id=cid,
            degree=int(display_graph.degree(nid)),
        )
        nodes.append(gnode)
        if not ring_id:
            non_ring_entities.append(gnode)

    edges: list[GraphEdge] = []
    for _, _, data in display_graph.edges(data=True):
        u = str(data["src_id"])
        v = str(data["dst_id"])
        u_ring = node_ring_meta.get(u, ("", ""))[0]
        v_ring = node_ring_meta.get(v, ("", ""))[0]
        edge_ring = u_ring if (u_ring and u_ring == v_ring) else ""
        edges.append(
            GraphEdge(
                src_id=u,
                dst_id=v,
                src_type=str(data["src_type"]),
                src_entity_id=str(data["src_entity_id"]),
                relation=str(data["relation"]),
                dst_type=str(data["dst_type"]),
                dst_entity_id=str(data["dst_entity_id"]),
                weight=float(data.get("weight", 1.0)),
                evidence=str(data.get("evidence", "")),
                ring_id=edge_ring,
            )
        )

    return RingGraphExport(
        nodes=nodes,
        edges=edges,
        rings=rings,
        non_ring_entities=non_ring_entities,
    )
