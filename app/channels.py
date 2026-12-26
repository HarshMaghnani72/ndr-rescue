"""Optional Twilio adapters for WhatsApp messaging and outbound voice."""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import logging

import httpx

from .store import Store

log = logging.getLogger("channels")


def e164(phone: str | None) -> str:
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if len(digits) == 10:
        return "+91" + digits
    if digits and not (phone or "").strip().startswith("+"):
        return "+" + digits
    return phone or ""


def whatsapp_address(phone: str | None) -> str:
    return "whatsapp:" + e164(phone)


class TwilioChannel:
    def __init__(self, settings, store: Store):
        self.s, self.store = settings, store
        self.base = f"https://api.twilio.com/2010-04-01/Accounts/{settings.twilio_account_sid}"

    @property
    def configured(self) -> bool:
        return bool(self.s.twilio_account_sid and self.s.twilio_auth_token)

    @property
    def whatsapp_enabled(self) -> bool:
        return self.configured and bool(self.s.twilio_whatsapp_from)

    @property
    def voice_enabled(self) -> bool:
        return self.configured and bool(self.s.twilio_voice_from)

    async def _post(self, path: str, data: dict[str, str]) -> dict:
        async with httpx.AsyncClient(timeout=self.s.twilio_timeout_s) as client:
            response = await client.post(self.base + path, data=data,
                                         auth=(self.s.twilio_account_sid, self.s.twilio_auth_token))
        if response.status_code >= 300:
            raise RuntimeError(f"Twilio {response.status_code}")
        return response.json()

    async def send_whatsapp(self, to: str, body: str) -> str:
        result = await self._post("/Messages.json", {
            "From": self.s.twilio_whatsapp_from, "To": whatsapp_address(to), "Body": body,
        })
        return str(result.get("sid", ""))

    async def deliver_pending(self, conv: dict) -> int:
        if not self.whatsapp_enabled or conv.get("channel") != "whatsapp":
            return 0
        sent = 0
        for message in self.store.unsent_outbound(conv["id"], "twilio_whatsapp"):
            sid = await self.send_whatsapp(conv.get("phone", ""), message["text"])
            self.store.mark_channel_sent("twilio_whatsapp", message["id"], sid)
            sent += 1
        return sent

    def voice_twiml(self, conv: dict) -> str:
        lang = conv.get("language") or "en"
        voice_lang = {"hi": "hi-IN", "ta": "ta-IN"}.get(lang, "en-IN")
        text = {
            "hi": "नमस्ते। Dellivery आपके ऑर्डर की डिलीवरी के बारे में संपर्क कर रहा है। कृपया चैट पर जवाब दें। धन्यवाद।",
            "ta": "வணக்கம். Dellivery உங்கள் ஆர்டர் டெலிவரி பற்றி தொடர்பு கொள்கிறது. தயவுசெய்து அரட்டையில் பதிலளிக்கவும். நன்றி.",
            "hinglish": "Namaste. Dellivery aapke order ki delivery ke baare mein contact kar raha hai. Kripya chat par jawab dein. Dhanyavaad.",
        }.get(lang, "Hello. Dellivery is calling about your delivery. Please reply in the chat. Thank you.")
        # Let Twilio choose its supported default voice for the requested language;
        # named voices vary by account/region (especially for Tamil).
        return f'<Response><Say language="{voice_lang}">{html.escape(text)}</Say></Response>'

    async def place_voice_call(self, conv: dict) -> str:
        result = await self._post("/Calls.json", {
            "From": e164(self.s.twilio_voice_from), "To": e164(conv.get("phone")),
            "Twiml": self.voice_twiml(conv),
        })
        return str(result.get("sid", ""))

    def valid_signature(self, url: str, params: dict[str, str], signature: str | None) -> bool:
        if not self.s.twilio_validate_signature or not self.s.twilio_auth_token:
            return True
        data = url + "".join(k + params[k] for k in sorted(params))
        expected = base64.b64encode(hmac.new(self.s.twilio_auth_token.encode(), data.encode(), hashlib.sha1).digest()).decode()
        return bool(signature) and hmac.compare_digest(expected, signature)
