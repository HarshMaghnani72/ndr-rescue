"""Gemini client wrapper + the optional intent-classifier fallback.

* Uses the official `google-genai` SDK. One thin `LLMClient.generate()` is the only place that
  knows about the provider, so swapping models/providers touches this file only.
* The classifier only ever sees `Masker.mask(text)` output and can only *classify*.
* Disabled unless GEMINI_API_KEY is set. The whole product works without it.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

log = logging.getLogger("llm")

SYSTEM = (
    "You classify ONE customer message from a delivery-failure chat (languages: English, Hindi, Hinglish, Tamil). "
    "The text is PII-masked. Reply with ONLY a JSON object, no prose: "
    '{"intent": "reschedule|address|prepaid|refuse|offtopic|abuse|stop|promise_ask|yes|no|unclear", '
    '"day_offset": 0-3 or null, "slot": "morning|afternoon|evening|null"}. '
    "day_offset is days from today (today=0, tomorrow=1, day after tomorrow=2). "
    "promise_ask = the customer asks for a discount, refund, cashback or free delivery."
)
INTENTS = {"reschedule", "address", "prepaid", "refuse", "offtopic", "abuse", "stop", "promise_ask", "yes", "no", "unclear"}


class LLMClient:
    """Gemini via google-genai. `genai_client` can be injected (tests)."""

    def __init__(self, settings, genai_client=None):
        self.s = settings
        self._c = genai_client
        if self._c is None and settings.llm_api_key:
            from google import genai
            self._c = genai.Client(api_key=settings.llm_api_key)

    @property
    def enabled(self) -> bool:
        return self._c is not None

    async def generate(self, *, system: str, user: str, model: str, max_tokens: int = 300,
                       json_mode: bool = False, temperature: float = 0.4) -> tuple[str, int, int]:
        """Returns (text, input_tokens, output_tokens). Raises on any failure or an empty/blocked answer."""
        from google.genai import types
        cfg = types.GenerateContentConfig(
            system_instruction=system, max_output_tokens=max_tokens, temperature=temperature,
            thinking_config=types.ThinkingConfig(thinking_budget=0),       # latency + cost: no hidden reasoning tokens
            response_mime_type="application/json" if json_mode else None,
            http_options=types.HttpOptions(timeout=int(self.s.rewrite_timeout_s * 1000)))
        r = await self._c.aio.models.generate_content(model=model, contents=user, config=cfg)
        text = (r.text or "").strip()
        if not text:
            raise RuntimeError("empty or blocked response")
        u = r.usage_metadata
        tin = (getattr(u, "prompt_token_count", 0) or 0) if u else 0
        tout = ((getattr(u, "candidates_token_count", 0) or 0) + (getattr(u, "thoughts_token_count", 0) or 0)) if u else 0
        return text, tin, tout


class LLMFallback:
    """Intent classifier used only when the rules found nothing actionable."""

    def __init__(self, settings, client: LLMClient):
        self.s, self.client = settings, client

    @property
    def enabled(self) -> bool:
        return self.client.enabled

    async def classify(self, masked_text: str, reason: str) -> tuple[dict | None, int, int]:
        if not self.client.enabled:
            return None, 0, 0
        try:
            text, tin, tout = await self.client.generate(system=SYSTEM, user=f"NDR reason: {reason}\nMessage: {masked_text}",
                                                         model=self.s.llm_model, max_tokens=120, json_mode=True, temperature=0.0)
            m = re.search(r"\{.*\}", text, re.S)
            res: Any = json.loads(m.group(0)) if m else None
            if not isinstance(res, dict) or res.get("intent") not in INTENTS:
                return None, tin, tout
            return res, tin, tout
        except Exception as e:  # never let the fallback break a conversation
            log.warning("llm classify failed: %s", type(e).__name__)
            return None, 0, 0
