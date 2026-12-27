---
kind: changed
surfaces: [http-api]
---

`POST /api/invitations` and `PUT /api/members/{user_id}` refuse `project_id`, `role_id`, and a role ID in `role`, even
when `project-access` is enabled. Send a built-in role name for a tenant-wide grant.
