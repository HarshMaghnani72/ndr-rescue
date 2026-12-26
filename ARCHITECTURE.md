# Architecture

## Diagram
```mermaid
flowchart LR
  TMS[(Dellivery TMS<br/>mock/sandbox API)]
  subgraph App[FastAPI service]
    ORCH[Orchestrator<br/>poll + webhook + timers]
    AGENT[Agent<br/>state machine]
    NLU[NLU rules<br/>EN / HI / Hinglish / TA]
    I18N[Audited templates]
    POL[Polish layer<br/>Gemini, optional]
    WB[Write-back outbox<br/>idempotency keys]
    CL[TMS client<br/>retry, backoff, rate limit, pagination]
    DB[(SQLite<br/>conversations, messages,<br/>timeline, writebacks, optouts)]
    API[HTTP API<br/>eval hooks, chat, console]
  end
  CUST[Customer web chat /chat]
  OPS[Ops console /console]
  EVAL[Grader: /api/eval/*]
  TMS -- NDR events --> CL --> ORCH --> AGENT
  AGENT --> NLU
  AGENT --> I18N --> POL --> API
  AGENT --> WB --> CL --> TMS
  AGENT <--> DB
  CUST <--> API
  OPS <--> API
  EVAL <--> API
  API --> AGENT
```

## One customer turn
1. Message arrives (chat, or the eval hook) -> `Agent.on_customer_message` takes a per-conversation lock.
2. `nlu.analyse` extracts intent and entities: STOP, abuse, money request, refusal, prepaid, day/slot, address fields.
3. State machine `awaiting_reply -> collecting -> confirming -> done` decides the next reply. Nothing is written until the customer confirms.
4. On "yes", `WriteBack.execute` builds a deterministic idempotency key (`conversation + action + payload hash`), stores it in the outbox *before* sending, then calls the TMS client.
5. Replies are queued, optionally polished by Gemini (facts replaced by tokens, output validated, fallback to the template), then saved and returned. Every step is appended to the shipment timeline.

## Data model (SQLite)
| Table | Purpose | Key columns |
|---|---|---|
| `conversations` | one per NDR chat | `id`, `awb`, `reason`, `language`, `state`, `status`, `mode` (bot/human), `slots`, `pending`, `outcome`, `rescued`, timestamps, token counters |
| `messages` | transcript | `conv_id`, `direction`, `sender` (customer/bot/human), `text` |
| `timeline` | per-shipment event log (M4) | `awb`, `type`, `detail` JSON; message in/out, retries, writes, hand-offs, opt-out |
| `writebacks` | idempotent outbox | `idem_key` (PK), `action`, `payload`, `status` (pending/done/rejected), `attempts` |
| `optouts` | STOP list | `phone_hash` = HMAC(secret, tenant + phone) |
| `ndr_seen` | dedupe poll vs webhook | `(tenant, ndr_id)` |

## Reliability design
* **Rate limit:** sliding-window log (never more than 30 calls in any 60 s), with 8 slots reserved for customer-facing calls so background polling cannot starve live chats; `Retry-After` honoured on 429.
* **Retries:** jittered exponential backoff on 5xx, timeouts, 429; 4xx are never retried.
* **Lost response on a successful write:** the retry carries the same key, so the TMS returns the original result. If retries are exhausted we read the shipment back and trust only positive evidence; otherwise the write stays `pending`, the customer is told it is *noted* (not done), ops see "needs ops", and a background job re-sends the same key.
* **Pagination:** follow `next_page` until null; newest failures are processed first (30-minute SLA).

## Safety design
* PII: LLM prompts see masked text and opaque tokens only; log filter masks phones/emails/pincodes; message bodies are not logged.
* No false promises: all customer text comes from audited templates; the LLM can only rephrase, and output containing refund/discount/guarantee wording is rejected.
* STOP: calls the TMS opt-out, blocks all later messages (including from the console), keyed per tenant.

## Trade-offs
| Decision | Why | Cost |
|---|---|---|
| Rules-first NLU, LLM as fallback/polish | free, private, deterministic, testable | rules miss rare phrasing, so unmatched messages get a clarify then a human |
| Confirm-back before every write | prevents wrong reschedules | one extra turn |
| SQLite + in-process locks | zero ops, fine for the pilot | single instance; move to Postgres + a queue to scale out |
| Web chat behind a thin channel seam | no WhatsApp BSP approval in 5 days | real WhatsApp needs an adapter and approved templates |
| Polling + webhook, both deduped | webhooks drop events | extra TMS calls (budgeted by the limiter) |
| Shared ops token | fast to ship | no per-user audit; SSO is a rollout item |
