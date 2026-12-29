---
kind: added
surfaces: [http-api, wire, store]
flag: agent-access
---

The runner holding a chunk can request and renew a 15-minute token for a step with a grant. The hub checks the agent's
actions against that grant and records the chunk, node, person and any identity the step runs as. The token stops
working when the visit ends or the runner loses the route.
