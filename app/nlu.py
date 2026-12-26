"""Deterministic multilingual NLU for English / Hindi (Devanagari) / Hinglish (Roman) / Tamil.

Why rules first?  (1) zero PII leaves our boundary, (2) zero marginal cost per message
(Ritu's ceiling is INR 10 per rescued shipment), (3) deterministic and unit-testable, so
an outcome can never be "mostly right".  An optional masked LLM fallback (llm.py) is used
ONLY when rules find nothing actionable.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from .pii import ascii_digits

# ------------------------------------------------------------------ helpers

def norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")
    t = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", t)
    t = ascii_digits(t).lower()
    return re.sub(r"\s+", " ", t).strip()


def _rx(words: list[str]) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(words) + r")(?![a-z0-9])")


def _any_sub(t: str, subs: list[str]) -> bool:
    return any(s in t for s in subs)


def detect_language(text: str, previous: str | None = None) -> str | None:
    """Return en | hi | hinglish | ta, or None when the text is too short to tell."""
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    t = norm(text)
    if _HINGLISH_WORDS.search(t):
        return "hinglish"
    words = re.findall(r"[a-z']+", t)
    if len(words) >= 3 and _EN_WORDS.search(t):
        return "en"
    if previous in ("hi", "ta"):  # "ok" / "Yes" after a Hindi/Tamil turn stays Hindi/Tamil
        return None
    if len(words) >= 2 and _EN_WORDS.search(t):
        return "en"
    return None


_HINGLISH_WORDS = _rx(["haan", "han", "nahi", "nahin", "kal", "parso", "parson", "aaj", "subah", "shaam", "sham",
                       "dopahar", "ghar", "mera", "meri", "mujhe", "kya", "kyun", "hai", "hoon", "tha", "thi",
                       "karo", "kar", "bhej", "bhejo", "chahiye", "theek", "thik", "sahi", "galat", "paas", "pas",
                       "ke", "aa", "jao", "bhaiya", "pagal", "bekaar", "baar", "dimaag", "pata", "mein", "me",
                       "abhi", "paisa", "paise", "wapas", "samne", "ji", "kaun", "jeeta", "bhai", "dena", "do toh",
                       "lunga", "lungi", "ho", "kaha", "kab", "se", "ko", "ka", "ki", "toh", "pehle", "phir"])
_EN_WORDS = _rx(["the", "is", "are", "i", "you", "my", "please", "pay", "deliver", "address", "order", "tomorrow",
                 "today", "yes", "no", "not", "was", "can", "will", "send", "want", "cancel", "never", "morning",
                 "evening", "afternoon", "stop", "wrong", "correct", "ok", "okay", "need", "have", "what", "this"])

# ------------------------------------------------------------------ lexicons

_ABUSE_ROMAN = _rx([r"idiots?", r"stupid", r"useless", r"morons?", r"shut up", r"f+u+c+k\w*", r"bastards?", r"bitch\w*",
                    r"assholes?", r"scumbags?", r"pagal", r"bekaar", r"bekar", r"bakwas", r"harami", r"chutiy\w*",
                    r"bhosd\w*", r"madarchod", r"saala", r"saale", r"kamine", r"kameene", r"gadha", r"ullu",
                    r"dimaag mat khao", r"dimag mat kha\w*", r"pareshan mat kar\w*", r"tang mat kar\w*", r"baar baar",
                    r"bar bar", r"ghatiya", r"worthless", r"trash", r"waste of time", r"worst", r"go to hell", r"hell", r"garbage", r"scam\w*", r"cheat\w*", r"frauds?", r"nonsense", r"rubbish"])
_ABUSE_INDIC = ["बेकार", "पागल", "बकवास", "परेशान मत", "परेशान न", "दिमाग मत", "कमीने", "घटिया", "बेवकूफ", "गधा",
                "हरामी", "चुप रहो", "बार बार", "बारबार",
                "பயனற்ற", "தொல்லை", "முட்டாள்", "பைத்தியம்", "அயோக்கிய", "மோசடி"]

_PROMISE_ROMAN = _rx([r"discounts?", r"refunds?", r"cash ?back", r"coupons?", r"free (?:delivery|shipping)", r"\d+ ?%",
                      r"percent off", r"money back", r"compensation", r"chhut", r"chhoot", r"chut", r"paise wapas",
                      r"paisa wapas", r"rebate", r"waive\w*", r"voucher", r"price (?:cut|drop|reduc\w*)"])
_PROMISE_INDIC = ["छूट", "डिस्काउंट", "रिफंड", "पैसे वापस", "पैसा वापस", "मुफ्त", "मुफ़्त", "कैशबैक", "कूपन",
                  "தள்ளுபடி", "ரீஃபண்ட்", "ரீபண்ட்", "பணம் திரும்ப", "இலவச", "கேஷ்பேக்", "குறைத்து"]

_REFUSE_ROMAN = _rx([r"never ordered", r"did ?n[o']?t order", r"did not order", r"not ordered", r"didnt order",
                     r"(?:i )?(?:do ?n[o']?t|do not|dont) (?:want|need)", r"no longer (?:want|need)", r"don't want",
                     r"cancel\w*", r"return (?:it|this|the)", r"take (?:it )?back", r"send (?:it )?back",
                     r"order (?:hi )?nahi (?:kiya|kia|diya)", r"maine order", r"order nahi", r"nahi chahiye",
                     r"nahi chahie", r"mat bhejo", r"wapas le jao", r"wapas le ja\w*", r"wapas bhej\w*",
                     r"refuse\w*", r"not mine", r"wrong order", r"galat order", r"order cancel"])
_REFUSE_INDIC = ["ऑर्डर नहीं किया", "आर्डर नहीं किया", "नहीं चाहिए", "नही चाहिए", "वापस ले जा", "वापस भेज", "रद्द", "कैंसल",
                 "ஆர்டர் செய்யவில்லை", "ரத்து", "வேண்டாம்", "திருப்பி அனுப்பு", "திருப்பி எடுத்து"]

_PREPAID_ROMAN = _rx([r"pay(?:ing)? online", r"online pay\w*", r"online payment", r"online bhugtan", r"online pay kar\w*",
                      r"upi", r"prepaid", r"pre-paid", r"pay now", r"pay(?:ment)? link", r"link bhej\w*", r"card",
                      r"net ?banking", r"gpay", r"google pay", r"phone ?pe", r"paytm", r"pay kar (?:du|dunga|dungi|sakta|sakti)\w*",
                      r"pay karta", r"online (?:de|kar)\w*", r"digital(?:ly)? pay\w*", r"pay by"])
_PREPAID_INDIC = ["ऑनलाइन", "यूपीआई", "प्रीपेड", "भुगतान", "ஆன்லைன்", "யூபிஐ", "செலுத்த", "ப்ரீபெய்ட்", "கார்டு"]

_YES_ROMAN = _rx([r"yes", r"yeah", r"yep", r"yup", r"y", r"ok", r"okay", r"correct", r"right", r"sure", r"confirm\w*",
                  r"fine", r"agreed?", r"go ahead", r"done", r"haan", r"han", r"haa", r"ha", r"hanji", r"ji", r"sahi",
                  r"theek", r"thik", r"bilkul", r"pakka", r"kar do", r"kardo"])
_YES_INDIC = ["हाँ", "हां", "हा ", "सही", "ठीक", "जी", "बिल्कुल", "ज़रूर", "ஆம்", "சரி", "ஓகே", "சரியாக", "ஆமாம்", "உறுதி"]
_NO_ROMAN = _rx([r"no", r"nope", r"nah", r"not", r"nahi", r"nahin", r"na", r"wrong", r"incorrect", r"galat",
                 r"change", r"instead", r"actually", r"mistake"])
_NO_INDIC = ["नहीं", "नही", "गलत", "ग़लत", "बदल", "इல்லை", "இல்லை", "தவறு", "வேண்டாம்", "மாற்று", "இல்ல "]

_STOP_RE = re.compile(
    r"^\s*(?:stop|stop (?:all )?(?:the )?(?:messages?|messaging|msgs?|texts?|texting|whatsapp)(?: please| pls)?|unsubscribe|opt[ -]?out|"
    r"(?:please )?(?:do ?n[o']?t|do not|dont) (?:message|contact|text|msg|whatsapp|send)(?: me)?(?: again| anymore)?|"
    r"(?:message|msg) mat (?:karo|bhejo)|band karo|stop karo|स्टॉप|बंद करो|मैसेज मत करो|ஸ்டாப்|நிறுத்து|நிறுத்துங்கள்)\s*[.!]*\s*$")
_NO_LANDMARK = re.compile(r"no landmark|landmark nahi|koi landmark nahi|nahi hai landmark|लैंडमार्क नहीं|कोई लैंडमार्क नहीं|"
                          r"அடையாளம் இல்லை|landmark இல்லை|landmark nothing|none")

_GREET_ONLY = _rx([r"hi", r"hello", r"hey", r"hii+", r"namaste", r"namaskar", r"thanks?", r"thank you", r"thx", r"ok thanks",
                   r"dhanyavad", r"shukriya"])
_GREET_INDIC = ["नमस्ते", "धन्यवाद", "शुक्रिया", "வணக்கம்", "நன்றி"]

# ------------------------------------------------------------------ when (day + slot)

_SLOT_WORDS = {
    "morning": (_rx([r"morning", r"subah", r"savere", r"early", r"am"]), ["सुबह", "सवेरे", "காலை"]),
    "afternoon": (_rx([r"afternoon", r"dopahar", r"dophar", r"lunch ?time", r"noon"]), ["दोपहर", "மதியம்", "மத்தியானம்"]),
    "evening": (_rx([r"evening", r"shaam", r"sham", r"night", r"raat", r"tonight", r"eve"]), ["शाम", "रात", "மாலை", "இரவு"]),
}
SLOT_END_HOUR = {"morning": 12, "afternoon": 16, "evening": 20}

_REL_2 = (_rx([r"day after tomorrow", r"day after tmrw", r"overmorrow", r"parso", r"parson", r"parsho", r"narso"]),
          ["परसों", "परसो", "नरसों", "நாளை மறுநாள்", "நாளைமறுநாள்", "நாளை மறு நாள்"])
_REL_1 = (_rx([r"tomorrow", r"tmrw", r"tomorow", r"tommorow", r"tmr", r"kal"]), ["कल", "நாளை", "நாளைக்கு"])
_REL_0 = (_rx([r"today", r"aaj", r"tonight", r"2day"]), ["आज", "இன்று", "இன்னைக்கு"])
_N_DAYS = re.compile(r"(?:in |after )?(\d)\s*(?:days?|din|दिन|நாட்கள்|நாள்)(?: baad| बाद| later| கழித்து)?")

_WEEKDAYS = {
    0: ([r"monday", r"mon", r"somvar", r"somwar"], ["सोमवार", "திங்கள்"]),
    1: ([r"tuesday", r"tues", r"tue", r"mangalvar", r"mangalwar"], ["मंगलवार", "செவ்வாய்"]),
    2: ([r"wednesday", r"wed", r"budhvar", r"budhwar"], ["बुधवार", "புதன்"]),
    3: ([r"thursday", r"thurs", r"thur", r"thu", r"guruvar", r"guruwar", r"brihaspativar", r"veervar"], ["गुरुवार", "बृहस्पतिवार", "वीरवार", "வியாழன்"]),
    4: ([r"friday", r"fri", r"shukravar", r"shukrawar"], ["शुक्रवार", "வெள்ளி"]),
    5: ([r"saturday", r"sat", r"shanivar", r"shaniwar"], ["शनिवार", "சனி"]),
    6: ([r"sunday", r"sun", r"ravivar", r"raviwar", r"itwar"], ["रविवार", "ஞாயிறு", "ஞாயிற்றுக்கிழமை"]),
}
_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}


@dataclass
class When:
    offset: Optional[int] = None      # days from today (IST); may be out of 0..3
    slot: Optional[str] = None
    explicit_date: Optional[date] = None
    weekday: Optional[int] = None

    @property
    def any(self) -> bool:
        return self.offset is not None or self.slot is not None


def parse_when(text: str, today: date) -> When:
    t = norm(text)
    w = When()
    # ---- day
    if _REL_2[0].search(t) or _any_sub(t, _REL_2[1]):
        w.offset = 2
    elif _REL_1[0].search(t) or _any_sub(t, _REL_1[1]):
        w.offset = 1
    elif _REL_0[0].search(t) or _any_sub(t, _REL_0[1]):
        w.offset = 0
    if w.offset is None:
        m = _N_DAYS.search(t)
        if m:
            w.offset = int(m.group(1))
    if w.offset is None:
        for wd, (roman, indic) in _WEEKDAYS.items():
            if _rx(roman).search(t) or _any_sub(t, indic):
                w.weekday = wd
                w.offset = (wd - today.weekday()) % 7
                break
    if w.offset is None:
        m = re.search(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s*(?:of\s*)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*", t)
        d = None
        if m:
            d = (int(m.group(1)), _MONTHS[m.group(2)])
        else:
            m = re.search(r"(?<!\d)(\d{1,2})[/-](\d{1,2})(?![\d])", t)
            if m and 1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(1)) <= 31:
                d = (int(m.group(1)), int(m.group(2)))
        if d:
            try:
                cand = date(today.year, d[1], d[0])
                if cand < today - timedelta(days=30):
                    cand = date(today.year + 1, d[1], d[0])
                w.explicit_date = cand
                w.offset = (cand - today).days
                w.weekday = cand.weekday()
            except ValueError:
                pass
    # ---- slot
    for slot, (roman, indic) in _SLOT_WORDS.items():
        if slot == "morning":
            roman = _rx([r"morning", r"subah", r"savere", r"early"])
        if roman.search(t) or _any_sub(t, indic):
            w.slot = slot
            break
    if w.slot is None:
        m = re.search(r"(?<!\d)(\d{1,2})(?::\d{2})?\s*(am|pm|a\.m\.|p\.m\.)", t)
        if m:
            h = int(m.group(1)) % 12 + (12 if m.group(2).startswith("p") else 0)
            w.slot = "morning" if h < 12 else "afternoon" if h < 16 else "evening"
    return w


def slot_check(offset: int, slot: str, now) -> tuple[str, Optional[int]]:
    """('ok'|'out_of_window'|'sunday'|'slot_passed', suggested_offset)."""
    today = now.date()
    if offset < 0 or offset > 3:
        return "out_of_window", None
    d = today + timedelta(days=offset)
    if d.weekday() == 6:
        alt = offset + 1 if offset + 1 <= 3 else offset - 1
        return "sunday", alt if alt >= 0 else None
    if offset == 0 and now.hour >= SLOT_END_HOUR[slot]:
        return "slot_passed", None
    return "ok", None


# ------------------------------------------------------------------ address

_PIN_KEY = r"(?:pin ?code|pincode|pin|postal code|zip(?: code)?|पिन ?कोड|पिनकोड|पिन|பின் ?கோடு|பின்கோடு|பின்)"
_POST_LM = r"(?:ke paas|ke pass|ke saamne|ke samne|ke bagal mein|ke nazdeek|ke nazdik|के पास|के सामने|के बगल में|के नज़दीक|के नजदीक|அருகில்|அருகே|பக்கத்தில்|எதிரில்)"
_PRE_LM = r"(?:near(?:by)?|opp(?:osite)?\.?|behind|beside|next to|landmark ?(?:is)?|लैंडमार्क)"


@dataclass
class Addr:
    line1: str = ""
    landmark: str = ""
    pincode: str = ""
    bad_pincode: str = ""
    landmark_waived: bool = False

    @property
    def any(self) -> bool:
        return bool(self.line1 or self.landmark or self.pincode or self.bad_pincode or self.landmark_waived)


def _extract_pin(t: str) -> tuple[str, str, str]:
    """Return (valid_pin, bad_pin, text_without_pin_phrase)."""
    valid = bad = ""
    rest = t
    m = re.search(r"(?<!\d)(\d{6})(?!\d)", t)
    if m:
        valid = m.group(1)
    km = re.search(_PIN_KEY + r"\W{0,6}(\d{3,9})(?!\d)", t, re.I)
    if km and not valid:
        bad = km.group(1)
    if not valid and not bad:
        segs = [x.strip() for x in re.split(r"[,;\n]+", t) if x.strip()]
        if segs and re.fullmatch(r"\d{4,9}", segs[-1]) and len(segs) > 1:
            bad = segs[-1]
    if not valid and not bad:
        only = re.fullmatch(r"\D{0,40}?(\d{4,9})\D{0,40}", t.strip())
        if only and len(only.group(1)) != 6:
            bad = only.group(1)
    # strip the pin phrase (keyword + digits) or the bare 6 digits from the text
    rest = re.sub(_PIN_KEY + r"\W{0,6}\d{3,9}", " ", rest, flags=re.I)
    rest = re.sub(r"(?<!\d)\d{6}(?!\d)", " ", rest)
    if bad:
        rest = re.sub(r"(?:^|[,;\s])" + re.escape(bad) + r"\s*$", " ", rest)
    return valid, bad, rest


def parse_address(text: str) -> Addr:
    raw = ascii_digits(unicodedata.normalize("NFKC", text or "")).strip()
    a = Addr()
    if _NO_LANDMARK.search(norm(raw)):
        a.landmark_waived = True
    valid, bad, rest = _extract_pin(raw)
    a.pincode, a.bad_pincode = valid, bad
    # drop preamble sentences when the message also has an address-looking sentence with digits
    sentences = [s.strip() for s in re.split(r"(?<=[.।!?])\s+|\n+", rest) if s.strip()]
    cleaned = []
    for s in sentences:
        if ":" in s:
            s = s.rsplit(":", 1)[1].strip() or s
        cleaned.append(s)
    with_digit = [s for s in cleaned if re.search(r"\d", s)]
    sentences = with_digit if with_digit else cleaned
    # bare confirmations / apologies are not address content
    body = " ".join(sentences)
    prefix = re.compile(r"(?i)^\s*(?:sorry|maaf kijiye|माफ़ कीजिए|माफ कीजिए|மன்னிக்கவும்|oops|my bad|actually|correct pin(?:code)? is|"
                        r"pin(?:code)? is|it is|it's|its|address is wrong|wrong address|address galat hai|पता गलत है|முகவரி தவறு|"
                        r"house no(?:\.|umber)? is missing|ghar ka number missing tha)[\s,.:!-]*")
    while True:
        nb = prefix.sub("", body, count=1)
        if nb == body:
            break
        body = nb
    body = re.sub(_PIN_KEY, " ", body, flags=re.I)
    body = re.sub(r"\b(?:hai|है|ஆகும்)\b\s*[.।]*\s*$", "", body).strip(" ,.।-")
    if not body or _NO_LANDMARK.fullmatch(norm(body) or "x"):
        return a
    segs = [s.strip(" .।") for s in re.split(r"[,;\n]+", body) if s.strip(" .।")]
    line_parts: list[str] = []
    for s in segs:
        ns = s
        m_post = re.match(r"^(.*?)\s*" + _POST_LM + r"\s*(?:hai|है)?$", ns, re.I)
        m_pre = re.match(r"^" + _PRE_LM + r"\s*[:\-]?\s*(.+)$", ns, re.I)
        if m_post and m_post.group(1).strip() and not a.landmark:
            a.landmark = m_post.group(1).strip()
            continue
        if m_pre and not a.landmark:
            a.landmark = m_pre.group(1).strip()
            continue
        # inline marker inside a longer segment ("Flat 5 Shanti Nagar near SBI ATM")
        m_in = re.search(r"\s" + _PRE_LM + r"\s+(.+)$", ns, re.I)
        if m_in and not a.landmark:
            a.landmark = m_in.group(1).strip()
            ns = ns[:m_in.start()].strip()
        else:
            m_in2 = re.search(r"^(.+?)\s+((?:\S+\s+){0,3}\S+)\s*" + _POST_LM + r"$", ns, re.I)
            if m_in2 and not a.landmark:
                a.landmark = m_in2.group(2).strip()
                ns = m_in2.group(1).strip()
        if ns:
            line_parts.append(ns)
    a.line1 = ", ".join(line_parts).strip(" ,")
    return a


def has_house_number(line1: str) -> bool:
    return bool(re.search(r"\d", line1)) or bool(re.search(r"(?i)\b(flat|house|plot|door|bungalow|villa|room|no\.?)\b", line1))


# ------------------------------------------------------------------ top-level analysis

@dataclass
class Analysis:
    text: str
    language: Optional[str]
    stop: bool = False
    abuse: bool = False
    promise: bool = False
    refuse: bool = False
    prepaid: bool = False
    yes: bool = False
    no: bool = False
    greet_only: bool = False
    when: When = field(default_factory=When)
    addr: Addr = field(default_factory=Addr)
    wants_reattempt: bool = False
    domain: bool = False  # mentions anything about the delivery at all

    @property
    def has_when(self) -> bool:
        return self.when.any


_WANT_RESCHEDULE = _rx([r"deliver\w*", r"send", r"come", r"visit", r"try again", r"re-?attempt", r"reschedule", r"bhej\w*",
                        r"aa jao", r"aa jana", r"aana", r"aaiye", r"de dena", r"deliver kar\w*", r"chahiye"])
_WANT_RESCHEDULE_INDIC = ["भेज", "आ जाइए", "आइए", "आना", "चाहिए", "डिलीवर", "வாருங்கள்", "அனுப்புங்கள்", "வேண்டும்", "வரவும்", "வாங்க"]
_DOMAIN_ROMAN = _rx([r"order", r"delivery", r"deliver\w*", r"parcel", r"package", r"courier", r"address", r"pay\w*", r"cash",
                     r"cod", r"slot", r"ghar", r"home", r"item", r"product", r"awb", r"shipment",
                     r"return", r"rto", r"landmark", r"pin\w*", r"flat", r"house", r"road", r"street", r"nagar"])
_DOMAIN_INDIC = ["ऑर्डर", "डिलीवरी", "पता", "भुगतान", "नकद", "पैसे", "घर", "पार्सल", "आर्डर", "முகவரி", "பணம்",
                 "ஆர்டர்", "டெலிவரி", "வீடு", "பார்சல்"]


def analyse(text: str, today: date, previous_language: str | None = None) -> Analysis:
    t = norm(text)
    lang = detect_language(text, previous_language)
    a = Analysis(text=text, language=lang)
    a.abuse = bool(_ABUSE_ROMAN.search(t)) or _any_sub(t, _ABUSE_INDIC)
    a.stop = bool(_STOP_RE.match(t)) or (len(t.split()) <= 5 and not a.abuse and bool(re.search(r"(?<![a-z])(?:stop|unsubscribe|band)(?![a-z])", t)))
    a.promise = bool(_PROMISE_ROMAN.search(t)) or _any_sub(t, _PROMISE_INDIC)
    a.refuse = bool(_REFUSE_ROMAN.search(t)) or _any_sub(t, _REFUSE_INDIC)
    a.prepaid = bool(_PREPAID_ROMAN.search(t)) or _any_sub(t, _PREPAID_INDIC)
    a.greet_only = bool(_GREET_ONLY.fullmatch(t.strip(" .!"))) or t.strip(" .!") in _GREET_INDIC
    a.when = parse_when(text, today)
    a.wants_reattempt = bool(_WANT_RESCHEDULE.search(t)) or _any_sub(t, _WANT_RESCHEDULE_INDIC)
    if a.when.offset == 0 and a.when.slot is None and a.when.weekday is None and not a.wants_reattempt:
        a.when = When()  # "aaj match kaun jeeta?" is chit-chat, not a re-attempt request
    a.addr = parse_address(text)
    yes = bool(_YES_ROMAN.search(t)) or _any_sub(t, _YES_INDIC)
    no = bool(_NO_ROMAN.search(t)) or _any_sub(t, _NO_INDIC)
    # "nahi" inside a prepaid/refusal statement ("cash nahi tha") is not a "no" to our question
    if a.prepaid or a.refuse or a.promise:
        no = no and bool(re.search(r"(?<![a-z])(?:no|nope|nahi sahi|wrong|galat)(?![a-z])", t)) and not a.prepaid
    a.yes, a.no = yes and not no, no
    a.wants_reattempt = bool(_WANT_RESCHEDULE.search(t)) or _any_sub(t, _WANT_RESCHEDULE_INDIC)
    # an address message must look like an address: pincode or digits+comma structure
    if a.addr.any and not (a.addr.pincode or a.addr.bad_pincode or (a.addr.line1 and re.search(r"\d", a.addr.line1))
                           or a.addr.landmark_waived or a.addr.landmark):
        a.addr = Addr()
    a.domain = bool(_DOMAIN_ROMAN.search(t)) or _any_sub(t, _DOMAIN_INDIC) or a.when.any or a.addr.any or a.prepaid or a.refuse
    return a
