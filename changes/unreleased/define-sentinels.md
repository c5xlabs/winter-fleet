---
kind: added
surfaces: [http-api, cli, store]
flag: sentinels
---

Operators can define sentinels from a YAML file with `winter hub sentinel apply`, and list, pause, resume, wake, and
remove them. Each acts as an automation identity. A raised garden proposal queues a wake for every sentinel that lists
the event and whose identity has `fleet:view` in the proposal's project. No runner takes these wakes yet.
