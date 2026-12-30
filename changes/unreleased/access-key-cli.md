---
kind: added
surfaces: [cli]
flag: access-keys
---

With sign-in and `access-keys` enabled, use `winter hub key` to create, list, revoke, install or uninstall keys.
`winter hub whoami` shows which credential a command uses. A sign-in takes precedence over an installed key unless you
name the key with `--as-key` or `WH_KEY`. On a machine without a browser, `winter-fleet runner init` can enroll a host
with an installed key that has `runner:add` across the tenant.
