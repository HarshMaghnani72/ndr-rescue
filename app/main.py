"""FastAPI app: eval hooks, customer chat channel, ops console API, health, webhook."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import metrics
from .agent import Agent
from .brands import BrandConfig
from .channels import TwilioChannel
from .clock import Clock
from .llm import LLMClient, LLMFallback
from .rewrite import Rewriter
from .orchestrator import Orchestrator
from .pii import install_log_filter, tenant_id_for
from .settings import Settings, load_settings
from .store import Store
from .tms import TMSClientError, TMSPool, TMSUnavailable
from .writeback import WriteBack

STATIC = os.path.join(os.path.dirname(__file__), "static")
log = logging.getLogger("app")


class StartBody(BaseModel):
    awb: str
    tms_api_key: str | None = None


class TextBody(BaseModel):
    text: str = ""


class TakeoverBody(BaseModel):
    agent: str = "ops"


class ActionBody(BaseModel):
    action: str
    date: str | None = None
    slot: str | None = None
    reason: str | None = None
    agent: str = "ops"


def create_app(settings: Settings | None = None, *, tms_transport: httpx.AsyncBaseTransport | None = None,
               clock: Clock | None = None, background: bool = True, llm_client=None) -> FastAPI:
    s = settings or load_settings()
    install_log_filter()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # request URLs carry AWBs/pincodes
    clock = clock or Clock()
    store = Store(s.db_path)
    pool = TMSPool(s, transport=tms_transport)
    wb = WriteBack(store, pool)
    llm_client = llm_client or LLMClient(s)
    agent = Agent(store, wb, pool, BrandConfig(s.brands_config), clock, s, llm=LLMFallback(s, llm_client), rewriter=Rewriter(s, llm_client))
    channels = TwilioChannel(s, store)
    orch = Orchestrator(s, store, pool, agent, wb, channels)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if background:
            orch.start()
            if s.public_url:
                async def _reg():
                    key = await orch.ensure_key()
                    if key:
                        try:
                            await pool.get(key).register_webhook(s.public_url.rstrip("/") + "/api/webhooks/tms")
                        except Exception:
                            log.warning("webhook registration failed; polling covers us")
                asyncio.create_task(_reg())
        yield
        await orch.stop()
        await pool.aclose()

    app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan)
    app.state.store, app.state.agent, app.state.orch, app.state.pool, app.state.settings = store, agent, orch, pool, s

    def ops_auth(request: Request) -> None:
        if not s.ops_token:
            return
        tok = request.headers.get("x-ops-token") or request.query_params.get("token")
        if tok != s.ops_token:
            raise HTTPException(401, "ops token required")

    def mask_phone(c: dict) -> dict:
        c = {k: v for k, v in c.items() if k not in ("tms_key", "tenant")}
        ph = c.get("phone") or ""
        c["phone"] = "X" * max(len(ph) - 2, 0) + ph[-2:] if ph else ""
        return c

    def out_msgs(cid: str, after: int = 0) -> list[dict]:
        return [m for m in store.messages(cid, after) if m["direction"] == "out"]

    # ------------------------------------------------------------ health
    @app.get("/healthz")
    async def healthz():
        return {"ok": True, "eval_hooks": s.enable_eval_hooks, "llm": llm_client.enabled, "rewrite": llm_client.enabled and s.rewrite_enabled}

    # ------------------------------------------------------------ eval hooks (exact contract)
    async def _lookup(awb: str, key: str) -> dict:
        try:
            ndr = await pool.get(key).ndr_by_awb(awb)
        except TMSUnavailable:
            raise HTTPException(503, "TMS unavailable")
        except TMSClientError as e:
            raise HTTPException(404 if e.status == 404 else 502, f"TMS said {e.status}")
        if not ndr:
            raise HTTPException(404, "no NDR for that AWB")
        return ndr

    @app.post("/api/eval/conversations")
    async def eval_start(body: StartBody):
        if not s.enable_eval_hooks:
            raise HTTPException(404, "not found")
        if not body.tms_api_key:
            raise HTTPException(422, "tms_api_key required")
        ndr = await _lookup(body.awb, body.tms_api_key)
        store.mark_seen(tenant_id_for(body.tms_api_key), ndr.get("ndr_id", body.awb), body.awb)
        conv = orch.start_conversation(ndr, body.tms_api_key, channel="eval")
        return {"conversation_id": conv["id"], "messages": [{"text": m["text"]} for m in out_msgs(conv["id"])]}

    @app.post("/api/eval/conversations/{cid}/messages")
    async def eval_message(cid: str, body: TextBody):
        if not s.enable_eval_hooks:
            raise HTTPException(404, "not found")
        try:
            replies = await agent.on_customer_message(cid, body.text)
        except KeyError:
            raise HTTPException(404, "unknown conversation")
        return {"messages": [{"text": t} for t in replies]}

    # ------------------------------------------------------------ customer chat channel (WhatsApp-style web chat)
    @app.post("/api/chat/start")
    async def chat_start(body: StartBody):
        key = await orch.ensure_key()
        existing = store.conversation_for_awb(body.awb, tenant_id_for(key))
        if existing and existing["status"] not in ("opted_out",):
            return {"conversation_id": existing["id"], "messages": [{"id": m["id"], "text": m["text"], "sender": m["sender"]} for m in store.messages(existing["id"])]}
        ndr = await _lookup(body.awb, key)
        store.mark_seen(tenant_id_for(key), ndr.get("ndr_id", body.awb), body.awb)
        conv = orch.start_conversation(ndr, key, channel="web")
        return {"conversation_id": conv["id"], "messages": [{"id": m["id"], "text": m["text"], "sender": m["sender"]} for m in store.messages(conv["id"])]}

    @app.post("/api/chat/{cid}/send")
    async def chat_send(cid: str, body: TextBody):
        try:
            await agent.on_customer_message(cid, body.text)
        except KeyError:
            raise HTTPException(404, "unknown conversation")
        await channels.deliver_pending(store.get_conversation(cid) or {})
        return {"ok": True}

    @app.get("/api/chat/{cid}/messages")
    async def chat_messages(cid: str, after: int = 0):
        if not store.get_conversation(cid):
            raise HTTPException(404, "unknown conversation")
        return {"messages": [{"id": m["id"], "direction": m["direction"], "sender": m["sender"], "text": m["text"]}
                             for m in store.messages(cid, after)]}

    # ------------------------------------------------------------ TMS webhook (drops events; we poll too)
    @app.post("/api/webhooks/tms")
    async def tms_webhook(request: Request):
        try:
            payload = await request.json()
        except ValueError:
            raise HTTPException(400, "bad json")
        return {"accepted": await orch.on_webhook(payload)}

    @app.post("/api/webhooks/twilio/whatsapp")
    async def twilio_whatsapp(request: Request):
        """Receive a Twilio WhatsApp message and send agent replies via REST."""
        from urllib.parse import parse_qs
        raw = (await request.body()).decode("utf-8", errors="replace")
        params = {k: v[0] for k, v in parse_qs(raw).items()}
        url = s.public_url.rstrip("/") + "/api/webhooks/twilio/whatsapp" if s.public_url else str(request.url)
        if not channels.valid_signature(url, params, request.headers.get("X-Twilio-Signature")):
            raise HTTPException(403, "invalid Twilio signature")
        event_id = params.get("MessageSid") or params.get("SmsSid")
        if event_id and not store.claim_channel_event("twilio", event_id):
            return {"ok": True, "duplicate": True}
        key = await orch.ensure_key()
        conv = store.conversation_for_phone(tenant_id_for(key), params.get("From", "").removeprefix("whatsapp:"))
        if not conv:
            raise HTTPException(404, "no active conversation for this number")
        try:
            await agent.on_customer_message(conv["id"], params.get("Body", ""))
            await channels.deliver_pending(store.get_conversation(conv["id"]) or conv)
        except Exception:
            log.exception("Twilio WhatsApp message handling failed")
            raise HTTPException(502, "message handling failed")
        return {"ok": True}

    @app.get("/api/channels/status", dependencies=[Depends(ops_auth)])
    async def channel_status():
        return {"twilio_whatsapp": channels.whatsapp_enabled, "twilio_voice": channels.voice_enabled}

    # ------------------------------------------------------------ ops console API
    @app.get("/api/console/metrics", dependencies=[Depends(ops_auth)])
    async def console_metrics():
        return metrics.compute(store.all_conversations(), s)

    @app.get("/api/console/conversations", dependencies=[Depends(ops_auth)])
    async def console_list(status: str | None = None, reason: str | None = None, brand: str | None = None,
                           language: str | None = None, q: str | None = None, mode: str | None = None,
                           needs_ops: bool = False, limit: int = 200):
        rows = store.list_conversations(status, reason, brand, language, q, mode, needs_ops, limit)
        slim = []
        for c in rows:
            m = mask_phone(c)
            m.pop("slots", None)
            slim.append(m)
        return {"items": slim, "count": len(slim)}

    @app.get("/api/console/conversations/{cid}", dependencies=[Depends(ops_auth)])
    async def console_get(cid: str):
        c = store.get_conversation(cid)
        if not c:
            raise HTTPException(404, "unknown conversation")
        return {"conversation": mask_phone(c), "messages": store.messages(cid), "timeline": store.timeline(c["awb"]),
                "writebacks": [{k: w[k] for k in ("action", "status", "attempts", "last_error", "idem_key")} for w in store.writebacks_for(cid)]}

    @app.get("/api/console/shipments/{awb}/timeline", dependencies=[Depends(ops_auth)])
    async def console_timeline(awb: str):
        return {"awb": awb, "events": store.timeline(awb)}

    @app.post("/api/console/conversations/{cid}/takeover", dependencies=[Depends(ops_auth)])
    async def console_takeover(cid: str, body: TakeoverBody):
        return mask_phone(await agent.takeover(cid, body.agent))

    @app.post("/api/console/conversations/{cid}/handback", dependencies=[Depends(ops_auth)])
    async def console_handback(cid: str):
        return mask_phone(await agent.handback(cid))

    @app.post("/api/console/conversations/{cid}/message", dependencies=[Depends(ops_auth)])
    async def console_message(cid: str, body: TextBody):
        c = store.get_conversation(cid)
        if not c:
            raise HTTPException(404, "unknown conversation")
        if c["mode"] != "human":
            raise HTTPException(409, "take over the conversation before sending messages")
        if c["status"] == "opted_out":
            raise HTTPException(409, "customer opted out: messaging is blocked")
        await agent.human_message(cid, body.text, c.get("human_agent") or "ops")
        await channels.deliver_pending(store.get_conversation(cid) or c)
        return {"ok": True}

    @app.post("/api/console/conversations/{cid}/action", dependencies=[Depends(ops_auth)])
    async def console_action(cid: str, body: ActionBody):
        c = store.get_conversation(cid)
        if not c:
            raise HTTPException(404, "unknown conversation")
        if c["status"] == "opted_out":
            raise HTTPException(409, "customer opted out")
        if body.action == "reattempt":
            if not (body.date and body.slot):
                raise HTTPException(422, "date and slot required")
            payload = {"date": body.date, "slot": body.slot, "note": f"Rescheduled by ops ({body.agent})"}
        elif body.action == "rto":
            payload = {"reason": body.reason or "ops decision"}
        else:
            raise HTTPException(422, "action must be reattempt or rto")
        return await agent.ops_action(cid, body.action, payload, body.agent)

    @app.post("/api/console/poll", dependencies=[Depends(ops_auth)])
    async def console_poll(limit: int = 10):
        return {"started": await orch.poll_once(limit)}

    @app.post("/api/console/sandbox-ndr", dependencies=[Depends(ops_auth)])
    async def console_sandbox_ndr(reason_code: str = "CUSTOMER_NOT_REACHABLE", language: str = "hinglish", customer_name: str = "Demo Customer"):
        key = await orch.ensure_key()
        try:
            ndr = await pool.get(key).create_sandbox_ndr(reason_code, language, customer_name)
        except (TMSUnavailable, TMSClientError) as e:
            raise HTTPException(502, f"TMS: {e}")
        ndr = ndr.get("ndr", ndr) if isinstance(ndr, dict) else ndr
        store.mark_seen(tenant_id_for(key), ndr["ndr_id"], ndr["awb"])
        conv = orch.start_conversation(ndr, key, channel="whatsapp" if channels.whatsapp_enabled else "web")
        await channels.deliver_pending(conv)
        return {"conversation_id": conv["id"], "awb": conv["awb"]}

    @app.get("/api/console/facets", dependencies=[Depends(ops_auth)])
    async def console_facets():
        rows = store.all_conversations()
        return {k: sorted({r[k] for r in rows if r.get(k)}) for k in ("reason", "brand", "language", "status")}

    # ------------------------------------------------------------ UI
    @app.get("/", include_in_schema=False)
    async def root():
        return FileResponse(os.path.join(STATIC, "console.html"))

    @app.get("/console", include_in_schema=False)
    async def console_page():
        return FileResponse(os.path.join(STATIC, "console.html"))

    @app.get("/chat", include_in_schema=False)
    async def chat_page():
        return FileResponse(os.path.join(STATIC, "chat.html"))

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def app_factory() -> FastAPI:  # `uvicorn app.main:app_factory --factory`
    return create_app()


try:  # `uvicorn app.main:app`
    app = create_app() if os.getenv("NDR_AUTOCREATE", "1") == "1" and __name__ != "__main__" and os.getenv("PYTEST_CURRENT_TEST") is None else None
except Exception:  # pragma: no cover
    app = None
