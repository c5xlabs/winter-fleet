---
kind: fixed
surfaces: [store]
---

The hub can check which transcripts need fresh events without reading the stored transcript bodies. This speeds up the
sweep on hubs with long histories. The migration copies window metadata into a separate table and removes two
visibility indexes. It leaves the transcript bodies in place.
