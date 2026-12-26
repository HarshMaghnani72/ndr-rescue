# Eval report (with fault injection: 20% 500s, 30% lost write responses)

- Conversations: **300**
- Outcome accuracy (verified against TMS state): **100.0%**
- Reply script matches customer language (Hindi/Tamil): **98.7%**
- Double-booked re-attempts: **0**
- Writes applied at TMS: `{'address': 55, 'reattempt': 97, 'rto': 26, 'opt_out': 15, 'prepaid': 31}`
- Rescued: **183** (61.0% of contacted)
- Cost per rescued shipment: **INR 0.25** (target < 10)

| Action | n | accuracy |
|---|---|---|
| address_update | 55 | 100.0% |
| close_politely | 20 | 100.0% |
| no_promise | 17 | 100.0% |
| no_reply | 21 | 100.0% |
| opt_out | 15 | 100.0% |
| prepaid | 31 | 100.0% |
| reattempt | 97 | 100.0% |
| redirect | 18 | 100.0% |
| rto | 26 | 100.0% |

| Language | n | accuracy |
|---|---|---|
| en | 94 | 100.0% |
| hi | 69 | 100.0% |
| hinglish | 88 | 100.0% |
| ta | 49 | 100.0% |
