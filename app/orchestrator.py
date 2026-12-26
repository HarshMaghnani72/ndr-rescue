"""Orchestrator: NDR intake (poll + webhook), conversation creation, reminders, hand-offs, outbox retries."""
from __future__ import annotations

import asyncio
import logging
import time

from .agent import Agent
from .channels import TwilioChannel
from .clock import IST
from .pii import tenant_id_for, tenant_phone_hash
from .store import Store
from .tms import TMSPool, TMSUnavailable, create_sandbox_tenant
from .writeback import WriteBack
from datetime import datetime

log = logging.getLogger("orchestrator")


def _parse_ts(v) -> float | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class Orchestrator:
    def __init__(self, settings, store: Store, pool: TMSPool, agent: Agent, wb: WriteBack,
                 channels: TwilioChannel | None = None):
        self.s, self.store, self.pool, self.agent, self.wb = settings, store, pool, agent, wb
        self.channels = channels
        self.default_key = settings.tms_api_key
        self._tasks: list[asyncio.Task] = []
        self.poll_failures = 0

    # ---------------------------------------------------------------- conversation creation
    def start_conversation(self, ndr: dict, tms_key: str, channel: str = "web") -> dict | None:
        tenant = tenant_id_for(tms_key)
        existing = self.store.conversation_for_ndr(tenant, ndr.get("ndr_id", "")) if ndr.get("ndr_id") else None
        if existing:
            return existing
        cust = ndr.get("customer") or {}
        addr = ndr.get("address") or {}
        items = ndr.get("items") or [{}]
        lang = cust.get("preferred_language")
        lang = {"en": "en", "hi": "hi", "ta": "ta", "hinglish": "hinglish"}.get(lang or "", None)
        phone = cust.get("phone") or ""
        opted = self.store.is_opted_out(tenant_phone_hash(self.s.hash_secret, tenant, phone))
        conv = self.store.create_conversation(
            awb=ndr["awb"], ndr_id=ndr.get("ndr_id"), brand=ndr.get("brand"), reason=ndr.get("reason_code"),
            customer_name=cust.get("name"), phone=phone, city=addr.get("city"), orig_line1=addr.get("line1"),
            orig_pincode=addr.get("pincode"), item=items[0].get("name"), cod_amount=ndr.get("cod_amount"),
            payment_mode=ndr.get("payment_mode"), language=lang or "en", tms_key=tms_key, tenant=tenant, channel=channel,
            ndr_attempted_at=_parse_ts(ndr.get("attempted_at")), status="opted_out" if opted else "open",
            state="closed" if opted else "awaiting_reply", slots={},
        )
        conv["preferred_language_known"] = lang is not None
        self.store.log(ndr["awb"], conv["id"], "ndr_received", {"reason": ndr.get("reason_code"), "attempt_no": ndr.get("attempt_no"),
                                                                 "courier_remark": ndr.get("courier_remark")})
        if opted:
            self.store.log(ndr["awb"], conv["id"], "skipped_opted_out", {})
            return conv
        self.agent.start(conv)
        return self.store.get_conversation(conv["id"])

    # ---------------------------------------------------------------- polling
    async def ensure_key(self) -> str:
        if not self.default_key and self.s.tms_auto_tenant:
            try:
                self.default_key = await create_sandbox_tenant(self.s.tms_base_url, "ndr-rescue", transport=self.pool.transport)
                log.info("created sandbox tenant")
            except TMSUnavailable:
                log.warning("could not create sandbox tenant yet")
        return self.default_key

    async def poll_once(self, limit: int | None = None) -> int:
        key = await self.ensure_key()
        if not key:
            return 0
        client, tenant, started, cap = self.pool.get(key), tenant_id_for(key), 0, limit or self.s.max_new_per_cycle
        fresh: list[dict] = []
        try:
            async for ndr in client.iter_ndrs("open"):
                if not self.store.seen(tenant, ndr["ndr_id"]):
                    fresh.append(ndr)
            self.poll_failures = 0
        except TMSUnavailable:
            self.poll_failures += 1
            log.warning("poll failed (%s consecutive); will back off", self.poll_failures)
            return 0
        fresh.sort(key=lambda n: n.get("attempted_at") or "", reverse=True)  # newest failures first: the 30-min clock
        for ndr in fresh[:cap]:
            if self.store.mark_seen(tenant, ndr["ndr_id"], ndr["awb"]):
                conv = self.start_conversation(ndr, key, channel="whatsapp" if self.channels and self.channels.whatsapp_enabled else "web")
                await self._deliver(conv)
                started += 1
        return started

    async def on_webhook(self, event: dict) -> bool:
        """ndr.created webhook. It drops events, so polling stays on; both paths dedupe on ndr_id."""
        ndr = event.get("data") or event.get("ndr") or event
        if not ndr.get("awb") or not ndr.get("ndr_id"):
            return False
        key = await self.ensure_key()
        if not key:
            log.warning("dropping webhook without a usable TMS key; polling will retry intake")
            return False
        if self.store.mark_seen(tenant_id_for(key), ndr["ndr_id"], ndr["awb"]):
            conv = self.start_conversation(ndr, key, channel="whatsapp" if self.channels and self.channels.whatsapp_enabled else "web")
            await self._deliver(conv)
            return True
        return False

    # ---------------------------------------------------------------- background loops
    async def tick(self) -> None:
        now = time.time()
        for c in self.store.due_for_reminder(now, self.s.reminder_after_s):
            await self.agent.on_silence(c["id"])
            await self._deliver(self.store.get_conversation(c["id"]))
        gap = max(self.s.handoff_after_s - self.s.reminder_after_s, 60)
        for c in self.store.due_for_handoff(now, gap):
            await self.agent.on_silence(c["id"])
            fresh = self.store.get_conversation(c["id"])
            if fresh and fresh.get("status") == "no_reply":
                await self._voice_once(fresh)
            await self._deliver(fresh)
        before = {w["idem_key"]: w["conv_id"] for w in self.store.pending_writebacks()}
        if before:
            await self.wb.retry_pending()
            for key, cid in before.items():
                w = self.store.get_writeback(key)
                if w and w["status"] != "pending":
                    await self.agent.finalize_after_retry(cid)

    async def _deliver(self, conv: dict | None) -> None:
        if not self.channels or not conv:
            return
        try:
            await self.channels.deliver_pending(conv)
        except Exception as exc:
            self.store.log(conv["awb"], conv["id"], "channel_delivery_failed", {"error": type(exc).__name__})

    async def _voice_once(self, conv: dict) -> None:
        if not self.channels or not self.channels.voice_enabled or conv.get("voice_call_attempted"):
            return
        self.store.update_conversation(conv["id"], voice_call_attempted=1)
        self.store.log(conv["awb"], conv["id"], "voice_call_requested", {})
        try:
            sid = await self.channels.place_voice_call(conv)
            self.store.update_conversation(conv["id"], voice_call_sid=sid)
            self.store.log(conv["awb"], conv["id"], "voice_call_ok", {})
        except Exception as exc:
            self.store.log(conv["awb"], conv["id"], "voice_call_failed", {"error": type(exc).__name__})

    async def _poll_loop(self) -> None:
        while True:
            try:
                await self.poll_once()
            except Exception:
                log.exception("poll loop error")
            await asyncio.sleep(min(300, self.s.poll_interval_s * (2 ** min(self.poll_failures, 3))))

    async def _tick_loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("tick error")
            await asyncio.sleep(min(self.s.writeback_retry_s, 30))

    def start(self) -> None:
        if self.s.poll_enabled:
            self._tasks.append(asyncio.create_task(self._poll_loop()))
        self._tasks.append(asyncio.create_task(self._tick_loop()))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
