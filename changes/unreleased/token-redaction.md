---
kind: security
surfaces: [store, wire]
---

A runner replaces every access key and step token an agent prints with `[redacted]` before it stores or ships the text:
in transcripts, artifacts, questions and the output kept from a failed attempt or check. Logs and traces, which already
hid access keys, now hide step tokens too. Transcripts already stored are left as they are.

## Upgrade

Upgrade the hub before its runners. A hub without this release stores an upgraded runner's transcripts but reads no
file, skill or agent events from them.
