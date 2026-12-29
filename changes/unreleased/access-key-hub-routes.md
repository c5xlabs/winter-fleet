---
kind: added
surfaces: [http-api, wire, trace, board, cli]
flag: access-keys
---

With sign-in and `access-keys` enabled, members can create, list and revoke access keys at `/api/keys`. Save the value
when you create a key. The hub shows it only once. Tenant admins can list everyone's keys at `/api/tenant/keys` and
revoke one without signing anyone out.

Send the key as a bearer token. The hub checks its tenant, lifetime and current permissions on every request.
`GET /api/keys/self` describes the key and `GET /api/me` shows its reach. The board's chunk detail and
`winter hub chunk acts` show the key's name, the identity it acted as, if any, and the person behind it. Traces record
the key's ID in `blizzard.access_key.id`.
