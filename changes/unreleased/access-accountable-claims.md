---
kind: added
surfaces: [http-api, wire, store, event-stream]
---

Every chunk and every cadence now answers to one person, and the hub records who and why. Ingesting, creating a work
item, running a routine and accepting a garden proposal that mints a chunk each name the person who did it; promoting a
chunk, or grouping into a promoted one, passes it to whoever did that. A cadence answers to the person who created it,
by hand or from a config file, and so does every chunk it mints. Editing, demoting, requeueing, restarting or migrating
a chunk, and editing, retiring or enabling a cadence, change nobody.

The upgrade gives each existing chunk and cadence, finished ones included, to one member of its tenant: the highest
role, then the longest unbroken membership, then the lowest user id. In a tenant with no members it is `operator`. On a
hub without sign-in everything answers to `operator`.

A runner's claim now checks that the person the chunk answers to is still a member of the tenant. In this release the
check only warns: the claim goes ahead, and the hub logs a `start-unattributed` event, at most once a day for each
chunk. A person who is still a member but holds no permission is not warned about.
