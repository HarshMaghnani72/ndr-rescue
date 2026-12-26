import asyncio
import httpx
import pytest

from app.clock import FixedClock
from app.mock_tms import Faults, create_mock_app
from app.tms import RateLimiter, TMSClient, TMSClientError, TMSUnavailable
from datetime import datetime


class FakeTime:
    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def now(self):
        return self.t

    async def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


async def _client(faults=None, **kw):
    mock = create_mock_app(faults=faults, clock=FixedClock(datetime(2026, 12, 21, 12, 0)))
    transport = httpx.ASGITransport(app=mock)
    async with httpx.AsyncClient(transport=transport, base_url="http://m") as c:
        key = (await c.post("/v1/sandbox/tenants", json={"name": "t"})).json()["api_key"]
    ft = FakeTime()
    lim = RateLimiter(30, 2, 8, clock=ft.now, sleep=ft.sleep)
    cl = TMSClient("http://m", key, transport=transport, limiter=lim, sleep=ft.sleep, rng=lambda: 0.5, **kw)
    return mock, cl, ft


async def test_rate_limiter_never_exceeds_window():
    ft = FakeTime()
    lim = RateLimiter(30, 2, 8, clock=ft.now, sleep=ft.sleep)
    stamps = []
    for _ in range(100):
        await lim.acquire("high")
        stamps.append(ft.t)
    for i, s in enumerate(stamps):
        in_window = [x for x in stamps if s - 60 < x <= s]
        assert len(in_window) <= 30


async def test_low_priority_leaves_reserve_for_writes():
    ft = FakeTime()
    lim = RateLimiter(30, 2, 8, clock=ft.now, sleep=ft.sleep)
    for _ in range(20):
        await lim.acquire("low")
    assert ft.t == 0.0  # 20 = 28 - 8 fits without waiting
    await lim.acquire("high")  # high can still go immediately
    assert ft.t == 0.0
    await lim.acquire("low")  # low is now over its cap -> must wait for the window
    assert ft.t > 0


async def test_pagination_follows_next_page_to_the_end():
    mock, cl, _ = await _client()
    n = 0
    async for _ in cl.iter_ndrs("open", per_page=50):
        n += 1
    assert n == 2000


async def test_retries_through_random_500s():
    mock, cl, _ = await _client(Faults(fail_rate=0.5))
    awb = next(iter(next(iter(mock.state.tenants.values())).events))
    s = await cl.shipment(awb)
    assert s["awb"] == awb
    assert cl.stats["5xx"] >= 0


async def test_lost_response_write_is_not_double_applied():
    f = Faults(lose_response_rate=0.7, fail_rate=0.2)
    mock, cl, _ = await _client(f, max_retries=20)
    t = next(iter(mock.state.tenants.values()))
    awb = next(iter(t.events))
    res = await cl.reattempt(awb, "2026-12-22", "morning", "x", key="k1")
    assert res["ok"]
    assert t.applied["reattempt"] == 1 and t.double_bookings == 0


async def test_same_key_replay_returns_original_and_does_not_rebook():
    mock, cl, _ = await _client()
    t = next(iter(mock.state.tenants.values()))
    awb = next(iter(t.events))
    await cl.reattempt(awb, "2026-12-22", "morning", "x", key="k1")
    await cl.reattempt(awb, "2026-12-22", "morning", "x", key="k1")
    assert t.applied["reattempt"] == 1


async def test_4xx_is_not_retried():
    mock, cl, _ = await _client()
    t = next(iter(mock.state.tenants.values()))
    awb = next(iter(t.events))
    before = cl.stats["requests"]
    with pytest.raises(TMSClientError) as e:
        await cl.reattempt(awb, "2026-12-27", "morning", "sunday!", key="k2")  # Sunday
    assert e.value.status == 422
    assert cl.stats["requests"] - before == 1


async def test_gives_up_with_unavailable():
    mock, cl, _ = await _client(Faults(fail_rate=1.0), max_retries=3)
    with pytest.raises(TMSUnavailable):
        await cl.shipment("anything")


async def test_pincode_check():
    mock, cl, _ = await _client()
    assert await cl.pincode_serviceable("560038") is True
    assert await cl.pincode_serviceable("799999") is False


def test_store_creates_missing_db_directory(tmp_path):
    from app.store import Store
    Store(str(tmp_path / "nested" / "dir" / "x.db"))
    assert (tmp_path / "nested" / "dir" / "x.db").exists()
