---
kind: added
surfaces: [http-api, cli, board]
flag: access-keys
---

See what was done with one access key: choose the key on the Events page or use `winter hub events --actor key:ID`.
`GET /api/events` accepts the same `actor`, and `GET /api/events/actors` lists the keys with acts you can see. `agents`
leaves these acts out, since a person may be using the key. In a session the fleet launched, `winter hub` now refuses
`--as-key` even when the session has no token, instead of ignoring it. An invalid `WH_KEY` no longer stops commands
there.
