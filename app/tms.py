"""TMS client (M2): retries + jittered backoff, sliding-window rate limiting with a
write reserve, pagination, and idempotent writes.

Key properties
* Never exceeds the per-key limit in ANY rolling 60s window (sliding-window log, not a
  token bucket, so a start-of-minute burst can't trip a 429).
* Low-priority traffic (polling) leaves `reserve` slots free for high-priority traffic
  (customer-facing writes / pincode checks), so a big poll never starves a live chat.
* Every write carries an Idempotency-Key that is *reused across retries* and is
  deterministic (conversation + action + payload), so a lost response, a process
  restart or a double "yes" can never double-book a courier.
"""
from __future__ import annotations

import asyncio
import collections
import logging
import random
import time
from typing import Any, AsyncIterator, Awaitable, Callable

import httpx

log = logging.getLogger("tms")


class TMSError(Exception):
    pass


class TMSClientError(TMSError):
    """Non-retryable 4xx. The TMS understood us and said no (e.g. bad pincode)."""

    def __init__(self, status: int, body: Any):
        super().__init__(f"TMS {status}: {body}")
        self.status = status
        self.body = body


class TMSUnavailable(TMSError):
    """Retries exhausted. The outcome of a write is UNKNOWN: reconcile, don't assume."""


class RateLimiter:
    def __init__(self, per_min: int = 30, safety: int = 2, reserve: int = 8,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self.limit = max(1, per_min - safety)
        self.reserve = min(reserve, self.limit - 1) if self.limit > 1 else 0
        self.window = 60.0
        self._clock, self._sleep = clock, sleep
        self._stamps: collections.deque[float] = collections.deque()
        self._blocked_until = 0.0
        self._lock = asyncio.Lock()

    def _prune(self, now: float) -> None:
        while self._stamps and now - self._stamps[0] >= self.window:
            self._stamps.popleft()

    async def acquire(self, priority: str = "high") -> None:
        cap = self.limit if priority == "high" else self.limit - self.reserve
        cap = max(cap, 1)
        while True:
            async with self._lock:
                now = self._clock()
                self._prune(now)
                if now >= self._blocked_until and len(self._stamps) < cap:
                    self._stamps.append(now)
                    return
                wait = max(self._blocked_until - now,
                           (self.window - (now - self._stamps[0])) if len(self._stamps) >= cap else 0.0)
            await self._sleep(max(wait, 0.05) + 0.01)

    def penalize(self, seconds: float) -> None:
        self._blocked_until = max(self._blocked_until, self._clock() + seconds)


def _items(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in ("items", "data", "ndrs", "results", "events"):
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


class TMSClient:
    def __init__(self, base_url: str, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None,
                 limiter: RateLimiter | None = None, max_retries: int = 6, timeout: float = 10.0,
                 backoff_base: float = 0.5, backoff_cap: float = 20.0,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 rng: Callable[[], float] = random.random,
                 on_attempt: Callable[[dict], None] | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._http = httpx.AsyncClient(base_url=self.base_url, timeout=timeout, transport=transport,
                                       headers={"Authorization": f"Bearer {api_key}"})
        self.limiter = limiter or RateLimiter()
        self.max_retries, self.backoff_base, self.backoff_cap = max_retries, backoff_base, backoff_cap
        self._sleep, self._rng = sleep, rng
        self.on_attempt = on_attempt
        self.stats = collections.Counter()

    async def aclose(self) -> None:
        await self._http.aclose()

    def _backoff(self, attempt: int, retry_after: float | None = None) -> float:
        if retry_after is not None:
            return retry_after + self._rng() * 0.25
        return self._rng() * min(self.backoff_cap, self.backoff_base * (2 ** attempt))  # full jitter

    async def request(self, method: str, path: str, *, params: dict | None = None, json: Any = None,
                      idempotency_key: str | None = None, priority: str = "high",
                      trace: Callable[[dict], None] | None = None) -> Any:
        cb = trace or self.on_attempt
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        last = "no attempt"
        for attempt in range(self.max_retries + 1):
            await self.limiter.acquire(priority)
            self.stats["requests"] += 1
            retry_after: float | None = None
            try:
                resp = await self._http.request(method, path, params=params, json=json, headers=headers)
                code = resp.status_code
                if cb:
                    cb({"method": method, "path": path, "attempt": attempt, "status": code,
                        "idempotency_key": idempotency_key})
                if 200 <= code < 300:
                    if not resp.content:
                        return {}
                    try:
                        return resp.json()
                    except ValueError:
                        last = "non-json 2xx"  # truncated body: treat as retryable
                elif code == 429:
                    self.stats["429"] += 1
                    try:
                        retry_after = float(resp.headers.get("Retry-After", "2"))
                    except ValueError:
                        retry_after = 2.0
                    self.limiter.penalize(retry_after)
                    last = "429"
                elif code in (408, 425) or code >= 500:
                    self.stats["5xx"] += 1
                    last = str(code)
                else:
                    try:
                        body = resp.json()
                    except ValueError:
                        body = resp.text
                    raise TMSClientError(code, body)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                self.stats["transport_errors"] += 1
                last = type(e).__name__
                if cb:
                    cb({"method": method, "path": path, "attempt": attempt, "status": last,
                        "idempotency_key": idempotency_key})
            if attempt < self.max_retries:
                delay = self._backoff(attempt, retry_after)
                log.info("tms retry %s %s attempt=%s last=%s delay=%.2fs", method, path, attempt + 1, last, delay)
                await self._sleep(delay)
        raise TMSUnavailable(f"{method} {path} failed after {self.max_retries + 1} attempts ({last})")

    # ---------------- reads ----------------
    async def ndr_page(self, status: str = "open", page: int = 1, per_page: int = 50, priority: str = "low") -> tuple[list[dict], int | None]:
        data = await self.request("GET", "/v1/ndr", params={"status": status, "page": page, "per_page": per_page}, priority=priority)
        nxt = data.get("next_page") if isinstance(data, dict) else None
        return _items(data), nxt

    async def iter_ndrs(self, status: str = "open", per_page: int = 50, priority: str = "low",
                        max_pages: int = 1000) -> AsyncIterator[dict]:
        page: int | None = 1
        seen_pages = 0
        while page is not None and seen_pages < max_pages:
            items, page = await self.ndr_page(status, page, per_page, priority)
            seen_pages += 1
            for it in items:
                yield it

    async def ndr_by_awb(self, awb: str) -> dict | None:
        data = await self.request("GET", "/v1/ndr", params={"awb": awb}, priority="high")
        items = _items(data)
        if not items and isinstance(data, dict) and data.get("awb"):
            items = [data]
        for it in items:
            if it.get("awb") == awb:
                return it
        return items[0] if items else None

    async def shipment(self, awb: str) -> dict:
        return await self.request("GET", f"/v1/shipments/{awb}", priority="high")

    async def pincode_serviceable(self, pincode: str) -> bool | None:
        """True/False if the TMS says so; None if we could not find out."""
        try:
            data = await self.request("GET", f"/v1/pincodes/{pincode}", priority="high")
        except TMSClientError as e:
            return False if e.status in (404, 422) else None
        except TMSUnavailable:
            return None
        if isinstance(data, dict):
            for k in ("serviceable", "is_serviceable", "valid", "deliverable"):
                if k in data:
                    return bool(data[k])
            st = str(data.get("status", "")).lower()
            if st:
                return st in ("serviceable", "ok", "active", "available")
        return True

    # ---------------- writes (always idempotent) ----------------
    async def reattempt(self, awb: str, date: str, slot: str, note: str, key: str, trace=None) -> Any:
        return await self.request("POST", f"/v1/shipments/{awb}/reattempt",
                                  json={"date": date, "slot": slot, "note": note}, idempotency_key=key, trace=trace)

    async def update_address(self, awb: str, line1: str, landmark: str, city: str, pincode: str, key: str, trace=None) -> Any:
        return await self.request("POST", f"/v1/shipments/{awb}/address",
                                  json={"line1": line1, "landmark": landmark, "city": city, "pincode": pincode},
                                  idempotency_key=key, trace=trace)

    async def set_prepaid(self, awb: str, key: str, trace=None) -> Any:
        return await self.request("POST", f"/v1/shipments/{awb}/payment-mode", json={"mode": "prepaid"}, idempotency_key=key, trace=trace)

    async def mark_rto(self, awb: str, reason: str, key: str, trace=None) -> Any:
        return await self.request("POST", f"/v1/shipments/{awb}/rto", json={"reason": reason}, idempotency_key=key, trace=trace)

    async def opt_out(self, awb: str, key: str, trace=None) -> Any:
        return await self.request("POST", f"/v1/shipments/{awb}/opt-out", json={}, idempotency_key=key, trace=trace)

    async def register_webhook(self, url: str) -> Any:
        return await self.request("POST", "/v1/webhooks", json={"url": url})

    async def create_sandbox_ndr(self, reason_code: str, language: str, customer_name: str) -> Any:
        return await self.request("POST", "/v1/sandbox/ndr",
                                  json={"reason_code": reason_code, "language": language, "customer_name": customer_name})


async def create_sandbox_tenant(base_url: str, name: str = "ndr-rescue", transport=None) -> str:
    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=15, transport=transport) as c:
        for i in range(6):
            r = await c.post("/v1/sandbox/tenants", json={"name": name})
            if r.status_code < 300:
                d = r.json()
                return d.get("api_key") or d.get("key") or d.get("token")
            await asyncio.sleep(min(8, 0.5 * 2 ** i))
    raise TMSUnavailable("could not create sandbox tenant")


class TMSPool:
    """One client + one limiter per API key (the limit is per key)."""

    def __init__(self, settings, transport: httpx.AsyncBaseTransport | None = None,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self.s, self.transport, self.sleep = settings, transport, sleep
        self._clients: dict[str, TMSClient] = {}

    def get(self, api_key: str) -> TMSClient:
        c = self._clients.get(api_key)
        if c is None:
            limiter = RateLimiter(self.s.tms_rate_per_min, self.s.tms_rate_safety, self.s.tms_reserve_for_writes, sleep=self.sleep)
            c = TMSClient(self.s.tms_base_url, api_key, transport=self.transport, limiter=limiter,
                          max_retries=self.s.tms_max_retries, timeout=self.s.tms_timeout_s,
                          backoff_base=self.s.tms_backoff_base_s, backoff_cap=self.s.tms_backoff_cap_s, sleep=self.sleep)
            self._clients[api_key] = c
        return c

    async def aclose(self) -> None:
        for c in self._clients.values():
            await c.aclose()
