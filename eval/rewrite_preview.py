"""See what the fluency layer does, with your real key:  GEMINI_API_KEY=... python -m eval.rewrite_preview

Renders each in-session template in every language, runs it through the real model + the real
validator, and prints template -> rewrite (or the rejection reason). Use it to review Hindi/Tamil
quality with a native speaker and to measure the acceptance rate before turning REWRITE_ENABLED on.
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import i18n  # noqa: E402
from app.llm import LLMClient  # noqa: E402
from app.pii import Masker  # noqa: E402
from app.rewrite import Rewriter  # noqa: E402
from app.settings import load_settings  # noqa: E402

KEYS = ["ask_day_slot", "ask_slot", "confirm_reattempt", "done_reattempt", "sunday", "out_of_window", "ask_house", "ask_landmark",
        "bad_pincode", "pincode_unserviceable", "confirm_prepaid", "done_prepaid", "confirm_rto", "done_rto", "ask_what_instead", "confirm_nudge"]
LAST = {"en": "tmrw evening pls", "hi": "कल शाम को आ जाइए", "hinglish": "kal shaam ko aa jao bhaiya", "ta": "நாளை மாலை வாங்க"}


async def main() -> int:
    st = load_settings()
    if not st.llm_api_key:
        print("Set GEMINI_API_KEY to run the preview.")
        return 2
    rw = Rewriter(st, LLMClient(st))
    ok = total = 0
    for lang in i18n.LANGS:
        print(f"\n===== {lang} =====")
        for key in KEYS:
            d = date(2026, 12, 23)
            kw = dict(date=i18n.fmt_date(d, lang, 2), slot=i18n.slot_name("evening", lang), alt=i18n.fmt_date(d, lang, 2), bad="40002",
                      pincode="799999", cod="399")
            text = str(i18n.t(key, lang, **kw))
            res = await rw.rewrite(text, key, lang, "friendly", {"NAME": "Kavya", "BRAND": "boAt"}, LAST[lang], Masker(names=["Kavya"]))
            total += 1
            ok += res.used
            print(f"\n[{key}] {'ACCEPTED' if res.used else 'REJECTED: ' + res.reason}\n  template: {text}\n  result  : {res.text}")
    print(f"\nacceptance: {ok}/{total}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
