---
kind: fixed
surfaces: [http-api]
---

Grouping chunks no longer tells a member that a chunk they cannot see exists. `POST /api/chunks/{chunk_id}/group`
answers `404` for a chunk that does not exist before it judges any other chunk named, as it does for one of a project
the caller cannot see. For every caller, grouping a finished or held chunk with an id that names nothing now answers
`404` where it answered `409`.
