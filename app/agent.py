"""Conversation agent (M3, M4, M6).

A small explicit state machine. The LLM (if enabled) can only *classify*; every customer-facing
sentence comes from audited templates, and every write goes through the idempotent outbox.

States:  awaiting_reply -> collecting -> confirming -> done
                  \\-> write_pending (TMS unreachable; retried in background)
Terminal statuses: rescued | rto | opted_out | closed | no_reply (re-openable) | needs_ops
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import timedelta

from . import i18n
from .brands import BrandConfig
from .clock import Clock
from .llm import LLMFallback
from .nlu import Addr, Analysis, analyse, has_house_number, parse_address, slot_check
from .pii import Masker, tenant_phone_hash
from .rewrite import Rewriter
from .store import Store
from .tms import TMSPool
from .writeback import WriteBack

log = logging.getLogger("agent")
RESCUE_ACTIONS = {"reattempt", "address_update", "prepaid"}


def first_name(name: str | None) -> str:
    return (name or "there").strip().split()[0] if name else "there"


class Agent:
    def __init__(self, store: Store, wb: WriteBack, pool: TMSPool, brands: BrandConfig, clock: Clock, settings,
                 llm: LLMFallback | None = None, rewriter: Rewriter | None = None):
        self.store, self.wb, self.pool, self.brands, self.clock, self.s, self.llm = store, wb, pool, brands, clock, settings, llm
        self.rewriter = rewriter
        self._locks: dict[str, asyncio.Lock] = {}
        self._queue: dict[str, list[dict]] = {}     # replies decided this turn, persisted (and polished) at flush
        self._last_in: dict[str, str] = {}

    # ------------------------------------------------------------------ plumbing
    def _lock(self, cid: str) -> asyncio.Lock:
        return self._locks.setdefault(cid, asyncio.Lock())

    def _lang(self, conv: dict) -> str:
        lang = conv.get("language") or "en"
        return lang if lang in self.brands.get(conv["brand"])["languages"] else "en"

    def _say(self, conv: dict, *texts: str, sender: str = "bot") -> list[str]:
        """Queue replies decided this turn. They are persisted (after optional polish) by _flush."""
        q = self._queue.setdefault(conv["id"], [])
        for tx in texts:
            q.append({"text": str(tx), "key": getattr(tx, "key", None), "sender": sender})
        return list(texts)

    def _persist(self, conv: dict, text: str, sender: str = "bot") -> str:
        now = time.time()
        self.store.add_message(conv["id"], "out", sender, text)
        self.store.log(conv["awb"], conv["id"], "message_out", {"sender": sender, "text": self._masked_log_text(conv, text)})
        upd = {"last_outbound_at": now, "msgs_out": (conv.get("msgs_out") or 0) + 1}
        if not conv.get("first_contact_at"):
            upd["first_contact_at"] = now
        conv.update(upd)
        self.store.update_conversation(conv["id"], **upd)
        return text

    @staticmethod
    def _masked_log_text(conv: dict, text: str) -> str:
        """Keep message bodies useful for debugging without retaining customer PII."""
        ad = (conv.get("slots") or {}).get("addr") or {}
        masker = Masker(
            names=[conv.get("customer_name") or ""],
            extra=[conv.get("phone") or "", conv.get("orig_line1") or "", conv.get("city") or "",
                   ad.get("line1") or "", ad.get("landmark") or "", ad.get("pincode") or ""],
        )
        return masker.mask(text)

    def _flush_sync(self, conv: dict) -> list[str]:
        return [self._persist(conv, i["text"], i["sender"]) for i in self._queue.pop(conv["id"], [])]

    async def _flush(self, conv: dict) -> list[str]:
        out: list[str] = []
        for i in self._queue.pop(conv["id"], []):
            text = i["text"]
            if i["sender"] == "bot":
                text = await self._polish(conv, text, i["key"])
            out.append(self._persist(conv, text, i["sender"]))
        return out

    async def _polish(self, conv: dict, text: str, key: str | None) -> str:
        rw = self.rewriter
        cfg = self.brands.get(conv["brand"])
        if not rw or not rw.eligible(key) or not cfg.get("llm_rewrite", True):
            return text
        ad = (conv.get("slots") or {}).get("addr") or {}
        known = {"NAME": first_name(conv.get("customer_name")), "BRAND": conv.get("brand") or "", "ITEM": conv.get("item") or "",
                 "CITY": conv.get("city") or "", "ADDR": ad.get("line1") or "", "LM": ad.get("landmark") or "",
                 "OLDADDR": conv.get("orig_line1") or ""}
        masker = Masker(names=[conv.get("customer_name") or ""], extra=[conv.get("orig_line1") or "", conv.get("city") or "", *ad.values()] if ad else [conv.get("orig_line1") or ""])
        res = await rw.rewrite(text, key, self._lang(conv), cfg["tone"], known, self._last_in.get(conv["id"], ""), masker)
        if res.tokens_in or res.tokens_out:
            self.store.add_rw_tokens(conv["id"], res.tokens_in, res.tokens_out)
        if res.used:
            self.store.log(conv["awb"], conv["id"], "rewrite_used", {"key": key, "template": res.template})
            return res.text
        if res.reason not in ("not_eligible",):
            self.store.log(conv["awb"], conv["id"], "rewrite_rejected", {"key": key, "reason": res.reason})
        return text

    def _set(self, conv: dict, **f) -> None:
        conv.update(f)
        self.store.update_conversation(conv["id"], **f)

    def _kw(self, conv: dict) -> dict:
        cod = conv.get("cod_amount")
        return {"name": first_name(conv.get("customer_name")), "brand": conv.get("brand") or "your",
                "item": conv.get("item") or "parcel", "cod": f"{cod:g}" if cod else "—"}

    # ------------------------------------------------------------------ opening message
    def start(self, conv: dict) -> list[str]:
        cfg = self.brands.get(conv["brand"])
        lang = self._lang(conv)
        text = i18n.greeting(conv["reason"], lang, tone=cfg["tone"], **self._kw(conv))
        if not conv.get("preferred_language_known", True):
            text += "\n(English / हिंदी / Hinglish / தமிழ் — reply in any.)"
        self.store.log(conv["awb"], conv["id"], "conversation_started", {"reason": conv["reason"], "language": lang, "tone": cfg["tone"]})
        self._say(conv, text)
        return self._flush_sync(conv)

    # ------------------------------------------------------------------ inbound
    async def on_customer_message(self, cid: str, text: str) -> list[str]:
        async with self._lock(cid):
            conv = self.store.get_conversation(cid)
            if conv is None:
                raise KeyError(cid)
            text = (text or "").strip()
            self._queue.pop(cid, None)
            if not text:
                await self._silence(conv)
            else:
                await self._handle(conv, text)
            return await self._flush(conv)

    async def _handle(self, conv: dict, text: str) -> list[str]:
        cid, awb = conv["id"], conv["awb"]
        today = self.clock.now().date()
        self._last_in[cid] = text
        self.store.add_message(cid, "in", "customer", text)
        self.store.log(awb, cid, "message_in", {"text": self._masked_log_text(conv, text)})
        self._set(conv, last_inbound_at=time.time())
        if conv["status"] in ("opted_out", "closed"):
            self.store.log(awb, cid, "ignored_after_close", {})
            return []
        if conv["mode"] == "human":
            return []
        an = analyse(text, today, conv.get("language"))
        if an.language and an.language != conv.get("language"):
            self._set(conv, language=an.language)
        lang = self._lang(conv)
        if conv["status"] == "no_reply":
            self._set(conv, status="open", needs_ops=0, ops_note=None)
            self.store.log(awb, cid, "customer_replied_late", {})
        if an.stop:
            return await self._opt_out(conv, lang)
        if an.abuse:
            return self._close_abuse(conv, lang)
        if conv["status"] in ("rescued", "rto"):
            if an.greet_only:
                return []
            self._set(conv, needs_ops=1, ops_note="Customer wrote after the outcome was recorded; no further automatic write-back.")
            return self._say(conv, i18n.t("already_done", lang))
        if conv["state"] == "write_pending":
            return self._say(conv, i18n.t("write_pending", lang))
        if conv["state"] == "confirming" and conv.get("pending"):
            return await self._confirming(conv, an, lang, text)
        return await self._collect(conv, an, lang, text)

    # ------------------------------------------------------------------ collecting
    async def _collect(self, conv: dict, an: Analysis, lang: str, text: str) -> list[str]:
        reason, slots = conv["reason"], conv["slots"]
        kw = self._kw(conv)
        q = i18n.question_for(reason, lang, **kw)
        if an.refuse:
            return await self._propose(conv, "rto", {}, lang)
        if an.promise:
            return self._say(conv, i18n.t("no_promise", lang))
        if an.prepaid:
            return await self._propose(conv, "prepaid", {}, lang)

        a = an.addr
        flow, awaiting = slots.get("flow"), slots.get("awaiting")
        addr_intent = bool(a.any and (a.pincode or a.bad_pincode or a.landmark
                                      or (reason == "ADDRESS_ISSUE" and a.line1 and not an.has_when)))
        addr_context = flow == "address" and awaiting is not None and not an.has_when
        if addr_intent or addr_context or (reason == "ADDRESS_ISSUE" and flow == "address" and a.any):
            return await self._address_flow(conv, a, lang, text)
        if an.has_when:
            if reason == "ADDRESS_ISSUE" and flow != "reattempt":
                slots.update(flow="address", awaiting=slots.get("awaiting") or "house")
                self._set(conv, slots=slots, state="collecting")
                return self._say(conv, i18n.t("ask_address", lang))
            return await self._reattempt_flow(conv, an, lang)
        if an.yes and not an.no:
            return await self._bare_yes(conv, lang)
        if an.no:
            self._set(conv, state="awaiting_reply", slots={})
            return self._say(conv, i18n.t("ask_what_instead", lang))
        if an.greet_only:
            return self._say(conv, q)
        # nothing matched: optional masked LLM classification, else redirect / clarify
        llm_res = await self._llm(conv, text)
        if llm_res:
            intent = llm_res.get("intent")
            if intent == "prepaid":
                return await self._propose(conv, "prepaid", {}, lang)
            if intent == "refuse":
                return await self._propose(conv, "rto", {}, lang)
            if intent == "promise_ask":
                return self._say(conv, i18n.t("no_promise", lang))
            if intent == "reschedule" and (llm_res.get("day_offset") is not None or llm_res.get("slot")):
                an.when.offset = llm_res.get("day_offset") if isinstance(llm_res.get("day_offset"), int) else None
                an.when.slot = llm_res.get("slot") if llm_res.get("slot") in ("morning", "afternoon", "evening") else None
                return await self._reattempt_flow(conv, an, lang)
            if intent == "stop":
                return await self._opt_out(conv, lang)
            if intent == "abuse":
                return self._close_abuse(conv, lang)
            if intent == "yes":
                return await self._bare_yes(conv, lang)
        if not an.domain:
            n = (conv.get("off_topic") or 0) + 1
            self._set(conv, off_topic=n)
            if n >= 3:
                self._set(conv, needs_ops=1, ops_note="Customer keeps going off-topic; needs a human.")
            self.store.log(conv["awb"], conv["id"], "off_topic", {"count": n})
            return self._say(conv, i18n.t("redirect", lang, q=q, **kw))
        return self._say(conv, i18n.t("clarify", lang, q=q))

    async def _bare_yes(self, conv: dict, lang: str) -> list[str]:
        reason = conv["reason"]
        if reason == "COD_NOT_READY":
            return await self._propose(conv, "prepaid", {}, lang)
        slots = conv["slots"]
        if reason == "ADDRESS_ISSUE":
            slots.update(flow="address", awaiting=slots.get("awaiting") or "house")
            self._set(conv, slots=slots, state="collecting")
            return self._say(conv, i18n.t("ask_address", lang))
        slots["flow"] = "reattempt"
        self._set(conv, slots=slots, state="collecting")
        return self._say(conv, i18n.t("ask_day_slot", lang))

    async def _llm(self, conv: dict, text: str) -> dict | None:
        if not self.llm or not self.llm.enabled:
            return None
        masker = Masker(names=[conv.get("customer_name") or ""], extra=[conv.get("orig_line1") or "", conv.get("city") or ""])
        res, tin, tout = await self.llm.classify(masker.mask(text), conv["reason"])
        if tin or tout:
            self.store.add_tokens(conv["id"], tin, tout)
        self.store.log(conv["awb"], conv["id"], "llm_fallback", {"intent": (res or {}).get("intent"), "in": tin, "out": tout})
        return res

    # ------------------------------------------------------------------ re-attempt flow
    async def _reattempt_flow(self, conv: dict, an: Analysis, lang: str) -> list[str]:
        now = self.clock.now()
        today = now.date()
        s = conv["slots"]
        s["flow"] = "reattempt"
        s.pop("awaiting", None)
        if an.when.offset is not None:
            s["offset"] = an.when.offset
        if an.when.slot:
            s["slot"] = an.when.slot
        off, slot = s.get("offset"), s.get("slot")
        self._set(conv, state="collecting")
        if off is None and slot is None:
            self._set(conv, slots=s)
            return self._say(conv, i18n.t("ask_day_slot", lang))
        if off is None:
            self._set(conv, slots=s)
            return self._say(conv, i18n.t("ask_day", lang, slot=i18n.slot_name(slot, lang)))
        chk, alt = slot_check(off, slot or "evening", now)
        if chk == "out_of_window":
            s.pop("offset", None)
            self._set(conv, slots=s)
            return self._say(conv, i18n.t("out_of_window", lang))
        if chk == "sunday":
            s.pop("offset", None)
            self._set(conv, slots=s)
            alt_txt = i18n.fmt_date(today + timedelta(days=alt), lang, alt) if alt is not None else ""
            return self._say(conv, i18n.t("sunday", lang, alt=alt_txt))
        if chk == "slot_passed":
            s.pop("slot" if slot else "offset", None)
            self._set(conv, slots=s)
            return self._say(conv, i18n.t("slot_passed", lang))
        d = today + timedelta(days=off)
        if slot is None:
            self._set(conv, slots=s)
            return self._say(conv, i18n.t("ask_slot", lang, date=i18n.fmt_date(d, lang, off)))
        if slot not in self.brands.get(conv["brand"])["reattempt_slots"]:
            s.pop("slot", None)
            self._set(conv, slots=s)
            return self._say(conv, i18n.t("ask_slot", lang, date=i18n.fmt_date(d, lang, off)))
        self._set(conv, slots=s)
        return await self._propose(conv, "reattempt", {"offset": off, "slot": slot, "date": d.isoformat()}, lang)

    # ------------------------------------------------------------------ address flow
    async def _address_flow(self, conv: dict, a: Addr, lang: str, text: str) -> list[str]:
        s = conv["slots"]
        s["flow"] = "address"
        ad = s.get("addr") or {}
        awaiting = s.get("awaiting")
        raw = text.strip()
        # contextual free text: the customer is answering the single thing we just asked for
        if awaiting == "landmark" and not a.landmark and not a.landmark_waived and not a.pincode and not a.bad_pincode \
                and 0 < len(raw.split()) <= 8:
            a.landmark = parse_address("near " + raw).landmark or raw
        if awaiting == "house" and not a.line1 and raw and not (a.pincode or a.bad_pincode):
            a.line1 = raw
        if a.line1 and (not ad.get("line1") or has_house_number(a.line1)):
            ad["line1"] = a.line1
        if a.landmark:
            ad["landmark"] = a.landmark
        if a.landmark_waived:
            ad["landmark"] = ""
        if a.pincode:
            ad["pincode"] = a.pincode
            ad.pop("bad", None)
        elif a.bad_pincode:
            ad["pincode"] = ""
            ad["bad"] = a.bad_pincode
        s["addr"] = ad
        self._set(conv, state="collecting")

        def ask(awaiting_next: str, key: str, **kw) -> list[str]:
            s["awaiting"] = awaiting_next
            self._set(conv, slots=s)
            return self._say(conv, i18n.t(key, lang, **kw))

        if ad.get("bad"):
            bad = ad["bad"]
            return ask("pincode", "bad_pincode", bad=bad)
        if not ad.get("line1") or not has_house_number(ad["line1"]):
            return ask("house", "ask_house" if ad.get("line1") is not None else "ask_address")
        if "landmark" not in ad:
            return ask("landmark", "ask_landmark")
        if not ad.get("pincode"):
            return ask("pincode", "ask_pincode")
        ok = await self.pool.get(conv["tms_key"]).pincode_serviceable(ad["pincode"])
        self.store.log(conv["awb"], conv["id"], "pincode_check", {"pincode_prefix": ad["pincode"][:2], "serviceable": ok})
        if ok is False:
            pin = ad["pincode"]
            ad["pincode"] = ""
            s["addr"] = ad
            return ask("pincode", "pincode_unserviceable", pincode=pin)
        s["awaiting"] = None
        self._set(conv, slots=s)
        payload = {"line1": ad["line1"], "landmark": ad.get("landmark", ""), "city": conv.get("city") or "", "pincode": ad["pincode"]}
        return await self._propose(conv, "address_update", payload, lang)

    # ------------------------------------------------------------------ propose / confirm / commit
    async def _propose(self, conv: dict, action: str, payload: dict, lang: str) -> list[str]:
        if not self.brands.allows(conv["brand"], action):
            self._set(conv, needs_ops=1, ops_note=f"Brand config does not allow '{action}' without ops.", state="awaiting_reply")
            return self._say(conv, i18n.t("not_allowed", lang))
        if action == "prepaid" and (conv.get("payment_mode") or "COD").upper() != "COD":
            return self._say(conv, i18n.t("already_done", lang))
        kw = self._kw(conv)
        pend = {"action": action, **payload}
        self._set(conv, pending=pend, state="confirming")
        if action == "reattempt":
            d = self.clock.now().date() + timedelta(days=payload["offset"])
            text = i18n.t("confirm_reattempt", lang, date=i18n.fmt_date(d, lang, payload["offset"]), slot=i18n.slot_name(payload["slot"], lang))
        elif action == "address_update":
            text = i18n.t("confirm_address", lang, line1=payload["line1"], landmark=payload.get("landmark") or "—",
                          city=payload.get("city") or conv.get("city") or "—", pincode=payload["pincode"])
        elif action == "prepaid":
            text = i18n.t("confirm_prepaid", lang, cod=kw["cod"])
        else:
            text = i18n.t("confirm_rto", lang)
        return self._say(conv, text)

    async def _confirming(self, conv: dict, an: Analysis, lang: str, text: str) -> list[str]:
        p = conv["pending"]
        act = p["action"]
        if an.promise and not an.yes:
            return self._say(conv, i18n.t("no_promise", lang))
        if an.refuse and act != "rto":
            return await self._propose(conv, "rto", {}, lang)
        if an.prepaid and act != "prepaid":
            return await self._propose(conv, "prepaid", {}, lang)
        a = an.addr
        new_info = (act == "reattempt" and an.has_when) or \
                   (act == "address_update" and bool(a.pincode or a.bad_pincode or a.landmark or (a.line1 and not an.yes)))
        if an.yes and not new_info:
            return await self._commit(conv, lang)
        if new_info:
            self._set(conv, state="collecting", pending=None)
            if act == "reattempt":
                return await self._reattempt_flow(conv, an, lang)
            conv["slots"]["awaiting"] = None
            return await self._address_flow(conv, a, lang, text)
        if an.no:
            s = conv["slots"]
            if act == "reattempt":
                s.pop("offset", None)
                s.pop("slot", None)
                self._set(conv, state="collecting", pending=None, slots=s)
                return self._say(conv, i18n.t("ask_day_slot", lang))
            if act == "address_update":
                s["awaiting"] = "house"
                s["addr"] = {}
                self._set(conv, state="collecting", pending=None, slots=s)
                return self._say(conv, i18n.t("ask_address", lang))
            self._set(conv, state="awaiting_reply", pending=None, slots={})
            return self._say(conv, i18n.t("ask_what_instead", lang))
        return self._say(conv, i18n.t("confirm_nudge", lang))

    async def _commit(self, conv: dict, lang: str, *, actor: str = "customer") -> list[str]:
        p = dict(conv["pending"])
        act = p.pop("action")
        now = self.clock.now()
        if act == "reattempt":
            from datetime import date
            if date.fromisoformat(p["date"]) < now.date():
                s = conv["slots"]
                s.pop("offset", None)
                self._set(conv, pending=None, state="collecting", slots=s)
                return self._say(conv, i18n.t("ask_day_slot", lang))
            payload = {"date": p["date"], "slot": p["slot"], "note": "Rescheduled by customer via chat"}
        elif act == "address_update":
            payload = {k: p.get(k, "") for k in ("line1", "landmark", "city", "pincode")}
        elif act == "prepaid":
            payload = {}
        else:
            payload = {"reason": "customer declined delivery via chat"}
        res = await self.wb.execute(conv, act, payload)
        if res.status == "ok":
            return self._finish(conv, act, payload, lang)
        if res.status == "rejected":
            s = conv["slots"]
            if act == "address_update":
                ad = s.get("addr", {})
                pin = ad.get("pincode", "")
                ad["pincode"] = ""
                s.update(addr=ad, awaiting="pincode")
                self._set(conv, pending=None, state="collecting", slots=s)
                return self._say(conv, i18n.t("pincode_unserviceable", lang, pincode=pin))
            if act == "reattempt":
                s.pop("offset", None)
                self._set(conv, pending=None, state="collecting", slots=s)
                return self._say(conv, i18n.t("out_of_window", lang))
            self._set(conv, status="needs_ops", needs_ops=1, ops_note=f"TMS rejected {act}: {res.error}", state="awaiting_reply", pending=None)
            return self._say(conv, i18n.t("write_rejected", lang))
        self._set(conv, status="needs_ops", needs_ops=1, state="write_pending",
                  ops_note=f"TMS unreachable for '{act}'. Idempotent retry queued; customer told it is noted.")
        self.store.log(conv["awb"], conv["id"], "handed_to_ops", {"reason": "tms_write_pending", "action": act})
        return self._say(conv, i18n.t("write_pending", lang))

    def _finish(self, conv: dict, act: str, payload: dict, lang: str) -> list[str]:
        rescued = 1 if act in RESCUE_ACTIONS else 0
        self._set(conv, status="rescued" if rescued else "rto", outcome=act, outcome_detail=json.dumps(payload, ensure_ascii=False),
                  rescued=rescued, resolved_at=time.time(), state="done", pending=None, needs_ops=0, ops_note=None)
        self.store.log(conv["awb"], conv["id"], "resolved", {"outcome": act, "rescued": bool(rescued)})
        kw = self._kw(conv)
        if act == "reattempt":
            d = self.clock.now().date()
            from datetime import date
            dd = date.fromisoformat(payload["date"])
            key = "done_reattempt" if (conv.get("payment_mode") or "COD").upper() == "COD" else "done_reattempt_prepaid"
            return self._say(conv, i18n.t(key, lang, date=i18n.fmt_date(dd, lang, (dd - d).days), slot=i18n.slot_name(payload["slot"], lang), cod=kw["cod"]))
        key = {"address_update": "done_address", "prepaid": "done_prepaid", "rto": "done_rto"}[act]
        return self._say(conv, i18n.t(key, lang))

    async def finalize_after_retry(self, cid: str) -> list[str]:
        out = await self._finalize_inner(cid)
        conv = self.store.get_conversation(cid)
        return await self._flush(conv) if conv else out

    async def _finalize_inner(self, cid: str) -> list[str]:
        """Called by the background retrier when a pending write finally lands."""
        async with self._lock(cid):
            conv = self.store.get_conversation(cid)
            if not conv or conv["state"] != "write_pending":
                return []
            lang = self._lang(conv)
            for wb in self.store.writebacks_for(cid):
                if wb["action"] in ("opt_out",):
                    continue
                payload = json.loads(wb["payload"])
                if wb["status"] == "done":
                    return self._finish(conv, wb["action"], payload, lang)
                if wb["status"] == "rejected":
                    self._set(conv, status="needs_ops", needs_ops=1, state="awaiting_reply", ops_note=f"TMS rejected {wb['action']} on retry: {wb['last_error']}")
                    return self._say(conv, i18n.t("write_rejected", lang))
            return []

    # ------------------------------------------------------------------ opt-out / abuse
    async def _opt_out(self, conv: dict, lang: str) -> list[str]:
        ph = tenant_phone_hash(self.s.hash_secret, conv.get("tenant") or "", conv.get("phone") or "")
        self.store.add_optout(ph, conv["awb"])
        self._set(conv, status="opted_out", state="closed", outcome="opt_out", resolved_at=time.time(), pending=None, needs_ops=0)
        self.store.log(conv["awb"], conv["id"], "opt_out_requested", {})
        await self.wb.execute(conv, "opt_out", {})
        return self._say(conv, i18n.t("stop_ack", lang))

    def _close_abuse(self, conv: dict, lang: str) -> list[str]:
        self._set(conv, status="closed", state="closed", outcome="abuse_closed", resolved_at=time.time(), pending=None,
                  needs_ops=1, ops_note="Customer was abusive. Closed politely, no write-back. Needs a human follow-up if the order is still open.")
        self.store.log(conv["awb"], conv["id"], "closed_politely", {"why": "abuse"})
        return self._say(conv, i18n.t("abuse_close", lang))

    # ------------------------------------------------------------------ silence: reminder -> hand over
    async def _silence(self, conv: dict) -> list[str]:
        if conv["status"] != "open" or conv["mode"] != "bot":
            return []
        lang = self._lang(conv)
        if not conv.get("reminder_sent"):
            q = i18n.question_for(conv["reason"], lang, **self._kw(conv))
            self._set(conv, reminder_sent=1)
            self.store.log(conv["awb"], conv["id"], "reminder_sent", {})
            return self._say(conv, i18n.t("reminder", lang, q=q, **self._kw(conv)))
        self._set(conv, status="no_reply", needs_ops=1, outcome="no_reply", ops_note="No reply after one reminder. Handed to the ops desk (we don't spam).")
        self.store.log(conv["awb"], conv["id"], "handed_to_ops", {"reason": "no_reply"})
        return []

    async def on_silence(self, cid: str) -> list[str]:
        async with self._lock(cid):
            conv = self.store.get_conversation(cid)
            if not conv:
                return []
            await self._silence(conv)
            return await self._flush(conv)

    # ------------------------------------------------------------------ human takeover (M5)
    async def takeover(self, cid: str, agent: str) -> dict:
        async with self._lock(cid):
            conv = self.store.get_conversation(cid)
            self._set(conv, mode="human", human_agent=agent or "ops")
            self.store.log(conv["awb"], cid, "human_takeover", {"agent": agent})
            self._persist(conv, i18n.t("human_joined", self._lang(conv)), "human")
            return self.store.get_conversation(cid)

    async def handback(self, cid: str) -> dict:
        async with self._lock(cid):
            conv = self.store.get_conversation(cid)
            self._set(conv, mode="bot", human_agent=None)
            self.store.log(conv["awb"], cid, "human_handback", {})
            return self.store.get_conversation(cid)

    async def human_message(self, cid: str, text: str, agent: str = "ops") -> None:
        async with self._lock(cid):
            conv = self.store.get_conversation(cid)
            self._persist(conv, text, "human")

    async def ops_action(self, cid: str, action: str, payload: dict, agent: str = "ops") -> dict:
        """Desk executes a write on the customer's behalf; same idempotent outbox, same timeline."""
        async with self._lock(cid):
            conv = self.store.get_conversation(cid)
            self.store.log(conv["awb"], cid, "ops_action_requested", {"agent": agent, "action": action})
            res = await self.wb.execute(conv, action, payload)
            if res.status == "ok":
                rescued = 1 if action in RESCUE_ACTIONS else 0
                self._set(conv, status="rescued" if rescued else "rto", outcome=action, rescued=rescued, resolved_at=time.time(),
                          outcome_detail=json.dumps(payload, ensure_ascii=False), needs_ops=0, state="done", pending=None)
                self.store.log(conv["awb"], cid, "resolved", {"outcome": action, "by": agent})
            return {"status": res.status, "error": res.error}
