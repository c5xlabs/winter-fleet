---
kind: added
surfaces: [http-api, wire, store, cli]
flag: sentinels
---

A sentinel's definition takes `spend_limit_usd_per_day`, which was refused before. A sentinel that reaches it over any
24 hours, on all runners and projects together, finishes the event in hand and pauses; events go on queuing until
someone resumes it. `winter hub sentinel show` gives the amount it paused at and what it spent over the last day.
