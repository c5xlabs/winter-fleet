---
kind: added
surfaces: [http-api, wire, trace, board, cli]
flag: access-keys
---

With sign-in and `access-keys` enabled, members can create and list keys at `/api/keys` and revoke one with
`DELETE /api/keys/{key_id}`. Save the bearer token at creation because the hub shows it only once. The board and
`winter hub chunk acts` name the key, its identity if any, and the person behind it.
