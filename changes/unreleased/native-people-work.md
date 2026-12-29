---
kind: added
surfaces: [cli]
---

Only the native `winter hub` client adds `verb list` for permissions, `chunk acts` for activity, `member work` for
unfinished work counts and `chunk list --awaiting-person` for chunks waiting for someone. Transfer work with
`handover FROM_USER TO_USER` or `member revoke USER --hand-to USER`; hub administrators can assign migrated work with
`admin carry-over --tenant TENANT_ID USER`. Each accepts `--json`.
