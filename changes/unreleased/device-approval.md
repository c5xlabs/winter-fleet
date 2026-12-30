---
kind: added
surfaces: [http-api, wire]
flag: access-keys
---

With sign-in and `access-keys` enabled, a machine without a browser can request a short code at `/api/auth/device/code`.
A signed-in person can deny the request or approve a session or a tenant key. The machine can collect the credential
once at `/api/auth/device/token`.
