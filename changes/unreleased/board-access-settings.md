---
kind: added
surfaces: [board, http-api]
flag: project-access
---

In Settings, project managers can grant roles to existing tenant members by exact username and manage automation
identities in their projects. Tenant managers can also issue invitations, change a pending invitation's role, edit roles
and move their holders.

`GET /api/roles/verbs` and `GET /api/roles/projects` give managers the permission catalogue and the projects they manage
without requiring `fleet:view`.
