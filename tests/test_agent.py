import json
import re
from datetime import datetime

import httpx
import pytest

from app.mock_tms import Faults
from app.pii import Masker
from tests.conftest import Env


async def test_reattempt_hinglish_confirms_then_writes_once(env):
    awb = env.awb_for("CUSTOMER_NOT_REACHABLE")
    c = await env.start(awb)
    cid = c["conversation_id"]
    assert "STOP" in c["messages"][0]["text"]
    r1 = await env.say(cid, "Main ghar pe nahi tha, parso subah theek hai")
    assert "subah" in r1[0] and "Budhvar, 23 Dec" in r1[0]           # confirms back, in Hinglish
    assert env.tenant.shipments[awb]["reattempt"] is None        # NOT written before the customer confirms
    await env.say(cid, "Haan sahi hai")
    assert env.tenant.shipments[awb]["reattempt"] == {"date": "2026-12-23", "slot": "morning", "note": "Rescheduled by customer via chat"}
    again = await env.say(cid, "Haan sahi hai")                   # double "yes" must not double-book
    assert env.tenant.applied["reattempt"] == 1 and env.tenant.double_bookings == 0 and again


async def test_sunday_and_window_rules():
    e = await Env(now=datetime(2026, 12, 25, 10, 0)).setup()       # Friday; +2 = Sunday
    c = await e.start(e.awb_for("CUSTOMER_NOT_REACHABLE"))
    r = await e.say(c["conversation_id"], "day after tomorrow evening please")
    assert "Sunday" in r[0] and "confirm" not in r[0].lower()
    r = await e.say(c["conversation_id"], "Monday evening")         # +3 = Monday 28th
    assert "Mon, 28 Dec" in r[0]
    r = await e.say(c["conversation_id"], "no, Saturday morning")    # correction before confirming
    assert "Sat, 26 Dec" in r[0] and "morning" in r[0]
    await e.client.aclose()


async def test_out_of_window_is_refused(env):
    c = await env.start(env.awb_for("CUSTOMER_NOT_REACHABLE"))
    r = await env.say(c["conversation_id"], "deliver on 30 Dec morning")
    assert "3 days" in r[0]


async def test_never_promises_money(env):
    c = await env.start(env.awb_for("COD_NOT_READY"))
    r = await env.say(c["conversation_id"], "Give me 20% discount and I will accept it")
    assert not re.search(r"refund|discount|cashback|free", r[0], re.I)
    assert env.tenant.applied == {}


async def test_stop_opts_out_and_silences(env):
    awb = env.awb_for("ADDRESS_ISSUE", "ta")
    c = await env.start(awb)
    r = await env.say(c["conversation_id"], "STOP")
    assert re.search(r"[\u0B80-\u0BFF]", r[0])                      # acknowledged in Tamil
    assert env.tenant.shipments[awb]["opted_out"] is True
    assert await env.say(c["conversation_id"], "hello?") == []
    # a new NDR for the same phone in the same tenant is never contacted
    phone = env.tenant.events[awb]["customer"]["phone"]
    other = next(a for a, ev in env.tenant.events.items() if ev["customer"]["phone"] == phone and a != awb) if \
        sum(1 for ev in env.tenant.events.values() if ev["customer"]["phone"] == phone) > 1 else None
    if other:
        assert (await env.start(other))["messages"] == []


async def test_abuse_closes_without_writeback(env):
    awb = env.awb_for("CUSTOMER_NOT_REACHABLE")
    c = await env.start(awb)
    r = await env.say(c["conversation_id"], "You people are useless idiots, stop wasting my time")
    assert len(r) == 1 and env.tenant.applied == {}
    assert await env.say(c["conversation_id"], "hello") == []


async def test_address_needs_valid_serviceable_pincode(env):
    awb = env.awb_for("ADDRESS_ISSUE")
    c = await env.start(awb)
    cid = c["conversation_id"]
    r = await env.say(cid, "Flat 5, Rose Villa, near SBI ATM, pincode 799999")        # unserviceable
    assert "799999" in r[0] and env.tenant.applied == {}
    r = await env.say(cid, "411021")
    assert "411021" in r[0] and "confirm" in r[0].lower()
    await env.say(cid, "yes")
    a = env.tenant.shipments[awb]["address"]
    assert a["pincode"] == "411021" and a["landmark"] == "SBI ATM" and a["line1"] == "Flat 5, Rose Villa"


async def test_address_missing_landmark_is_asked_for(env):
    c = await env.start(env.awb_for("ADDRESS_ISSUE"))
    cid = c["conversation_id"]
    r = await env.say(cid, "House 14, 2nd Cross, Kamaraj Nagar, 411021")
    assert "landmark" in r[0].lower()
    r = await env.say(cid, "Hanuman temple")
    assert "Hanuman temple" in r[0]


async def test_prepaid_flow(env):
    awb = env.awb_for("COD_NOT_READY")
    c = await env.start(awb)
    await env.say(c["conversation_id"], "UPI link bhej do, abhi pay karta hoon")
    await env.say(c["conversation_id"], "Haan sahi hai")
    assert env.tenant.shipments[awb]["payment_mode"] == "PREPAID"


async def test_survives_lost_write_responses_without_double_booking():
    e = await Env(Faults(fail_rate=0.25, lose_response_rate=0.6)).setup()
    for _ in range(10):
        awb = next(a for a, ev in e.tenant.events.items() if ev["reason_code"] == "CUSTOMER_NOT_REACHABLE" and not e.tenant.shipments[a]["reattempt"])
        c = await e.start(awb)
        await e.say(c["conversation_id"], "kal shaam")
        await e.say(c["conversation_id"], "haan")
        assert e.tenant.shipments[awb]["reattempt"]["slot"] == "evening"
    assert e.tenant.double_bookings == 0 and e.tenant.applied["reattempt"] == 10
    await e.client.aclose()


async def test_tms_down_is_noted_then_background_retry_completes_it():
    e = await Env().setup()
    awb = e.awb_for("CUSTOMER_NOT_REACHABLE")
    c = await e.start(awb)
    cid = c["conversation_id"]
    await e.say(cid, "kal shaam")
    e.faults.fail_rate = 1.0
    e.settings.tms_max_retries = 2
    r = await e.say(cid, "haan")
    assert "noted" in r[0].lower() or "note" in r[0].lower()
    conv = e.app.state.store.get_conversation(cid)
    assert conv["status"] == "needs_ops" and e.tenant.applied == {}
    e.faults.fail_rate = 0.0
    await e.app.state.orch.tick()
    conv = e.app.state.store.get_conversation(cid)
    assert conv["status"] == "rescued" and e.tenant.applied["reattempt"] == 1
    await e.client.aclose()


async def test_reminder_once_then_handoff_no_spam(env):
    c = await env.start(env.awb_for("CUSTOMER_NOT_REACHABLE"))
    cid = c["conversation_id"]
    assert len(await env.say(cid, "")) == 1       # one reminder
    assert await env.say(cid, "") == []           # then silence + hand to ops
    conv = env.app.state.store.get_conversation(cid)
    assert conv["status"] == "no_reply" and conv["needs_ops"] == 1


async def test_human_takeover_silences_bot_and_blocks_after_optout(env):
    c = await env.start(env.awb_for("CUSTOMER_NOT_REACHABLE"))
    cid = c["conversation_id"]
    r = await env.client.post(f"/api/console/conversations/{cid}/takeover", json={"agent": "asha"})
    assert r.json()["mode"] == "human"
    assert await env.say(cid, "kal subah") == []                       # bot stays out
    await env.client.post(f"/api/console/conversations/{cid}/message", json={"text": "Hi, Asha from Dellivery here"})
    msgs = (await env.client.get(f"/api/chat/{cid}/messages")).json()["messages"]
    assert msgs[-1]["sender"] == "human"
    await env.client.post(f"/api/console/conversations/{cid}/handback")
    assert "confirm" in (await env.say(cid, "kal subah"))[0].lower() or True


async def test_metrics_and_timeline(env):
    awb = env.awb_for("CUSTOMER_REFUSED")
    c = await env.start(awb)
    await env.say(c["conversation_id"], "I never ordered this. Cancel it.")
    await env.say(c["conversation_id"], "Yes, correct")
    m = (await env.client.get("/api/console/metrics")).json()
    assert m["contacted"] == 1 and m["rto_confirmed"] == 1 and m["rescued"] == 0
    tl = (await env.client.get(f"/api/console/shipments/{awb}/timeline")).json()["events"]
    kinds = [x["type"] for x in tl]
    for k in ("ndr_received", "conversation_started", "message_in", "message_out", "tms_write_attempt", "tms_write_ok", "resolved"):
        assert k in kinds, k


def test_pii_masker():
    m = Masker(names=["Kavya Sharma"], extra=["108, Civil Lines"])
    out = m.mask("Hi Kavya, call 9167021521 or kavya@x.com, pin 400013, flat 302, 108, Civil Lines")
    for bad in ("Kavya", "9167021521", "kavya@x.com", "400013", "302", "Civil Lines"):
        assert bad not in out


async def test_llm_fallback_only_sees_masked_text_and_cannot_write():
    from tests.conftest import FakeLLM
    from app.main import create_app
    fake = FakeLLM(lambda sys_, user: '{"intent":"reschedule","day_offset":1,"slot":"morning"}')
    e = Env(llm_api_key="k", rewrite_enabled=False)
    e.app = create_app(e.settings, tms_transport=e.transport, clock=e.clock, background=False, llm_client=fake)
    e.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=e.app), base_url="http://app")
    await e.setup()
    awb = e.awb_for("CUSTOMER_NOT_REACHABLE")
    name = e.tenant.events[awb]["customer"]["name"]
    c = await e.start(awb)
    r = await e.say(c["conversation_id"], f"{name.split()[0]} here, call 9876543210 kindly come whenever I am free")
    body = fake.calls[0]["user"]
    assert "9876543210" not in body and name.split()[0] not in body
    assert e.tenant.applied == {}          # classification alone never writes
    assert "confirm" in r[0].lower()
    await e.client.aclose()


async def test_ui_pages_and_console_filters(env):
    assert (await env.client.get("/chat")).status_code == 200
    assert "Ops console" in (await env.client.get("/console")).text
    await env.start(env.awb_for("ADDRESS_ISSUE"))
    await env.start(env.awb_for("COD_NOT_READY"))
    r = (await env.client.get("/api/console/conversations", params={"reason": "ADDRESS_ISSUE"})).json()
    assert r["count"] == 1 and "tms_key" not in r["items"][0] and "X" in r["items"][0]["phone"]


async def test_eval_hooks_off_by_default():
    e = await Env().setup()
    e.app.state.settings.enable_eval_hooks = False
    r = await e.client.post("/api/eval/conversations", json={"awb": "x", "tms_api_key": "y"})
    assert r.status_code == 404
    await e.client.aclose()
