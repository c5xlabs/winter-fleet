---
kind: added
surfaces: [http-api, cli, store, wire]
flag: sentinels
---

A sentinel's conversation now gets its own hub credential, answered once as `hub_access` by
`POST /api/fleet/sentinels/take`. It opens what both the sentinel's identity and its person held when the wake was
handed over, and nothing at the hub's level. It works from a wake's start to its close, at most a minute past the
event's time limit, and only while the runner holds the sentinel. What the sentinel does is recorded as `via: sentinel`,
with the wake, the identity and the person.

`POST /api/fleet/sentinels/conversations/{conversation_id}/turns` takes a conversation's turns from its runner, until a
day after the conversation ends. `winter hub sentinel conversation list` and `show` read conversations back, search what
was said, and follow one as it runs. Reading takes `transcript:read` over the area the conversation had; a sentinel
reads its own. Runners do not take sentinels yet.
