---
kind: added
surfaces: [http-api, store, event-stream]
---

The hub records who did what to the rest of a tenant, as it does to a chunk. Each of these requests records an act in
the same transaction: every write of a project, link, landing order, check, forge, credential, secret, work source,
repository, urgency, urgency order, setting or graph; of a finding, garden proposal, routine, scope or cadence; and of a
runner, host, member or invitation. So do a re-derive of transcript events and a sweep pass asked for one tenant. An act
names its record as it was called then and never holds a secret's value or a token. A configuration file records one act
for each record it changes, and none when it fails or is a dry run.

`GET /api/chunks/{chunk_id}/acts` now begins with who ran the routine, or accepted the garden proposal, that minted the
chunk. Neither is listed for a chunk minted before the upgrade, nor is anything a cadence mints by itself.

A request that changes nothing now writes nothing. Pausing a paused runner or resuming a running one adds no pause fact
and sends no `runner-changed` update, so a runner shows who paused it first. Retiring a retired graph, enabling an
enabled one, or setting the follow-latest policy it already has adds no fact.
