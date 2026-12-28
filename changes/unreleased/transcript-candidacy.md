---
kind: fixed
surfaces: [store]
---

The hub can check which transcripts need fresh events without reading the stored transcript bodies. This speeds up the
sweep on hubs with long histories. The hub migration replaces the previous visibility index with a wider index.
