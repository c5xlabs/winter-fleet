---
kind: fixed
surfaces: [http-api]
---

A batch of findings no longer tells a member that one they cannot see exists. Naming a finding of a project the caller
cannot see, or one that does not exist, is refused alike and before any other finding named is judged: `404` when
settling, superseding or reopening findings, and `422` when filing a proposal or changing the findings it links, which
names all such ids together.
