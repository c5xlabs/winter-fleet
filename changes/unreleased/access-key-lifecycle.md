---
kind: changed
surfaces: [http-api]
flag: access-keys
---

Revoking an access key or reaching its expiry closes its event streams. Removing a member revokes their keys in that
tenant. Live keys appear among role holders and identity users, move with their role, and prevent deletion of the role
or identity they use.
