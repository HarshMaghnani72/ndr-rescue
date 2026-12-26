import json

import httpx
import pytest

from app.main import create_app
from app.rewrite import tokenize, detokenize, validate
from app.i18n import t, fmt_date
from datetime import date
from tests.conftest import Env


async def make_env(handler, **kw):
    from tests.conftest import FakeLLM
    fake = FakeLLM(handler)
    e = Env(llm_api_key="k", **kw)
    e.app = create_app(e.settings, tms_transport=e.transport, clock=e.clock, background=False, llm_client=fake)
    e.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=e.app), base_url="http://app")
    e.llm = fake
    return await e.setup()


def test_tokenize_hides_every_fact_and_roundtrips():
    msg = t("confirm_reattempt", "hinglish", date=fmt_date(date(2026, 12, 23), "hinglish", 2), slot="shaam")
    tk = tokenize(str(msg), "confirm_reattempt", "hinglish", {"NAME": "Kavya"})
    assert not any(ch.isdigit() for ch in tk.text.replace("«N", ""))
    assert "23" not in tk.text and "shaam" not in tk.text
    assert detokenize(tk.text, tk.mapping) == str(msg)


def test_validator_rules():
    o = "«DATE» ko aa jaaye? «CHOICE»"
    assert validate(o, "Kya «DATE» theek rahega? «CHOICE»", "hinglish") is None
    assert validate(o, "Kya theek rahega? «CHOICE»", "hinglish") == "token_mismatch"
    assert validate(o, "«DATE» par 10% discount? «CHOICE»", "hinglish") in ("money_or_promise_wording", "new_digits")
    assert validate(o, "Kya «DATE» theek hai 5 baje? «CHOICE»", "hinglish") == "new_digits"
    assert validate(o, "«DATE» theek hai «CHOICE»", "hinglish") == "question_lost"
    assert validate(o, "क्या «DATE» ठीक रहेगा? «CHOICE»", "hinglish") == "wrong_script"
    assert validate("«DATE» सही है? «CHOICE»", "Is «DATE» ok? «CHOICE»", "hi") == "wrong_script"
    assert validate("«DATE»? «CHOICE»", "«DATE» ?" + " x" * 100 + " «CHOICE»", "en") == "too_long"


async def test_good_rewrite_is_used_prompt_is_pii_free_and_facts_restored():
    e = await make_env(lambda sy, us: "Theek hai ji, kya hum «DATE» ko «SLOT» mein dobara aa jayein? «CHOICE»")
    awb = e.awb_for("CUSTOMER_NOT_REACHABLE")
    ev = e.tenant.events[awb]
    c = await e.start(awb)
    r = await e.say(c["conversation_id"], f"parso subah aa jao, mera number 9876543210 hai {ev['customer']['name'].split()[0]} bol raha hu")
    assert r[0].startswith("Theek hai ji") and "Budhvar, 23 Dec" in r[0] and "subah" in r[0] and "(Haan / Nahi)" in r[0]
    blob = json.dumps(e.llm.calls, ensure_ascii=False)
    for pii in ("9876543210", ev["customer"]["name"].split()[0], ev["customer"]["phone"], "23 Dec", "2026"):
        assert pii not in blob, pii
    assert e.tenant.applied == {}                                  # polishing never writes
    st = e.app.state.store
    conv = st.get_conversation(c["conversation_id"])
    assert conv["rw_in_tokens"] == 200
    assert any(x["type"] == "rewrite_used" for x in st.timeline(awb))
    await e.client.aclose()


@pytest.mark.parametrize("bad", [
    "Kya aapko 20% off chahiye? «DATE» «SLOT» «CHOICE»",           # money wording
    "Kya «DATE» theek hai? «CHOICE»",                                # dropped a token
    "Kya «DATE» «SLOT» «CHOICE» aur «EXTRA» theek hai?",             # invented token
    "क्या «DATE» «SLOT» ठीक है? «CHOICE»",                          # wrong script for Hinglish
])
async def test_bad_rewrites_fall_back_to_audited_template(bad):
    e = await make_env(lambda sy, us: bad)
    c = await e.start(e.awb_for("CUSTOMER_NOT_REACHABLE"))
    r = await e.say(c["conversation_id"], "parso subah")
    assert r[0].startswith("Confirm karne ke liye")               # the template, untouched
    await e.client.aclose()


async def test_llm_outage_falls_back_and_conversation_still_completes():
    def boom(sy, us):
        raise RuntimeError("503 unavailable")

    e = await make_env(boom)
    awb = e.awb_for("CUSTOMER_NOT_REACHABLE")
    c = await e.start(awb)
    await e.say(c["conversation_id"], "kal shaam")
    await e.say(c["conversation_id"], "haan")
    assert e.tenant.shipments[awb]["reattempt"]["slot"] == "evening"
    await e.client.aclose()


async def test_legal_and_status_messages_never_reach_the_model():
    e = await make_env(lambda sy, us: "x")
    calls = e.llm.calls
    # first contact (template), money request, STOP: none of these may call the LLM for rewriting
    c = await e.start(e.awb_for("COD_NOT_READY"))
    await e.say(c["conversation_id"], "Give me 20% discount and I will accept it")
    c2 = await e.start(e.awb_for("ADDRESS_ISSUE"))
    await e.say(c2["conversation_id"], "STOP")
    await e.say(c2["conversation_id"], "hi")
    assert calls == []
    await e.client.aclose()


async def test_per_brand_switch_disables_polish(tmp_path):
    y = tmp_path / "b.yaml"
    y.write_text("default:\n  llm_rewrite: false\n")
    e = await make_env(lambda sy, us: "x", brands_config=str(y))
    called = e.llm.calls
    c = await e.start(e.awb_for("CUSTOMER_NOT_REACHABLE"))
    await e.say(c["conversation_id"], "parso subah")
    assert called == []
    await e.client.aclose()


async def test_tamil_rewrite_accepted_only_in_tamil_script():
    ta_ok = "சரி, «DATE» அன்று «SLOT» நேரத்தில் மீண்டும் வரலாமா? «CHOICE»"
    e = await make_env(lambda sy, us: ta_ok)
    awb = e.awb_for("CUSTOMER_NOT_REACHABLE", "ta")
    c = await e.start(awb)
    r = await e.say(c["conversation_id"], "நாளை மாலை")
    assert r[0].startswith("சரி, ") and "(ஆம் / இல்லை)" in r[0] and "மாலை" in r[0]
    await e.client.aclose()


async def test_llm_client_wraps_gemini_response_and_rejects_empty():
    from types import SimpleNamespace as NS
    from app.llm import LLMClient
    from app.settings import load_settings

    async def gen_ok(**kw):
        assert kw["model"] == "m" and kw["config"].system_instruction == "sys"
        return NS(text=" hello ", usage_metadata=NS(prompt_token_count=11, candidates_token_count=5, thoughts_token_count=2))

    async def gen_blocked(**kw):
        return NS(text=None, usage_metadata=None)

    mk = lambda f: NS(aio=NS(models=NS(generate_content=f)))
    c = LLMClient(load_settings(llm_api_key="k"), genai_client=mk(gen_ok))
    assert await c.generate(system="sys", user="u", model="m") == ("hello", 11, 7)
    with pytest.raises(RuntimeError):
        await LLMClient(load_settings(llm_api_key="k"), genai_client=mk(gen_blocked)).generate(system="s", user="u", model="m")
    assert LLMClient(load_settings(llm_api_key="")).enabled is False
