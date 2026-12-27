---
kind: added
surfaces: [http-api, wire]
---

Chunk details now show who answers for the chunk and the history of how that changed. Cadence details show who answers
for the cadence. Lists and live updates omit these fields.

When the hub starts with sign-in on, work that answers to `operator` passes to the tenant's highest-ranking member.
Ties go to the longest continuous membership, then the lowest user id. Work in an empty tenant waits for its first
admin. A hub administrator can give work still marked `carried-over` to another member by posting their `user_id` to
`/api/admin/tenants/{tenant_id}/carry-over`.
