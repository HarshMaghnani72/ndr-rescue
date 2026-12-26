import httpx
import pytest
from datetime import datetime

from app.clock import FixedClock
from app.main import create_app
from app.mock_tms import Faults, create_mock_app
from app.settings import load_settings

# Monday 21 Dec 2026, 10:00 IST: offsets 0..3 = Mon, Tue, Wed, Thu (no Sunday in range)
NOW = datetime(2026, 12, 21, 10, 0)


class Env:
    def __init__(self, faults=None, now=NOW, **settings):
        self.faults = faults or Faults()
        self.clock = FixedClock(now)
        self.mock = create_mock_app(faults=self.faults, clock=self.clock)
        self.transport = httpx.ASGITransport(app=self.mock)
        self.settings = load_settings(db_path=":memory:", enable_eval_hooks=True, poll_enabled=False, tms_rate_per_min=100000,
                                      tms_backoff_base_s=0.0, tms_max_retries=12, **settings)
        self.app = create_app(self.settings, tms_transport=self.transport, clock=self.clock, background=False)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://app")
        self.key = None
        self.tenant = None

    async def setup(self):
        async with httpx.AsyncClient(transport=self.transport, base_url="http://m") as c:
            self.key = (await c.post("/v1/sandbox/tenants", json={"name": "t"})).json()["api_key"]
        self.tenant = self.mock.state.tenants[self.key]
        return self

    def awb_for(self, reason, lang=None, brand=None):
        for e in self.tenant.events.values():
            if e["reason_code"] == reason and (lang is None or e["customer"]["preferred_language"] == lang) \
                    and (brand is None or e["brand"] == brand) and e["status"] == "open":
                return e["awb"]
        raise LookupError(reason)

    async def start(self, awb):
        r = await self.client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": self.key})
        assert r.status_code == 200, r.text
        return r.json()

    async def say(self, cid, text):
        r = await self.client.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
        assert r.status_code == 200, r.text
        return [m["text"] for m in r.json()["messages"]]


@pytest.fixture
async def env():
    e = await Env().setup()
    yield e
    await e.client.aclose()


class FakeLLM:
    """Stands in for app.llm.LLMClient. `handler(system, user)` returns text or raises."""
    enabled = True

    def __init__(self, handler):
        self.handler, self.calls = handler, []

    async def generate(self, *, system, user, model, max_tokens=300, json_mode=False, temperature=0.4):
        self.calls.append({"system": system, "user": user, "model": model})
        text = self.handler(system, user)
        return text, 200, 60
