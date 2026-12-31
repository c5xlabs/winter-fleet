---
kind: security
surfaces: [store, wire]
---

A runner replaces every access key and step token an agent prints with `[redacted]` before it stores or ships the text:
in transcripts, artifacts, questions and the output kept from a failed attempt or check. Logs and traces, which already
hid access keys, now hide step tokens too. Transcripts already stored are left as they are.

Transcripts from an upgraded runner carry a new normalizer version. A hub that does not know it stores them but reads no
file, skill or agent events from them, so upgrade the hub first.
