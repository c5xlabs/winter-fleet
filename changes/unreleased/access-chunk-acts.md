---
kind: added
surfaces: [http-api, wire, store, event-stream]
---

The hub records who did what to a chunk. Each of these requests records an act in the same transaction: ingest, requeue,
restart, detach, pause, resume, stop, complete, promote, demote, group, edit and delete; declaring or releasing a
dependency; asking or answering a question; resolving a decision; creating, editing or withdrawing a work item; and
reordering the queue or the backlog. An act names the permission used, the project, the record changed, the person and
how they came. A pause or resume that reaches the hub from a runner is recorded as the runner's.

`GET /api/chunks/{chunk_id}/acts` lists a chunk's acts, newest first, in pages, each person by their current username.
It takes `fleet:view` in the chunk's project and shows a runner's name only to a caller who holds it across the tenant.
An act on something of a project the caller cannot see is left out, and a dependency on a chunk of one is named
`a chunk in another project`. Acts made before the upgrade are not listed. Neither are a chunk's move to another urgency
when its own is retired, its release when its runner is retired, or a takeover at the runner.

A request that changes nothing now writes nothing. Pausing a paused chunk or resuming a running one adds no pause fact,
so a chunk shows who paused it first, and sends no `chunk-changed` or `queue-changed` update. An edit that leaves a
chunk or a work item as it was, and a reorder that leaves the order as it stands, are answered as before and change
nothing, an item's `edited_at` included.
