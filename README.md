# Dellivery NDR Rescue

AI agent that rescues failed cash-on-delivery shipments over a WhatsApp-style chat (English, Hindi, Hinglish, Tamil), fixes the problem, and writes the result back to the transport system (TMS), with an ops console on top.

```
TMS (poll + webhook) -> orchestrator -> agent (state machine) -> channels (web / WhatsApp / voice)
                                           |                         ^
                                           v                         |
                              idempotent write-back outbox -> TMS    ops console (takeover, timeline, metrics)
```

## Quick start
```bash
pip install -r requirements.txt
cp .env.example .env            # set TMS_API_KEY (or leave empty: a sandbox tenant is created for you)
ENABLE_EVAL_HOOKS=1 uvicorn app.main:app_factory --factory --port 8000
```
* Ops console: `http://localhost:8000/console` (use **+ Demo NDR**, or **Poll TMS now**)
* Customer chat simulator: `http://localhost:8000/chat?awb=<AWB>`
* Offline everything: `uvicorn app.mock_tms:app --port 9000` and `TMS_BASE_URL=http://127.0.0.1:9000`

Test hooks (enabled by `ENABLE_EVAL_HOOKS=1`, contract unchanged):
`POST /api/eval/conversations {"awb","tms_api_key"}` and `POST /api/eval/conversations/{id}/messages {"text"}`. An empty `text` is a "no reply" tick: first one sends the single reminder, the second hands the shipment to ops.

## Tests and eval
```bash
pip install -r requirements-dev.txt
pytest                       # 38 tests: limiter, pagination, retries, lost-response writes, flows, safety, UI API
python -m eval.run_eval      # 300 sample chats via the real hooks, scored against TMS state
python -m eval.run_eval --faults   # same, with 20% 500s and 30% of successful writes losing their response
```
Latest: 300/300 outcome accuracy both runs, 0 double-bookings, INR 0.25 per rescued shipment (`eval/report*.md`). Caveat: the 300 samples are fairly templated; treat 100% as "no regressions", not as the real-world rate. The held-out conversations will be messier, which is why the unit tests probe Sundays, corrections, double confirmations, TMS outages and pincode rejection.

## Optional Twilio WhatsApp + voice bonus

Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_FROM` and, for the
no-reply bonus, `TWILIO_VOICE_FROM`. The app then:

- labels polled/webhook-created conversations as WhatsApp and delivers each persisted outbound message once;
- accepts `POST /api/webhooks/twilio/whatsapp` using Twilio's URL-encoded webhook format and validates `X-Twilio-Signature`;
- finds the active conversation by tenant-scoped phone number and routes inbound text through the same agent;
- places one localized voice call after the reminder and no-reply handoff, with the call attempt recorded in the timeline.

The Twilio adapter is implemented with `httpx`; no SDK is required. Use a public HTTPS
`PUBLIC_URL` and configure the Twilio WhatsApp sender webhook to
`/api/webhooks/twilio/whatsapp`.

## Fluent Hindi / Tamil (optional LLM polish)
Set `GEMINI_API_KEY` and in-session replies are rephrased by the model into natural Hindi, Hinglish, Tamil or English that mirrors the customer's register. The model never decides anything; the safety is enforced in code (`app/rewrite.py`):
1. Agent logic picks the template and every fact; the model only rephrases the sentence.
2. Names, brand, item, address, dates, slots and **every digit** become opaque `«TOKENS»` before the call; the customer's last message goes through the PII masker; real values are restored locally.
3. The output is validated: identical token set, correct script, no refund/discount/guarantee wording, no new digits or links, questions and `(Yes / No)` options preserved, sane length. Any failure falls back to the audited template, so an outage or a bad generation never blocks a conversation.
4. Never rewritten: first-contact template (WhatsApp requires the approved template), reminder, STOP acknowledgement, abuse close, the "no money promises" reply, address confirmation, and "noted / failed / already done" status notices.
Per-brand switch: `llm_rewrite` in `config/brands.yaml`; global: `REWRITE_ENABLED`, `REWRITE_MODEL` (default `gemini-2.5-flash`; `LLM_MODEL` for the classifier). Uses the official `google-genai` SDK; all provider code lives in `app/llm.py`. Token cost is included in cost-per-rescued. Review quality with `GEMINI_API_KEY=... python -m eval.rewrite_preview` (prints template -> rewrite or rejection reason, per language, plus acceptance rate). I could test the layer only with a mocked model and a local fake Gemini endpoint (no key available here), so run the preview and have a native speaker skim it before the demo.

## How the requirements are met
| Req | Where |
|---|---|
| M1 | `docs/discovery.md` |
| M2 | `app/tms.py` (retries + jittered backoff, sliding-window limiter with write reserve, pagination, 429 `Retry-After`), `app/writeback.py` (deterministic Idempotency-Key persisted before send, outbox, read-back reconcile, background retry) |
| M3 | `app/agent.py`, `app/nlu.py`, `app/i18n.py`: per-reason opening, replies in the customer's language/script, slot / address+landmark+pincode (format check then TMS check) / prepaid / RTO, confirm-back, one reminder, polite close |
| M4 | outcomes -> TMS; per-shipment timeline (`timeline` table, console tab) records every message, retry, write and hand-off |
| M5 | `app/static/console.html`: live list, filters, conversation view, takeover/hand-back, desk reschedule/RTO, metrics (contacted, resolved, rescued %, time to resolve, cost per rescue) |
| M6 | `app/pii.py` + `app/llm.py`: masked classify-only fallback, log filter; fixed audited copy (no refund/discount wording); STOP calls TMS opt-out and blocks all later messages, per-tenant HMAC-hashed phone |
| G1 | `eval/run_eval.py` |
| G2 | `config/brands.yaml` (tone, languages, allowed actions, slots) |
| Bonus | pincode serviceability check; replies in Hindi (Devanagari) and Tamil script |

## Design decisions worth knowing
* **Rules first, LLM last.** Common paths cost INR 0; the optional fallback (`GEMINI_API_KEY`) only classifies masked text and can never write or speak to the customer.
* **Never write before the customer says yes**, and never twice: the key is `conversation + action + payload hash`, saved before the first network attempt.
* **Unknown TMS outcome is not success.** Exhausted retries leave the write `pending`, the customer is told it is noted (not done), the shipment shows in "needs ops", and the retrier re-sends the same key.
* **Polling yields to live chats** via the limiter's write reserve (30 rpm per key is shared).
* Opt-out is scoped per tenant+phone, not global.

## TMS assumptions to verify
I read the sandbox docs, but a few response shapes are inferred and isolated in `app/tms.py`: list envelope (`items`/`data`/`next_page`), pincode response (`serviceable`), reattempt body (`date` ISO + `slot`), opt-out path. If the live shapes differ, change them in that one file.

## Deploy
`Dockerfile` + `render.yaml` included (Render/Fly/any container host). Set `ENABLE_EVAL_HOOKS=1`, `OPS_TOKEN`, `HASH_SECRET`, and `PUBLIC_URL` (registers the webhook). Use a persistent disk for `DB_PATH`. Single-process by design (SQLite + in-process locks); for multiple replicas move the store to Postgres.

## Known limits
Web chat remains available without provider credentials; Twilio WhatsApp/voice are optional, shared-token console auth remains, and rules cover common Hinglish/Tamil phrasing with unmatched messages routed to clarify/human handling.

## Test logins / access
There are no user accounts. The ops console (`/console`) and its API use one shared token: set `OPS_TOKEN` and the page prompts for it once (sent as `x-ops-token`). If `OPS_TOKEN` is empty the console is open (local dev only). The customer chat (`/chat`) needs no login: enter an AWB. Graders use the two `/api/eval/...` hooks with their own TMS key.

## Feature status
| Feature | Status |
|---|---|
| M1 discovery note | done (`docs/discovery.md`) |
| M2 TMS client: retries, backoff, rate limit, pagination, idempotent writes | done, tested against a fault-injecting mock; **not yet run against the live sandbox by the author** |
| M3 agent: 5 reasons, 4 languages, structured outcomes, confirm-back, reminder, polite close | done |
| M4 write-back + per-shipment timeline | done |
| M5 ops console: live list, filters, conversation view, takeover, metrics | done |
| M6 PII masking, no money promises, STOP | done |
| G1 eval harness + INR per rescued shipment | done (`python -m eval.run_eval`) |
| G2 per-brand config | done (`config/brands.yaml`) |
| Bonus: pincode serviceability check; Hindi and Tamil script replies | done |
| Gemini fluency layer | done, optional; tested with mocks only |
| Bonus: outbound voice call | done with optional Twilio REST adapter |
| Real WhatsApp / Telegram / Twilio channel | done with optional Twilio WhatsApp adapter |

## AI usage log
* **Claude (Anthropic) was used as a pair-programmer** to draft the architecture, code, tests, templates and docs in this repo from the problem statement and pilot pack. I reviewed, ran and adjusted it.
* **Gemini (`google-genai`)** is used at runtime, optionally, for (a) classifying unclear customer messages and (b) polishing reply wording. It is given masked text only and cannot write to the TMS.
* Verified by running: 39 automated tests; the 300 sample conversations through the real hooks (outcomes checked against TMS state), including with injected failures.
* Not verified: behaviour against the live TMS sandbox, and the real Gemini output quality (tested with mocks and a local fake endpoint).
