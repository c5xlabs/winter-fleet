---
kind: added
surfaces: [http-api, cli, board, wire]
flag: sentinels
---

A sentinel can wake on five more events: `chunk.awaiting-promotion`, `chunk.escalated`, `chunk.delivered`,
`question.asked`, and `gate.opened`. Each queues a wake about the chunk, question, or gate in the transaction that
records it, and names the step that caused it when there is one.

Handing over a member's work now moves the sentinels that answer to them, as it does chunks and cadences.
`GET /api/members/{user}/work` and `POST /api/handovers` count them as `sentinels`.
