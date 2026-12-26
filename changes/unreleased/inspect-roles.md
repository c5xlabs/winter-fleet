---
kind: added
surfaces: [http-api, cli]
---

Managers can inspect roles and their permissions with `winter hub role list` and `winter hub role show`. The hub refuses
invitations and member updates that specify a project or role ID instead of silently ignoring the restriction.
