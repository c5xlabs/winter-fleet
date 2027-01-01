---
kind: added
surfaces: [http-api, store]
flag: sentinels
---

A sentinel can wake on an interval of up to 365 days, with `every: 60m` in its `wake` list. At most one interval wake
waits at a time, so a sentinel paused for a week has one when it is resumed. A project sentinel's interval wakes it once
in each project its identity can see.

A sentinel's `lifetime_scope` can now be changed. Its waiting wakes move to the new scope in order. Conversations
already running finish their event, and no conversation of the new scope starts until they have ended.
