---
kind: added
surfaces: [http-api, wire, store, cli, board]
flag: sentinels
---

A sentinel keeps notes from one event to the next. `GET` and `PUT /api/sentinels/{sentinel}/notes` read and correct
them, up to 16 KiB. Notes saved in an event that is cut short are dropped. If someone corrects the notes while the
sentinel works, the sentinel is asked once to merge the two texts, and otherwise the correction stands.

A sentinel can send its operators reports of up to 8 KiB with `POST /api/sentinels/reports`.
`GET /api/sentinels/reports` lists them by sentinel, project, or record, and a chunk's and a garden proposal's details
gain `reports`.

An act a sentinel does now names its conversation, the call of its hub tool from the `X-Winter-Call` header, and the
turn that made the call. The events feed takes `actor=sentinel:<id>`, and `actor=agents` now includes sentinels' acts.
