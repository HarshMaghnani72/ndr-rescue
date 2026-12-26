# Discovery note: Dellivery NDR Rescue

*Sources: client brief, kick-off call (Ritu, Fatima, Karan), 2,000 NDR events, 300 sample chats. Assumptions are marked **[A]**; verify them in week 1.*

## 1. Users
| User | Job to be done |
|---|---|
| **Customer** (COD buyer) | Fix the problem in 2 messages, in their own language and script, without being pestered. |
| **NDR desk** (Fatima's team) | Stop hand-dialling the easy cases; jump into the hard ones with full context. |
| **Ops head** (Ritu) | See every conversation, how many were rescued, and what it costs per rescue. |
| **Brand** (2,000 D2C) | Fewer RTOs; no surprise discounts billed to them. |
| **Legal / TMS team** | STOP honoured; no PII to third parties; no duplicate courier runs. |

## 2. Today's process
Failed attempt → NDR in TMS → desk calls by hand → outcome typed back into the TMS. First-attempt COD failure is ~18%; each RTO costs the brand INR 150-200. In the pilot data, reasons split: customer not reachable **38%**, address issue **23%**, future delivery requested **14%**, refused **13%**, COD not ready **12%**; 100% COD; preferred language: Hindi 34%, English 23%, Tamil 13%, **unknown 31%**. Pain: slow (calls batch up), inconsistent, and retried writes once double-booked a courier.

## 3. Success metrics
| Metric | Definition | Pilot target **[A]** |
|---|---|---|
| **Rescue rate** (north star) | shipments with re-attempt scheduled / address fixed / switched to prepaid ÷ shipments contacted | ≥ 40% of contacted |
| **RTO rate** | RTO ÷ first-attempt COD failures, vs. a holdout | -20% relative |
| **Re-attempt success** | rescued shipments delivered on the next attempt | ≥ 75% (the guardrail: a "rescue" that fails again just moves the cost) |
| Time to first contact | NDR timestamp → first message | ≤ 30 min for 90% |
| Time to resolve | first message → TMS write | median < 20 min |
| **Cost per rescued shipment** | messages + LLM tokens ÷ rescued | < INR 10 (Ritu's ceiling); measured INR 0.25 in eval |
| Safety | PII in prompts/logs, promises of money, messages after STOP, double-bookings | **0 tolerated** |

## 4. Scope
**In (5 days):** WhatsApp-style web chat channel behind a channel interface; the five NDR reasons; four languages (English, Hindi script, Hinglish, Tamil script); structured outcomes (slot, address + pincode check + landmark, prepaid switch, RTO); confirm-back before every write; one reminder then hand-off; idempotent TMS write-back; per-shipment timeline; ops console with takeover and metrics; STOP; PII masking; per-brand config; eval harness.

**Out (deliberately):** real WhatsApp BSP onboarding and template approval (the channel is an interface; Twilio/Telegram adapters are ~50 lines); outbound voice (week 2, for no-reply customers); payments (the TMS sends the link); refunds/discounts/any money decision (the bot cannot, by design); courier-side routing; auth beyond a shared ops token (SSO is a rollout item).

**Trade-offs I made:** rules-first NLU instead of an LLM for every message: it is free, deterministic, private and testable, with a masked LLM *classifier-only* fallback for the long tail. Confirm-back costs one extra turn but is what prevents the "wrong reschedule" incident. Re-attempt window is today..+3 days, no Sundays **[A: from TMS validation, confirm with Karan]**.

## 5. Risks and mitigations
| Risk | Mitigation |
|---|---|
| Duplicate courier run (the real incident) | Deterministic Idempotency-Key persisted *before* the first attempt, reused on every retry; outbox; read-back reconciliation; a double "yes" cannot write twice |
| TMS 500s / 30 rpm | Jittered backoff, sliding-window limiter with a write reserve so polling never starves live chats; poll + webhook dedupe on `ndr_id` |
| Wrong pincode | 6-digit check, then the TMS pincode endpoint, *before* confirming |
| Customer asks for money-off | Never offered: fixed copy, no free-text generation; test asserts no refund/discount wording |
| PII leakage | LLM sees masked text only; log filter; no message bodies in logs; opt-out keyed by HMAC(phone) per tenant |
| Silent mistakes at scale | Every message and write on a per-shipment timeline; "needs ops" queue; hold-out cohort in week 1 |
| 31% unknown language | Bilingual first message; language re-detected on every customer turn |
| LLM rewrite drifts or hallucinates | Token-locked facts, post-hoc validator, audited-template fallback, never on legal/status messages |
| Rules miss a phrasing | Unknown intents get a polite clarify, then a human; fallback classifier; week-1 review of every clarify |
