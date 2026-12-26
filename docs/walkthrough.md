# Walkthrough prep

## Role-play: explaining a wrong reschedule to Ritu
*Facts first, no blame, then the fix and the guardrail.*
1. "AWB X went out on the wrong day. Here is the timeline: customer said 'parso subah'; the bot confirmed 'Wed 23 Dec, subah, correct?'; she answered 'haan'; we wrote one reschedule with key `ndr-…`. The TMS shows exactly one write."
2. Own the cause: either the customer's words were ambiguous (we read "parso" as day-after-tomorrow; it can mean the day before yesterday) or we mis-parsed. The console shows which.
3. Fix for the customer now: take over the chat from the console, send a reschedule from the desk (same idempotent path); courier is not double-booked.
4. Fix for the system: add the phrase to the test set, ship; for ambiguous day words we now echo the full date in the confirm message (we already do) and can require a weekday for "parso" if the data says it bites.
5. Numbers: what share of reschedules were later corrected by customers (`customer_changed_after_confirm`)? That is the wrong-reschedule rate; I'd put an alert on it.

## Week-1 rollout measurements
- **Holdout**: 10-20% of NDRs stay with the manual desk, so rescue rate and RTO rate are causal, not before/after.
- Rescue rate, RTO rate and **re-attempt success** (delivered on next attempt) by reason, language, brand, city.
- Time to first contact (30-min SLA) and time to resolve; reply rate by language; reminder uplift.
- Safety: STOP honoured (should be 100%), PII in logs (0), money wording (0), duplicate writes (0).
- Quality: clarify/redirect rate by language (rules misses), takeover rate, "needs ops" queue age, corrections after confirm.
- Cost per rescued shipment, split into message vs. LLM cost; compare to INR 10.
- Qualitative: Fatima's team reads 50 random transcripts a day.

## Scoping answers
- Why not an LLM for everything? Cost, privacy, determinism. It earns its place only on the long tail, masked, classify-only.
- Why confirm-back? Wrong reschedule costs more than one extra message.
- What I'd do in week 2: complete Dellivery's WhatsApp BSP/template approval, add auth/SSO, and close the delivered-on-reattempt feedback loop. The Twilio WhatsApp and voice adapters are already wired behind credentials for the pilot.
