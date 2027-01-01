# Agents that act on the hub

An **agent-operator** is an agent that works on the hub itself, such as one that adds a scope or sets up a cadence. It
runs `winter hub` with access the hub gives to one step of its work. Every other agent is a **builder**: it does its
chunk's work and has no such access.

**This is not on yet.** It waits behind the hub flag `agent-access`. While the flag is off, no step gets access and new
work runs as a builder. If you turn the flag off after trying it, work that needs access waits: no runner takes it until
the flag is on again. [Flags](../flags.md) explains trying one early.

An agent gets access only when both of these hold:

- the graph marks the step with [`acts_on_hub`](./graph-node-keys.md#acts_on_hub);
- someone chose for the work to run as a person or an identity.

## Choose what work runs as

| Choice   | What its marked steps may do                                                                                                                                                               |
| -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Builder  | Nothing on the hub, while [sign-in is on](#what-bounds-the-agent). The default.                                                                                                            |
| Person   | What the person the work answers to may do, including hub administration if they are a [hub administrator](./tenants.md#hub-administrators). Whoever promotes a chunk becomes that person. |
| Identity | What both that [automation identity](./automation-identities.md) and the person the work answers to may do. Never hub administration.                                                      |

Prefer an identity whose role covers only what the work needs.

Choose under **Run as** on the board, which lists the steps the choice affects, or with `--run-as`:

```sh
winter hub chunk ingest github:42 --run-as Reporter
winter hub chunk set <chunk> --run-as builder
winter hub cadence edit evening --run-as person
```

`winter hub item create`, `winter hub routine run` and `winter hub cadence create` take it too, and a configuration
document takes [`run_as`](./config-documents.md) for a cadence. A chunk from a cadence takes the cadence's choice when
the run starts. Chunk and cadence details show the choice.

You can choose only access you hold yourself. For a person, that is every verb the work's person holds. For an identity,
it is every verb the identity's own role carries in its area, even one the work would never get because its person lacks
it. Otherwise the hub refuses with `may-not-run-as` and names a verb you lack and where. `--run-as` offers only the
identities you may choose, so for any other it usually answers `unknown --run-as` and lists your choices instead.

## What bounds the agent

These limits need [sign-in](./human-auth.md). On a hub with `mode = "none"`, a request without credentials may do
anything. Any agent that can reach such a hub can then act on it, builders included, and a limited agent can queue work
that has more access than its own.

- **Its person's grants.** The hub reads them, and the identity's, when a step starts. A later change to either applies
  from the next step. The agent is refused what its person may not do, but the work still starts.
- **Membership.** A marked step does not start once its person has left the tenant. The chunk waits until they are a
  member again or someone [takes it over](./accountable-people.md#hand-work-over). A step already running finishes.
- **Its tenant.** The agent cannot act inside another tenant. One running as a hub administrator can still change what
  all tenants share, such as hub settings.
- **Its step.** Access ends with the step, or sooner if the runner loses its claim on the chunk.

An agent may hold any verb a person may, including `user:manage`. It cannot create access keys, approve sign-ins, or
change its own identity's grant or role. Work it queues answers to the same person.

The step's [environment](./worker-spawn.md#the-worker-environment) carries the access. The agent needs no sign-in, and a
hub command never falls back to one saved on the machine, except in a new OpenCode 2 subagent's
[first moments](./opencode-compatibility.md#subagents-and-hub-access).

## Who may change such work

What work is told decides what its access is used for, so steering it takes the same access as
[choosing what it runs as](#choose-what-work-runs-as), checked when you make the change:

| Work                                                                                                                  | Needs the work's access                                                                                                                             | Needs only the usual verb                                        |
| --------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| A promoted chunk that does not run as a builder, when its graph, or the one you send it to, can lead to a marked step | Restart it, change its graph, intended migration or run-as choice, group work into it, answer its questions, or add a note to a decision or requeue | Pause, resume, stop or complete it, or requeue it without a note |
| A cadence that does not run as a builder                                                                              | Edit or enable it, or edit a routine or scope it uses                                                                                               | Retire it                                                        |
| A graph such work can reach, with a marked step in its path                                                           | Mint, enable or retire it, or change whether work follows its latest version. Changing the tenant's default graph counts too.                       |                                                                  |

For a graph, the hub counts every chunk and cadence that does not run as a builder, even a finished or unpromoted chunk
or a retired cadence.

The hub refuses with `outranked-by-work` and names a verb you lack. If the work's person has left or its identity was
deleted, it names `fleet:view`, even though you hold it. While the work's person is no longer a member, all of these
changes are refused until they are one again or someone takes the work over with `winter hub handover`.

Handover does not move finished chunks, so one can keep refusing changes to a graph it can reach. If its person left,
the refusals last until they are a member again. If its identity was deleted, nothing lifts them. While a graph is
blocked, mint the changed graph under a new name and name it in the work that should use it. If it is the tenant's
default, you cannot change the default either, so work that names no graph still uses the blocked one.

## The risks you accept

- **Every runner is trusted.** Any runner in the tenant may take this work, whoever owns its machine. Whoever controls
  that machine, or another agent working on it, could take the access and use it until the step ends, even if they were
  granted none of it. Give `runner:add` only to people you trust with that choice, and add only machines you trust.
- **Whoever can edit an issue or work item can change what the agent is told.** Work reads it when it runs, so an edit
  made after someone promoted the work still reaches the agent. This includes items kept on the hub:
  `winter hub item edit` needs only `chunk:control`, not the work's access. Link only [work sources](./work-sources.md)
  whose editors you trust with the work they describe.
- **On OpenCode 2, a new subagent's first commands run without the step's access or limits.** Keep no personal sign-in
  or installed key on a machine that runs it. See
  [OpenCode compatibility](./opencode-compatibility.md#subagents-and-hub-access).

## Which runners take it

Only a runner that reports it can give agents access takes work that needs it, so upgrade runners before you queue such
work. A queued chunk that no such runner has claimed looks like any other ready chunk. No command shows which runners
can give access, so if such a chunk stays ready, check your runners' versions.

A claimed chunk can come to need access its runner cannot give, for example after it moves to another graph. It then
reads `waiting for a runner that can give agents access`.

## Read what agents did

`winter hub events --actor agents` lists the changes agents made with the access their step was given.
`--actor identity:ID` lists every change made as one identity, by agents and by access keys that act as it. Each row
shows how the caller acted and for which person. The board's Events page has the same choices.
[Reading the feed](./observability.md#reading-the-feed) covers both.

A chunk's [trace](./tracing.md#worker-spans) shows the agent's hub commands, and the requests they made, inside its
step.
