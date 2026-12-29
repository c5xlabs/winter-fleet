---
kind: added
surfaces: [wire]
flag: agent-access
---

Runners advertise `hub-access` and request a fresh token each time they launch or resume an agent that acts on the
hub. They renew it every five minutes while the agent runs. Judges, checks and shell steps receive no token.
