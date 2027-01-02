# What sentinels may do, spend, and said

A **sentinel** is an agent the hub wakes for events. This page covers the access it works with, what it may spend, and
the record it leaves.

**This is not on yet.** It waits behind the hub flag `sentinels`. [Flags](../flags.md) explains trying one early.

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
it was working on. To list what one sentinel did, pick it under **Actors** in the board's events feed, or run
`winter hub events --actor sentinel:<id>`. `--actor agents` lists the acts of sentinels together with those of agents.

`winter hub sentinel conversation show` lists each act under its event. With `--json`, an act done through the
sentinel's hub tool also has the `call_id` that did it, and the `turn_seq` of the turn that made the call once the
runner has sent that turn.

## Its notes

A sentinel keeps notes of up to 16 KiB from one event to the next: one text for a tenant sentinel, and one for each
project for a project sentinel. Every new conversation opens with them.

- **Kept when an event finishes.** What the sentinel saves during an event that is cut short, by a limit or a lost
  runner, is dropped, and the notes from before stand.
- **You can correct them.** `PUT /api/sentinels/{sentinel}/notes` takes the new text and the `revision` you read. It
  needs `sentinel:edit` and everything the sentinel's identity may do. If the notes moved meanwhile, the answer is `409`
  with the present ones.
- **Your correction wins.** When you correct notes while the sentinel works, it is shown both texts once and asked to
  merge them. If it saves no merged text, or you correct them again meanwhile, yours stay.
- **Who reads them.** `GET /api/sentinels/{sentinel}/notes` needs `transcript:read` over the whole area the notes were
  drawn from. Narrowing the identity opens no older notes. A correction takes the identity's present area.

Changing `lifetime_scope` starts a sentinel's new seats with no notes. The old ones stay readable: name the project they
were for in `?project=`, or leave it out for a tenant sentinel's.

## Its reports

A sentinel can tell its operators something with a report of up to 8 KiB, on its own or about one chunk or garden
proposal. `GET /api/sentinels/reports` lists the newest 50, and takes `sentinel`, `project`, `about` and `cursor`. A
chunk's and a proposal's details list the reports about it. Only a sentinel can send a report, and nothing else it says
or does appears there.

Reading one needs `fleet:view` over the whole area of the conversation that sent it.

## What it spends

Set `spend_limit_usd_per_day` in a sentinel's definition to limit what it spends over any 24 hours. With none set, it is
never paused for what it spends. The limit counts every conversation of the sentinel together, whichever runner or
project it ran for, billed and [estimated](./spend.md#estimated-cost) cost alike, and events that were cut short. A run
whose cost is known neither way, such as a killed Claude Code session's, counts nothing.

- **It stops between events.** The limit is checked as an event closes, so the event that reaches it is finished and can
  take the sentinel over. The sentinel then pauses, and events go on queuing.
- **You resume it.** The pause does not lift by itself. `winter hub sentinel show` gives the amount, and after
  `winter hub sentinel resume` only what is spent from then on counts.

`show` also gives what the sentinel spent over the last day, limited or not.

Several queued events run in one session, one at a time. The runner looks at its pause, schedule, budget and
subscriptions between events, and finishes the event in hand before it stops. A session past a bound in the definition's
`session.rotate` ends the same way, and the next event opens a new one.

## Read its conversations

```sh
winter hub sentinel conversation list gardener --search "flaky test"
winter hub sentinel conversation show <conversation> --follow
```

`list` shows the newest first, the running one included. `show` prints the events the conversation was given, what the
sentinel did in each, and its turns. It also says when the session's context was compacted. `--follow` prints turns as
they arrive. The last ones can arrive for a day after the conversation ends, so it goes on until then unless you stop
it. A conversation whose runner was lost says it may be incomplete.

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
