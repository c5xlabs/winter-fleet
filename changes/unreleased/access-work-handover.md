---
kind: added
surfaces: [http-api, wire]
---

The board and cadence list mark work whose accountable person has left the tenant. Filter chunks with
`awaiting_person=true`. The hub checks membership at runner steps, delivery and cadence runs and only warns by default.

Tenant administrators can count a member's work with `GET /api/members/{user_id}/work`, pass it on with `hand_to` at
removal or use `POST /api/handovers` later. Cadences move first, then unfinished chunks. Finished chunks keep their
history.
