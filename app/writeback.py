"""Idempotent write-back orchestration (M2 + M4).

Guarantees
* One logical outcome -> one deterministic Idempotency-Key -> at most one effect at the TMS.
* The key is persisted BEFORE the first network attempt, so a crash/restart between "sent" and
  "recorded" re-sends the SAME key (TMS dedupes) instead of minting a new one.
* "Lost response" (write applied, answer never arrived) is handled twice: retries reuse the key,
  and if retries are exhausted we read the shipment back and only trust positive evidence.
* Anything we can't confirm stays `pending` in the outbox and is retried in the background;
  ops see it on the console as "needs ops" instead of the customer being told something false.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any

from .store import Store
from .pii import mask_pin
from .tms import TMSClientError, TMSPool, TMSUnavailable

log = logging.getLogger("writeback")


def idem_key(conv_id: str, action: str, payload: dict) -> str:
    h = hashlib.sha1(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    return f"ndr-{conv_id}-{action}-{h}"


@dataclass
class WBResult:
    status: str            # ok | rejected | pending
    response: Any = None
    error: str | None = None
    replayed: bool = False


class WriteBack:
    def __init__(self, store: Store, pool: TMSPool):
        self.store, self.pool = store, pool
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    async def execute(self, conv: dict, action: str, payload: dict) -> WBResult:
        key = idem_key(conv["id"], action, payload)
        async with self._lock(key):
            row = self.store.upsert_writeback(key, conv["id"], conv["awb"], action, payload)
            if row["status"] == "done":
                return WBResult("ok", json.loads(row["response"] or "null"), replayed=True)
            if row["status"] == "rejected":
                return WBResult("rejected", error=row["last_error"], replayed=True)
            return await self._send(conv["id"], conv["awb"], conv["tms_key"], action, payload, key)

    async def _send(self, conv_id: str, awb: str, tms_key: str, action: str, payload: dict, key: str) -> WBResult:
        client = self.pool.get(tms_key)
        attempts = {"n": 0}

        def trace(ev: dict) -> None:
            attempts["n"] += 1
            if ev["attempt"] > 0 or str(ev["status"]).startswith(("4", "5")) or not str(ev["status"]).isdigit():
                self.store.log(awb, conv_id, "tms_retry", {"action": action, "attempt": ev["attempt"] + 1, "status": ev["status"], "key": key})

        self.store.log(awb, conv_id, "tms_write_attempt", {"action": action, "key": key, "payload": _safe_payload(action, payload)})
        try:
            resp = await self._call(client, awb, action, payload, key, trace)
        except TMSClientError as e:
            self.store.finish_writeback(key, "rejected", error=f"{e.status}: {e.body}", attempts_inc=attempts["n"])
            self.store.log(awb, conv_id, "tms_write_rejected", {"action": action, "status": e.status, "body": e.body})
            return WBResult("rejected", error=f"{e.status}: {e.body}")
        except TMSUnavailable as e:
            applied = await self._verify(client, awb, action, payload)
            if applied:
                self.store.finish_writeback(key, "done", response={"reconciled": True}, attempts_inc=attempts["n"])
                self.store.log(awb, conv_id, "tms_write_reconciled", {"action": action, "key": key})
                return WBResult("ok", {"reconciled": True})
            self.store.finish_writeback(key, "pending", error=str(e), attempts_inc=attempts["n"])
            self.store.log(awb, conv_id, "tms_write_pending", {"action": action, "error": str(e)})
            return WBResult("pending", error=str(e))
        self.store.finish_writeback(key, "done", response=resp, attempts_inc=attempts["n"])
        self.store.log(awb, conv_id, "tms_write_ok", {"action": action, "key": key, "attempts": attempts["n"]})
        return WBResult("ok", resp)

    async def _call(self, c, awb, action, p, key, trace):
        if action == "reattempt":
            return await c.reattempt(awb, p["date"], p["slot"], p.get("note", "Rescheduled via customer chat"), key, trace=trace)
        if action == "address_update":
            return await c.update_address(awb, p["line1"], p.get("landmark", ""), p["city"], p["pincode"], key, trace=trace)
        if action == "prepaid":
            return await c.set_prepaid(awb, key, trace=trace)
        if action == "rto":
            return await c.mark_rto(awb, p.get("reason", "customer_declined"), key, trace=trace)
        if action == "opt_out":
            return await c.opt_out(awb, key, trace=trace)
        raise ValueError(f"unknown action {action}")

    async def _verify(self, client, awb: str, action: str, p: dict) -> bool:
        """Positive-evidence-only reconciliation after an ambiguous failure."""
        try:
            s = await client.shipment(awb)
        except Exception:
            return False
        blob = json.dumps(s, ensure_ascii=False).lower()
        try:
            if action == "reattempt":
                r = s.get("reattempt") or {}
                return bool(r) and r.get("date") == p["date"] and r.get("slot") == p["slot"]
            if action == "address_update":
                a = s.get("address") or {}
                return a.get("pincode") == p["pincode"] and (a.get("line1") or "").lower() == p["line1"].lower()
            if action == "prepaid":
                return str(s.get("payment_mode", "")).lower() == "prepaid"
            if action == "opt_out":
                return bool(s.get("opted_out"))
        except Exception:
            return False
        return False

    async def retry_pending(self) -> int:
        n = 0
        for row in self.store.pending_writebacks():
            conv = self.store.get_conversation(row["conv_id"])
            if not conv:
                continue
            async with self._lock(row["idem_key"]):
                fresh = self.store.get_writeback(row["idem_key"])
                if not fresh or fresh["status"] != "pending":
                    continue
                res = await self._send(conv["id"], conv["awb"], conv["tms_key"], row["action"], json.loads(row["payload"]), row["idem_key"])
                if res.status != "pending":
                    n += 1
                    yield_ = {"conv": conv["id"], "action": row["action"], "status": res.status}
                    log.info("writeback retry resolved %s", yield_)
        return n


def _safe_payload(action: str, payload: dict) -> dict:
    """Timeline keeps what ops need, but never full phone numbers."""
    out = {k: v for k, v in payload.items() if k not in {"phone", "line1", "landmark"}}
    if payload.get("line1"):
        out["line1"] = "[ADDRESS]"
    if payload.get("landmark"):
        out["landmark"] = "[LANDMARK]"
    if payload.get("pincode"):
        out["pincode"] = mask_pin(str(payload["pincode"]))
    return out
