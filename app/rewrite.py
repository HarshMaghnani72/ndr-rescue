"""Fluent-reply layer: lets an LLM *phrase* audited templates naturally, never decide anything.

Trust boundary (every step is enforced in code, not by prompting alone):
 1. Agent logic picks the template and every fact. The model only rephrases the sentence.
 2. Before sending, all PII and facts (name, brand, item, address, dates, slots, every digit) are
    swapped for opaque «TOKENS»; the customer's last message is passed through `Masker`.
 3. The model's output is *validated*: same token set, right script, no money/promise wording, no
    new digits, question preserved, sane length. Any failure -> fall back to the audited template.
 4. Legal/status messages are never rewritten: first-contact template, reminder, STOP ack,
    abuse close, the "no money promises" reply, address confirmation, and "noted / failed" notices.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from . import i18n
from .pii import Masker

log = logging.getLogger("rewrite")

NO_REWRITE = {None, "reminder", "stop_ack", "abuse_close", "no_promise", "confirm_address", "write_pending",
              "write_rejected", "already_done", "not_allowed", "human_joined"}
SLOT_KEYS = {"confirm_reattempt", "done_reattempt", "done_reattempt_prepaid", "ask_day"}

TOKEN_RE = re.compile(r"«([A-Z]+\d*)»")
CHOICE_RE = re.compile(r"\([^()]*/[^()]*\)")
BAD_WORDS = re.compile(
    r"refund|discount|cash ?back|coupon|voucher|free\b|complimentary|% ?off|\d ?%|guarantee|promise|"
    r"छूट|डिस्काउंट|रिफंड|पैसे वापस|मुफ्त|मुफ़्त|गारंटी|वादा|कैशबैक|"
    r"தள்ளுபடி|இலவச|ரீஃபண்ட்|பணம் திரும்ப|உத்தரவாத|வாக்குறுதி|vaada|vaade", re.I)
TAMIL, DEVA = re.compile(r"[\u0B80-\u0BFF]"), re.compile(r"[\u0900-\u097F]")

LANG_NAME = {"en": "English", "hi": "Hindi in Devanagari script", "hinglish": "Hinglish (Hindi written in Roman/Latin letters, as people type on WhatsApp)",
             "ta": "Tamil in Tamil script"}
STYLE = {
    "hi": "Natural spoken Hindi with 'आप'. Prefer everyday words over Sanskritised ones. Keep it warm and short.",
    "hinglish": "Natural Hinglish as real WhatsApp users write it: Roman Hindi mixed with common English words. Polite 'aap'.",
    "ta": "Natural, polite spoken-standard Tamil in Tamil script ('நீங்கள்'). Avoid stiff literary Tamil and avoid word-for-word translation of English.",
    "en": "Clear, warm, simple Indian-English customer-service tone.",
}
SYSTEM = (
    "You polish one short customer-service WhatsApp message for a courier company. You are a copy editor, not a decision maker.\n"
    "HARD RULES:\n"
    "- Output ONLY the rewritten message. No quotes, no explanation, no emojis.\n"
    "- Keep every «TOKEN» exactly as written, spelled identically. Use each at least once. Never invent new tokens, digits, dates, times, links or numbers.\n"
    "- Keep the same meaning, the same questions and the same options. Do not add information, offers, apologies that imply fault, or follow-up promises.\n"
    "- NEVER mention or hint at discounts, refunds, cashback, coupons, free anything, compensation, or any guarantee.\n"
    "- Do not change the status: a question stays a question; a message that says something is 'done' or 'to confirm' must keep that exact status.\n"
    "- Write in the requested language and script only. Mirror the customer's register (formal vs casual) from their last message if given.\n"
    "- Same length or shorter. One to three short sentences."
)


@dataclass
class RewriteResult:
    text: str
    used: bool
    reason: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    template: str = ""


@dataclass
class Tokenized:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)


def _date_regex(lang: str) -> re.Pattern:
    wd = "|".join(re.escape(x) for x in i18n.WEEKDAY[lang])
    mo = "|".join(re.escape(x) for x in i18n.MONTH[lang])
    rel = "|".join(re.escape(x) for x in i18n.REL[lang].values())
    return re.compile(rf"(?:{wd}), \d{{1,2}} (?:{mo})(?: \((?:{rel})\))?")


def tokenize(text: str, key: str | None, lang: str, known: dict[str, str]) -> Tokenized:
    mapping: dict[str, str] = {}
    t = text

    def put(prefix: str, val: str) -> str:
        for tk, v in mapping.items():
            if v == val and re.fullmatch(prefix + r"\d*", tk):
                return f"«{tk}»"
        n = sum(1 for k in mapping if re.fullmatch(prefix + r"\d*", k))
        tk = f"{prefix}{n + 1}" if (prefix == "N" or n) else prefix
        mapping[tk] = val
        return f"«{tk}»"

    t = CHOICE_RE.sub(lambda m: put("CHOICE", m.group(0)), t)
    for tk, val in sorted(known.items(), key=lambda kv: -len(kv[1] or "")):
        if val and len(val) >= 2:
            t = re.sub(rf"(?<![\w«]){re.escape(val)}(?![\w»])", put(tk, val), t)
    t = _date_regex(lang if lang in i18n.LANGS else "en").sub(lambda m: put("DATE", m.group(0)), t)
    if key in SLOT_KEYS:
        slots = "|".join(re.escape(x) for x in i18n.SLOT[lang if lang in i18n.LANGS else "en"].values())
        t = re.sub(rf"(?<![\w«])(?:{slots})(?![\w»])", lambda m: put("SLOT", m.group(0)), t)
    t = re.sub(r"«[A-Z]+\d*»|\d+", lambda m: m.group(0) if m.group(0).startswith("«") else put("N", m.group(0)), t)
    return Tokenized(t, mapping)


def detokenize(text: str, mapping: dict[str, str]) -> str:
    return TOKEN_RE.sub(lambda m: mapping.get(m.group(1), m.group(0)), text)


def validate(orig: str, new: str, lang: str) -> str | None:
    """Return a rejection reason, or None if the rewrite is acceptable."""
    if not new or "\n\n\n" in new:
        return "empty"
    if set(TOKEN_RE.findall(orig)) != set(TOKEN_RE.findall(new)):
        return "token_mismatch"
    bare = TOKEN_RE.sub("", new)
    if re.search(r"\d", bare):
        return "new_digits"
    if re.search(r"https?://|www\.", new):
        return "link"
    if BAD_WORDS.search(new):
        return "money_or_promise_wording"
    if ("?" in orig or "？" in orig) and "?" not in new:
        return "question_lost"
    if len(new) > 1.6 * len(orig) + 40:
        return "too_long"
    letters = re.findall(r"[^\W\d_]", bare)
    if lang == "ta":
        if not letters or len(TAMIL.findall(bare)) / len(letters) < 0.5:
            return "wrong_script"
    elif lang == "hi":
        if not letters or len(DEVA.findall(bare)) / len(letters) < 0.5:
            return "wrong_script"
    elif TAMIL.search(bare) or DEVA.search(bare):
        return "wrong_script"
    return None


class Rewriter:
    def __init__(self, settings, client):
        self.s, self.client = settings, client

    @property
    def enabled(self) -> bool:
        return bool(self.client and self.client.enabled) and self.s.rewrite_enabled

    def eligible(self, key: str | None) -> bool:
        return self.enabled and key not in NO_REWRITE

    async def rewrite(self, text: str, key: str | None, lang: str, tone: str, known: dict[str, str],
                      last_customer: str, masker: Masker) -> RewriteResult:
        if not self.eligible(key):
            return RewriteResult(text, False, "not_eligible")
        tok = tokenize(text, key, lang, known)
        prompt = (f"Language: {LANG_NAME.get(lang, 'English')}\nStyle: {STYLE.get(lang, STYLE['en'])}\nBrand tone: {tone}\n"
                  f"Customer's last message (masked): {masker.mask(last_customer)[:300] or '(none)'}\n"
                  f"Message purpose: {key}\n\nMessage to rewrite:\n{tok.text}")
        try:
            out, tin, tout = await self.client.generate(system=SYSTEM, user=prompt, model=self.s.rewrite_model, max_tokens=300)
        except Exception as e:
            log.warning("rewrite call failed: %s", type(e).__name__)
            return RewriteResult(text, False, "llm_error")
        out = out.strip().strip("`\"“”")
        why = validate(tok.text, out, lang)
        if why:
            return RewriteResult(text, False, why, tin, tout)
        return RewriteResult(detokenize(out, tok.mapping), True, "", tin, tout, template=text)
