---
kind: fixed
surfaces: [store]
flag: agent-access
---

When a surviving worker group reaches its time limit or stops sending heartbeats during restart, the runner stops
renewing access and records the failure. It waits for the group to exit before starting a retry.
