---
kind: added
surfaces: [http-api, cli]
flag: project-access
---

With `project-access` enabled, tenant managers can use `winter hub role move` to move all grants and live invitations
from one role to another, then `winter hub role delete` to remove the unused role. If any holder cannot move, the hub
lists the refusals and leaves every holder in place.

`winter hub member list`, `member grant`, `member revoke` and `invite create` accept `--project`. Use `invite edit` to
change the role on a live invitation. The native client accepts role names and IDs.
