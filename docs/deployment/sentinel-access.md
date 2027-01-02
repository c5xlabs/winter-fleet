# What sentinels may do, and what they said

A **sentinel** is an agent the hub wakes for events. This page covers the access it works with and the record it leaves.

**This is not on yet.** It waits behind the hub flag `sentinels`, and no runner takes a sentinel yet.
[Flags](../flags.md) explains trying one early.

## The access it gets

A sentinel acts as the [automation identity](./automation-identities.md) its definition names, for the person it answers
to. It may do what both of them may, and nothing at the level of the whole hub.

- **Read once per event.** The hub reads both grants when it offers the event. A wider grant counts from the next event.
- **Short-lived.** The access starts when the runner reports the event started, and ends when it closes. It ends sooner
  if the runner loses the sentinel, and at the latest a minute past the event's time limit. Every later call answers
  `401` `step-ended`, and what was done before stands.
- **Never the operator.** With `mode = "none"` the sentinel is still held to its identity. As for
  [any agent on such a hub](./agent-operators.md#what-bounds-the-agent), that does not stop a request sent without the
  access.

The hub stores only a hash of the access token. In what the sentinel said it replaces access keys (`wfk_`) and access
tokens (`wfw_`) with `[redacted]`. **Any other secret stays as it was said**, such as a forge token or a runner's token,
and whoever may read the conversation can read it.

An act a sentinel did shows `via: sentinel` with the sentinel's name, the identity, the person, and the id of the wake
it was working on. The events feed cannot be filtered to one sentinel yet. Filter by its identity instead.

## Read its conversations

```sh
winter hub sentinel conversation list gardener --search "flaky test"
winter hub sentinel conversation show <conversation> --follow
```

`list` shows the newest first, the running one included. `show` prints the events the conversation was given, what the
sentinel did in each, and its turns. `--follow` prints turns as they arrive. The last ones can arrive for a day after
the conversation ends, so it goes on until then unless you stop it. A conversation whose runner was lost says it may be
incomplete.

Reading needs `transcript:read` over the whole area of the conversation. **Anyone who holds `transcript:read`, which
includes every contributor, can read the sentinel conversations in their area once the flag is on.** The area is the one
the identity had when the conversation ran. Narrowing the identity later does not open its past to more people. A
conversation outside your area answers as one that does not exist. Only someone with `fleet:view` across the tenant is
told which runner ran it.

Each turn may be as large as [`transcripts.record_max_bytes`](./hub-settings.md#transcriptsrecord_max_bytes), and a
runner may send as much in a day as
[`transcripts.runner_daily_rate_max_bytes`](./hub-settings.md#transcriptsrunner_daily_rate_max_bytes), counted apart
from its chunks' transcripts. No cap limits a whole conversation. A turn over a cap keeps its place and shows as not
kept.
