---
kind: added
surfaces: [http-api, wire]
---

The board and cadence list mark work whose accountable person has left the tenant. Filter chunks with
`awaiting_person=true`. The hub checks membership at runner steps, delivery and cadence runs and only warns by default.

Tenant administrators can count a member's work by ID or exact username with `GET /api/members/{user}/work`, pass it on
with `hand_to` at removal or use `POST /api/handovers` later. Cadences move first, then unfinished chunks. Finished
chunks keep their history.

Runners can include `minted_at` in `lease.minted` reports so the hub can recognize a lease created before removal even
when the report arrives later.
