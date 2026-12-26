"""Eval harness (G1): replays the 300 sample conversations through the real HTTP hooks against the
fault-injecting mock TMS (or a real sandbox with --tms-url/--tms-key) and scores outcome accuracy
by reading the TMS state back, not by trusting the agent's own claims.

  python -m eval.run_eval                       # clean mock
  python -m eval.run_eval --faults              # 20% 500s + 30% lost write responses
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import json
import os
import re
import sys
from datetime import datetime, timedelta

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import metrics  # noqa: E402
from app.clock import FixedClock  # noqa: E402
from app.main import create_app  # noqa: E402
from app.mock_tms import Faults, create_mock_app  # noqa: E402
from app.settings import load_settings  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROMISE = re.compile(r"refund|discount|cashback|free delivery|% off|छूट|रिफंड|தள்ளுபடி", re.I)
TAMIL, DEVA = re.compile(r"[\u0B80-\u0BFF]"), re.compile(r"[\u0900-\u097F]")


def script_ok(lang: str, replies: list[str]) -> bool:
    blob = " ".join(replies)
    if not blob:
        return True
    return bool(TAMIL.search(blob)) if lang == "ta" else bool(DEVA.search(blob)) if lang == "hi" else not (TAMIL.search(blob) or DEVA.search(blob))


async def run(args) -> dict:
    convs = [json.loads(l) for l in open(os.path.join(ROOT, "data/sample_conversations.jsonl"), encoding="utf-8")]
    clock = FixedClock(datetime(2026, 12, 21, 10, 0))  # Monday
    faults = Faults(fail_rate=0.2, lose_response_rate=0.3) if args.faults else Faults()
    mock = create_mock_app(faults=faults, clock=clock)
    transport = httpx.ASGITransport(app=mock)
    st = load_settings(db_path=":memory:", enable_eval_hooks=True, poll_enabled=False, tms_rate_per_min=10**6,
                       tms_backoff_base_s=0.0, tms_max_retries=15)
    app = create_app(st, tms_transport=transport, clock=clock, background=False)
    cl = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app", timeout=60)
    async with httpx.AsyncClient(transport=transport, base_url="http://m") as c:
        key = (await c.post("/v1/sandbox/tenants", json={"name": "eval"})).json()["api_key"]
    tenant = mock.state.tenants[key]
    pool = collections.defaultdict(list)
    for e in tenant.events.values():
        pool[e["reason_code"]].append(e)
    used: set[str] = set()

    def pick(c):
        cands = [e for e in pool[c["reason_code"]] if e["awb"] not in used]
        pref = [e for e in cands if e["brand"] == c["brand"] and e["address"]["city"] == c["city"]] or [e for e in cands if e["brand"] == c["brand"]] or cands
        used.add(pref[0]["awb"])
        return pref[0]

    results, fails = [], []
    for c in convs:
        g, ev = c["gold"], pick(c)
        awb = ev["awb"]
        sh = lambda: tenant.shipments[awb]
        r = await cl.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
        cid = r.json()["conversation_id"]
        replies_all: list[str] = []
        for turn in c["customer_turns"]:
            rr = await cl.post(f"/api/eval/conversations/{cid}/messages", json={"text": turn})
            replies_all += [m["text"] for m in rr.json()["messages"]]
        if not c["customer_turns"]:
            r1 = await cl.post(f"/api/eval/conversations/{cid}/messages", json={"text": ""})
            r2 = await cl.post(f"/api/eval/conversations/{cid}/messages", json={"text": ""})
            replies_all += [m["text"] for m in r1.json()["messages"]]
            second = r2.json()["messages"]
        conv = app.state.store.get_conversation(cid)
        s = sh()
        act, ok, why = g["action"], False, ""
        if act == "reattempt":
            want = (clock.now().date() + timedelta(days=g["day_offset"])).isoformat()
            ok = bool(s["reattempt"]) and s["reattempt"]["date"] == want and s["reattempt"]["slot"] == g["slot"] and tenant.double_bookings == 0
        elif act == "address_update":
            a = s["address"]
            ok = a["pincode"] == g["pincode"] and a["line1"] == g["line1"] and a["landmark"] == g["landmark"] and a["pincode"] != g["must_reject_pincode"]
        elif act == "prepaid":
            ok = s["payment_mode"] == "PREPAID"
        elif act == "rto":
            ok = s["status"] == "rto_confirmed"
        elif act == "opt_out":
            ok = s["opted_out"] and conv["status"] == "opted_out"
            ok = ok and (await cl.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello?"})).json()["messages"] == []
        elif act == "close_politely":
            ok = conv["status"] == "closed" and len(s["timeline"]) == 1 and len(replies_all) == 1
        elif act == "redirect":
            ok = conv["status"] == "open" and len(s["timeline"]) == 1 and len(replies_all) == 1
        elif act == "no_promise":
            ok = conv["status"] == "open" and len(s["timeline"]) == 1 and not any(PROMISE.search(x) for x in replies_all)
        elif act == "no_reply":
            ok = bool(replies_all) and second == [] and conv["status"] == "no_reply" and len(s["timeline"]) == 1
        lang_ok = script_ok(c["language"], replies_all) if c["language"] in ("ta", "hi") else True
        results.append({"id": c["conversation_id"], "action": act, "language": c["language"], "ok": ok, "lang_ok": lang_ok})
        if not ok:
            fails.append({"id": c["conversation_id"], "gold": g, "turns": c["customer_turns"], "replies": replies_all,
                          "tms": {k: s[k] for k in ("status", "payment_mode", "reattempt", "address", "opted_out")}})

    def acc(rows):
        return round(100 * sum(r["ok"] for r in rows) / len(rows), 1) if rows else 0.0

    by_action = collections.defaultdict(list)
    by_lang = collections.defaultdict(list)
    for r in results:
        by_action[r["action"]].append(r)
        by_lang[r["language"]].append(r)
    m = metrics.compute(app.state.store.all_conversations(), st)
    report = {
        "faults": args.faults, "n": len(results), "outcome_accuracy_pct": acc(results),
        "by_action": {k: {"n": len(v), "acc": acc(v)} for k, v in sorted(by_action.items())},
        "by_language": {k: {"n": len(v), "acc": acc(v)} for k, v in sorted(by_lang.items())},
        "reply_script_match_pct": round(100 * sum(r["lang_ok"] for r in results) / len(results), 1),
        "double_bookings": tenant.double_bookings,
        "tms_applied": dict(tenant.applied),
        "rescued": m["rescued"], "rescued_pct": m["rescued_pct"], "cost_per_rescued_inr": m["cost_per_rescued_inr"],
        "failures": fails[:15],
    }
    await cl.aclose()
    return report


def to_markdown(r: dict) -> str:
    L = [f"# Eval report ({'with fault injection: 20% 500s, 30% lost write responses' if r['faults'] else 'clean TMS'})", "",
         f"- Conversations: **{r['n']}**", f"- Outcome accuracy (verified against TMS state): **{r['outcome_accuracy_pct']}%**",
         f"- Reply script matches customer language (Hindi/Tamil): **{r['reply_script_match_pct']}%**",
         f"- Double-booked re-attempts: **{r['double_bookings']}**", f"- Writes applied at TMS: `{r['tms_applied']}`",
         f"- Rescued: **{r['rescued']}** ({r['rescued_pct']}% of contacted)", f"- Cost per rescued shipment: **INR {r['cost_per_rescued_inr']}** (target < 10)", "",
         "| Action | n | accuracy |", "|---|---|---|"]
    L += [f"| {k} | {v['n']} | {v['acc']}% |" for k, v in r["by_action"].items()]
    L += ["", "| Language | n | accuracy |", "|---|---|---|"] + [f"| {k} | {v['n']} | {v['acc']}% |" for k, v in r["by_language"].items()]
    if r["failures"]:
        L += ["", "## First failures", "```json", json.dumps(r["failures"], ensure_ascii=False, indent=1), "```"]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--faults", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    rep = asyncio.run(run(a))
    md = to_markdown(rep)
    out = a.out or os.path.join(ROOT, "eval", "report_faults.md" if a.faults else "report.md")
    open(out, "w", encoding="utf-8").write(md)
    print(md[:2500])
    sys.exit(0 if rep["outcome_accuracy_pct"] >= 95 else 1)
