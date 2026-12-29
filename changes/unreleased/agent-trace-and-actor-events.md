---
kind: added
surfaces: [trace, http-api, wire, cli, board, store]
---

Follow an agent's `winter hub` commands and requests in its step trace. Choose an actor on the Events page or use
`winter hub events --actor agents` to see what agents changed. Use `--actor identity:ID` to follow one automation
identity. The events API accepts the same `actor` filter and lists available choices at `GET /api/events/actors`.
