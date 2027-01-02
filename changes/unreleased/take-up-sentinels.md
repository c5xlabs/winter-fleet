---
kind: added
surfaces: [http-api, cli]
flag: sentinels
---

A runner whose host file lists `sentinels` now takes them up: each tick it takes every sentinel with an event waiting,
behind the same throttle and pause as new chunks, and runs each event in a session of its own that has web search, web
fetch, and `winter hub`, and nothing else. An entry with `counts = true` uses one of the runner's `agents`. A
conversation's turns reach the hub while it runs, whatever `transcripts.ship` says, and wait on the runner for up to a
day while the hub is down. The runner's host needs the native `winter hub` at the runner's release or later;
`winter runner status` says so when it is missing.
