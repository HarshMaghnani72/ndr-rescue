"""A faithful-enough mock of the Dellivery TMS sandbox, with fault injection.

Used by the test-suite and the offline eval so we can prove idempotency under the exact
failure the organisers describe (a write that SUCCEEDS but whose response is lost).
Run standalone for local dev:  uvicorn app.mock_tms:app --port 9000
"""
from __future__ import annotations

import collections
import copy
import itertools
import json
import os
import random
import time
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from .clock import Clock

SLOTS = {"morning", "afternoon", "evening"}
UNSERVICEABLE = {"799999", "123456", "000000"}


@dataclass
class Faults:
    fail_rate: float = 0.0          # 500 before doing anything
    lose_response_rate: float = 0.0  # write APPLIED, then 500 (the nasty one)
    enforce_rate: bool = False
    seed: int = 7
    rng: random.Random = field(default_factory=lambda: random.Random(7))


class Tenant:
    def __init__(self, name: str, events: list[dict], prefix: str):
        self.name, self.prefix = name, prefix
        self.events: dict[str, dict] = {}
        self.shipments: dict[str, dict] = {}
        self.idem: dict[str, tuple[int, dict]] = {}
        self.calls: list[tuple[float, str]] = []
        self.applied = collections.Counter()
        self.double_bookings = 0
        self.webhooks: list[str] = []
        for i, e in enumerate(events):
            e = copy.deepcopy(e)
            e["ndr_id"] = f"NDR{prefix}{i:05d}"
            e["awb"] = f"DLV{prefix}{100000 + i}"
            e["status"] = "open"
            self.events[e["awb"]] = e
            self.shipments[e["awb"]] = {
                "awb": e["awb"], "status": "ndr_open", "payment_mode": e["payment_mode"],
                "address": copy.deepcopy(e["address"]), "reattempt": None, "opted_out": False,
                "timeline": [{"type": "ndr", "detail": e["reason_code"]}],
            }


def load_events(path: str | None = None) -> list[dict]:
    path = path or os.path.join(os.path.dirname(__file__), "..", "data", "ndr_events.jsonl")
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def create_mock_app(events: list[dict] | None = None, faults: Faults | None = None, clock: Clock | None = None) -> FastAPI:
    app = FastAPI(title="mock-tms")
    faults = faults or Faults()
    clock = clock or Clock()
    base_events = events if events is not None else load_events()
    tenants: dict[str, Tenant] = {}
    counter = itertools.count(1)
    app.state.tenants, app.state.faults = tenants, faults

    def tenant_of(auth: str | None) -> Tenant:
        if not auth or not auth.lower().startswith("bearer "):
            raise HTTPException(401, "missing bearer")
        t = tenants.get(auth.split(" ", 1)[1].strip())
        if not t:
            raise HTTPException(401, "bad key")
        return t

    def gate(t: Tenant) -> JSONResponse | None:
        now = time.monotonic()
        t.calls.append((now, ""))
        if faults.enforce_rate:
            recent = [c for c in t.calls if now - c[0] < 60]
            if len(recent) > 30:
                return JSONResponse({"error": "rate_limited"}, status_code=429, headers={"Retry-After": "3"})
        if faults.rng.random() < faults.fail_rate:
            return JSONResponse({"error": "boom"}, status_code=500)
        return None

    @app.post("/v1/sandbox/tenants")
    async def create_tenant(body: dict):
        key = "sk_" + uuid.uuid4().hex[:24]
        prefix = f"{next(counter):02d}"
        tenants[key] = Tenant(body.get("name", "t"), base_events, prefix)
        return {"api_key": key, "name": body.get("name")}

    @app.get("/v1/ndr")
    async def ndr(authorization: str | None = Header(None), status: str | None = None, page: int = 1,
                  per_page: int = 50, awb: str | None = None):
        t = tenant_of(authorization)
        if (g := gate(t)):
            return g
        rows = [e for e in t.events.values() if (not awb or e["awb"] == awb) and (awb or not status or e["status"] == status)]
        if awb:
            return {"items": rows, "next_page": None}
        start = (page - 1) * per_page
        chunk = rows[start:start + per_page]
        return {"items": chunk, "page": page, "next_page": page + 1 if start + per_page < len(rows) else None}

    @app.get("/v1/shipments/{awb}")
    async def shipment(awb: str, authorization: str | None = Header(None)):
        t = tenant_of(authorization)
        if (g := gate(t)):
            return g
        if awb not in t.shipments:
            raise HTTPException(404, "no such shipment")
        return t.shipments[awb]

    @app.get("/v1/pincodes/{pin}")
    async def pincode(pin: str, authorization: str | None = Header(None)):
        t = tenant_of(authorization)
        if (g := gate(t)):
            return g
        ok = len(pin) == 6 and pin.isdigit() and pin[0] in "12345678" and pin not in UNSERVICEABLE
        return {"pincode": pin, "serviceable": ok}

    def _write(name, validate, apply):
        async def handler(awb: str, request: Request, authorization: str | None = Header(None),
                          idempotency_key: str | None = Header(None)):
            t = tenant_of(authorization)
            if (g := gate(t)):
                return g
            if awb not in t.shipments:
                raise HTTPException(404, "no such shipment")
            body = await request.json()
            if idempotency_key and idempotency_key in t.idem:
                code, stored = t.idem[idempotency_key]
                return JSONResponse(stored, status_code=code, headers={"Idempotent-Replay": "true"})
            err = validate(t, awb, body)
            if err:
                return JSONResponse({"error": err}, status_code=422)
            result = apply(t, awb, body)
            t.applied[name] += 1
            if idempotency_key:
                t.idem[idempotency_key] = (200, result)
            if faults.rng.random() < faults.lose_response_rate:
                return JSONResponse({"error": "gateway timeout (response lost)"}, status_code=500)
            return result
        return handler

    def v_reattempt(t, awb, b):
        today = clock.now().date()
        try:
            from datetime import date
            d = date.fromisoformat(b.get("date", ""))
        except ValueError:
            return "bad date"
        if not (today <= d <= today + timedelta(days=3)):
            return "date outside today..+3 days"
        if d.weekday() == 6:
            return "no Sunday re-attempts"
        if b.get("slot") not in SLOTS:
            return "bad slot"
        return None

    def a_reattempt(t, awb, b):
        s = t.shipments[awb]
        if s["reattempt"]:
            t.double_bookings += 1  # courier would be penalised in real life
        s["reattempt"] = {"date": b["date"], "slot": b["slot"], "note": b.get("note")}
        s["status"] = "reattempt_scheduled"
        s["timeline"].append({"type": "reattempt", "detail": f'{b["date"]} {b["slot"]}'})
        t.events[awb]["status"] = "closed"
        return {"ok": True, "awb": awb, "reattempt": s["reattempt"]}

    def v_address(t, awb, b):
        pin = str(b.get("pincode", ""))
        if not (len(pin) == 6 and pin.isdigit()) or pin in UNSERVICEABLE or pin[0] not in "12345678":
            return "pincode not serviceable"
        if not b.get("line1"):
            return "line1 required"
        return None

    def a_address(t, awb, b):
        s = t.shipments[awb]
        s["address"] = {k: b.get(k) for k in ("line1", "landmark", "city", "pincode")}
        s["timeline"].append({"type": "address", "detail": b["pincode"]})
        return {"ok": True, "awb": awb, "address": s["address"]}

    def a_prepaid(t, awb, b):
        s = t.shipments[awb]
        s["payment_mode"] = "PREPAID"
        s["timeline"].append({"type": "payment-mode", "detail": "prepaid"})
        return {"ok": True, "awb": awb, "payment_mode": "PREPAID", "payment_link": f"https://pay.example/{awb}"}

    def a_rto(t, awb, b):
        s = t.shipments[awb]
        s["status"] = "rto_confirmed"
        s["timeline"].append({"type": "rto", "detail": b.get("reason")})
        t.events[awb]["status"] = "closed"
        return {"ok": True, "awb": awb, "status": "rto_confirmed"}

    def a_optout(t, awb, b):
        s = t.shipments[awb]
        s["opted_out"] = True
        s["timeline"].append({"type": "opt-out", "detail": ""})
        return {"ok": True, "awb": awb, "opted_out": True}

    ok = lambda *_: None
    app.post("/v1/shipments/{awb}/reattempt")(_write("reattempt", v_reattempt, a_reattempt))
    app.post("/v1/shipments/{awb}/address")(_write("address", v_address, a_address))
    app.post("/v1/shipments/{awb}/payment-mode")(_write("prepaid", ok, a_prepaid))
    app.post("/v1/shipments/{awb}/rto")(_write("rto", ok, a_rto))
    app.post("/v1/shipments/{awb}/opt-out")(_write("opt_out", ok, a_optout))

    @app.post("/v1/webhooks")
    async def webhooks(body: dict, authorization: str | None = Header(None)):
        t = tenant_of(authorization)
        t.webhooks.append(body.get("url", ""))
        return {"ok": True}

    @app.post("/v1/sandbox/ndr")
    async def sandbox_ndr(body: dict, authorization: str | None = Header(None)):
        t = tenant_of(authorization)
        i = len(t.events)
        awb = f"DLV{t.prefix}{900000 + i}"
        e = {"ndr_id": f"NDR{t.prefix}{900000 + i}", "awb": awb, "brand": "boAt",
             "reason_code": body.get("reason_code", "CUSTOMER_NOT_REACHABLE"), "courier_remark": "sandbox",
             "attempt_no": 1, "attempted_at": clock.now().isoformat(), "payment_mode": "COD", "cod_amount": 499,
             "customer": {"name": body.get("customer_name", "Test User"), "phone": "9000000000",
                          "preferred_language": body.get("language")},
             "address": {"line1": "12, MG Road", "city": "Pune", "pincode": "411001"},
             "items": [{"sku": "SKU1", "name": "Earbuds", "qty": 1}], "status": "open"}
        t.events[awb] = e
        t.shipments[awb] = {"awb": awb, "status": "ndr_open", "payment_mode": "COD", "address": e["address"],
                            "reattempt": None, "opted_out": False, "timeline": []}
        return e

    return app


app = create_mock_app()
