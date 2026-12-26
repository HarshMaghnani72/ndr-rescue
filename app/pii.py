"""PII masking for LLM prompts and logs (M6).

Rules of the road:
* The deterministic NLU core never sends anything to a third party.
* The optional LLM fallback only ever sees `Masker.mask(text)` output.
* A logging filter masks phones/emails/pincodes in every log line, and the app
  logs ids (conversation id, AWB), never message bodies.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
from typing import Iterable

PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PIN_RE = re.compile(r"(?<!\d)\d{6}(?!\d)")
NUM_RE = re.compile(r"\d{3,}")

_DEV = str.maketrans("०१२३४५६७८९", "0123456789")
_TAM = str.maketrans("௦௧௨௩௪௫௬௭௮௯", "0123456789")


def ascii_digits(text: str) -> str:
    return text.translate(_DEV).translate(_TAM)


def mask_phone(phone: str | None) -> str:
    d = re.sub(r"\D", "", phone or "")
    if len(d) < 4:
        return "XXXXXX"
    return "X" * (len(d) - 2) + d[-2:]


def mask_pin(pin: str | None) -> str:
    return (pin[:2] + "****") if pin and len(pin) >= 3 else "******"


def tenant_phone_hash(secret: str, tenant_id: str, phone: str) -> str:
    digits = re.sub(r"\D", "", phone)[-10:]
    return hmac.new(secret.encode(), f"{tenant_id}:{digits}".encode(), hashlib.sha256).hexdigest()


def tenant_id_for(api_key: str) -> str:
    return hashlib.sha256((api_key or "").encode()).hexdigest()[:12]


class Masker:
    """Mask free text before it leaves our boundary."""

    def __init__(self, names: Iterable[str] = (), extra: Iterable[str] = ()):
        toks: list[str] = []
        for n in names:
            toks += [p for p in re.split(r"\s+", n or "") if len(p) >= 2]
        for e in extra:
            if e and len(e) >= 3:
                toks.append(e)
                toks += [p for p in re.split(r"[\s,]+", e) if len(p) >= 4 and not p.isdigit()]
        self._tokens = sorted(set(toks), key=len, reverse=True)

    def mask(self, text: str) -> str:
        t = ascii_digits(text or "")
        for tok in self._tokens:  # names / known address text first, before digits are blanked
            t = re.sub(re.escape(tok), "[X]", t, flags=re.IGNORECASE)
        t = EMAIL_RE.sub("[EMAIL]", t)
        t = PHONE_RE.sub("[PHONE]", t)
        t = PIN_RE.sub("[PIN]", t)
        t = NUM_RE.sub("[NUM]", t)
        return t


class PIIFilter(logging.Filter):
    """Masks PII in any log record that slips through."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # pragma: no cover
            return True
        msg = EMAIL_RE.sub("[EMAIL]", msg)
        msg = PHONE_RE.sub("[PHONE]", msg)
        msg = PIN_RE.sub("[PIN]", msg)
        if msg != record.getMessage():  # only touch records that actually contained PII
            record.msg, record.args = msg, ()
        return True


def install_log_filter() -> None:
    root = logging.getLogger()
    f = PIIFilter()
    root.addFilter(f)
    for h in root.handlers:
        h.addFilter(f)
    for name in ("uvicorn.error", "httpx"):
        logging.getLogger(name).addFilter(f)
