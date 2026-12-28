---
kind: added
surfaces: [http-api, store]
flag: project-access
---

Managers can grant or revoke a role in one project without changing membership or access elsewhere. Tenant managers can
invite someone into a single project and change the offered role without sending a new link.

`POST /api/invitations` accepts either a built-in `role` or a `role_id`, and an optional `project_id`.
`PUT /api/members/{user_id}` takes a built-in name or role ID in `role` for a tenant-wide grant. Use
`PUT /api/members/{user_id}/grants/{area}` with `role_id` for a project.
