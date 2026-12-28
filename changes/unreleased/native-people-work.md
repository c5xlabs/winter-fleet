---
kind: added
surfaces: [cli]
---

In the native `winter hub` client, use `verb list` to see permissions, `chunk acts` to see who acted and `member work`
to count unfinished work. Use `handover FROM_USER TO_USER` or `member revoke USER --hand-to USER` to transfer it.
`chunk list --awaiting-person` finds work waiting for someone. Hub administrators can assign migrated work with
`admin carry-over --tenant TENANT_ID USER`. Each command accepts `--json`. The Python client lacks these additions.
