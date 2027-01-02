---
kind: added
surfaces: [http-api, wire, store, cli]
flag: sentinels
---

A sentinel works through its queued events in one session, where each event had a session of its own. Between events the
runner checks its pause, schedule, budget, and subscriptions, and the definition's `session.rotate` bounds; the event in
hand is always finished first. A definition's `compaction_window` reaches the session, and
`winter hub sentinel conversation show` says when its context was compacted.
