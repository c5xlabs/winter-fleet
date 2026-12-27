---
kind: changed
surfaces: [http-api, wire, store]
---

A runner's pages now name the signed-in person to the hub: a chunk's pause, resume and requeue with a note show them in
the chunk's acts, and the runner's own pause shows them by their current username. A runner's page now refuses a pause
or resume, with a 403, from a person who does not hold `chunk:control` in the chunk's project at the hub. An older
runner still works, and its acts name the runner and no person, as do those of a runner with sign-in off.
