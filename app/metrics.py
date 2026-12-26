"""Console metrics: contacted, resolved, rescued %, time to resolve, and INR cost per rescued shipment (G1)."""
from __future__ import annotations

import statistics
from collections import defaultdict


def conv_cost(c: dict, s) -> float:
    out = c.get("msgs_out") or 0
    msgs = (s.cost_template_msg_inr if out else 0.0) + max(out - 1, 0) * s.cost_session_msg_inr
    llm = ((c.get("llm_in_tokens") or 0) * s.cost_llm_in_per_mtok_inr + (c.get("llm_out_tokens") or 0) * s.cost_llm_out_per_mtok_inr) / 1_000_000
    rw = ((c.get("rw_in_tokens") or 0) * s.cost_rw_in_per_mtok_inr + (c.get("rw_out_tokens") or 0) * s.cost_rw_out_per_mtok_inr) / 1_000_000
    return msgs + llm + rw


def _med(xs: list[float]) -> float | None:
    return round(statistics.median(xs), 1) if xs else None


def compute(convs: list[dict], s) -> dict:
    contacted = [c for c in convs if c.get("first_contact_at")]
    replied = [c for c in contacted if c.get("last_inbound_at")]
    rescued = [c for c in convs if c.get("rescued")]
    rto = [c for c in convs if c.get("status") == "rto"]
    resolved = rescued + rto
    ttr = [c["resolved_at"] - c["first_contact_at"] for c in resolved if c.get("resolved_at") and c.get("first_contact_at")]
    ttr_from_ndr = [c["resolved_at"] - c["ndr_attempted_at"] for c in resolved if c.get("resolved_at") and c.get("ndr_attempted_at")]
    sla = [c["first_contact_at"] - c["ndr_attempted_at"] for c in contacted if c.get("ndr_attempted_at")]
    cost_total = sum(conv_cost(c, s) for c in contacted)
    pct = lambda a, b: round(100.0 * a / b, 1) if b else 0.0

    def breakdown(key):
        g = defaultdict(lambda: {"contacted": 0, "rescued": 0, "rto": 0})
        for c in contacted:
            k = c.get(key) or "unknown"
            g[k]["contacted"] += 1
            g[k]["rescued"] += 1 if c.get("rescued") else 0
            g[k]["rto"] += 1 if c.get("status") == "rto" else 0
        return {k: {**v, "rescued_pct": pct(v["rescued"], v["contacted"])} for k, v in sorted(g.items())}

    return {
        "total_conversations": len(convs),
        "contacted": len(contacted),
        "replied": len(replied),
        "reply_rate_pct": pct(len(replied), len(contacted)),
        "resolved": len(resolved),
        "rescued": len(rescued),
        "rescued_pct": pct(len(rescued), len(contacted)),
        "rto_confirmed": len(rto),
        "opted_out": sum(1 for c in convs if c.get("status") == "opted_out"),
        "closed_abusive": sum(1 for c in convs if c.get("outcome") == "abuse_closed"),
        "no_reply_handed_to_ops": sum(1 for c in convs if c.get("status") == "no_reply"),
        "needs_ops": sum(1 for c in convs if c.get("needs_ops")),
        "in_progress": sum(1 for c in convs if c.get("status") == "open"),
        "human_mode": sum(1 for c in convs if c.get("mode") == "human"),
        "median_time_to_resolve_s": _med(ttr),
        "median_time_to_resolve_from_ndr_s": _med(ttr_from_ndr),
        "first_contact_within_30m_pct": pct(sum(1 for x in sla if x <= 1800), len(sla)),
        "cost_total_inr": round(cost_total, 2),
        "cost_per_rescued_inr": round(cost_total / len(rescued), 2) if rescued else None,
        "est_rto_cost_avoided_inr": round(len(rescued) * s.rto_cost_saved_inr, 2),
        "by_reason": breakdown("reason"),
        "by_language": breakdown("language"),
        "by_brand": breakdown("brand"),
    }
