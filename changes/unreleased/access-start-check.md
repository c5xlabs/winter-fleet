---
kind: added
surfaces: [config]
upgrade-guide: work-answers-to-a-person
---

Adds the live hub setting `access.start_check`, which decides what happens when work is about to start and the person it
answers to has left the tenant. `log`, the default, starts it and records a warning, as before. `enforce` holds it until
the person returns or someone takes the work over. A step that acts on the hub is held under either value. Turn it on
with `winter hub admin settings set access.start_check '"enforce"'`; it needs no restart.

A later release will make `enforce` the default. Before then, find affected chunks with
`winter hub chunk list --awaiting-person` and move the work with `winter hub handover`.
