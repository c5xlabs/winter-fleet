---
kind: added
surfaces: [http-api, config, store]
flag: sentinels
---

A runner's host-file entry can list the sentinels it serves in `sentinels`: the tenant's own, one project's, or those of
all projects. `sentinel_env` names the environment variables their sessions may be given. The hub keeps what each runner
serves and has the calls by which a runner takes a sentinel, renews its hold, and is handed each wake once. Runners do
not make these calls yet.
