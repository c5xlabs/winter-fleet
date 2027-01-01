# Who work answers to

Every chunk and every cadence answers to one person, its **accountable person**. This page covers who that is, what
happens to their work when they leave the tenant, and how to give it to someone else.

## Who a chunk or a cadence answers to

| What happens                                                                                              | Who it answers to then |
| --------------------------------------------------------------------------------------------------------- | ---------------------- |
| Someone ingests a chunk, creates a work item, runs a routine, or accepts a garden proposal that adds work | Them                   |
| Someone promotes a chunk                                                                                  | Them                   |
| Someone groups chunks into a promoted chunk                                                               | Them                   |
| Someone creates a cadence, by hand or from a [configuration document](./config-documents.md)              | Them                   |
| A cadence adds a chunk                                                                                    | The cadence's person   |
| Someone hands a person's work over                                                                        | Whoever takes it       |

Apart from [the upgrade](#work-from-before-the-upgrade) and [turning sign-in on](#turning-sign-in-on), nothing else
changes the person. Editing, demoting, requeueing, restarting or migrating a chunk does not, and neither does grouping
into a chunk that is not promoted, or editing, retiring or enabling a cadence. An admin who edits a colleague's cadence
does not take it over. Promoting a chunk a cadence left unpromoted does.

An agent or an [access key](./human-auth.md#access-keys) acts for a person, so what it starts answers to that person.

The chunk's detail on the board shows the person and everyone it answered to before, under **Accountability**. A
cadence's detail shows its person. Lists and cards never name anyone. On the CLI, read `accountable` in
`winter hub chunk get CHUNK --json`. The CLI does not show a cadence's person; over HTTP, read `accountable` in
`GET /api/cadences/{cadence_id}`.

The person work answers to is not always the last one to act on it. For that, see **Acts** in the chunk's detail or run
`winter hub chunk acts CHUNK`.

## When the person leaves

Removing someone from the tenant ends their access there, their [access keys](./human-auth.md#access-keys) included.
What happens to their work depends on the hub setting [`access.start_check`](./hub-settings.md#accessstart_check):

- **`log`**, the default, lets it go on. The hub records a [`start-unattributed`](./observability.md) warning, at most
  once a day for each chunk or cadence.
- **`enforce`** holds it. The step already running finishes, and nothing of theirs starts after it: no runner takes the
  chunk or its next step, delivery passes it over, and the cadence does not run.

A step that [acts on the hub](./agent-operators.md) waits under either value.

Held work is not lost. It starts again once someone takes it over or the person is a member again. A cadence then runs
once for all the times it missed.

Only leaving the tenant holds work. Someone who stays but loses a role or a verb keeps their work going.

## Find what waits

The board marks a chunk or an enabled cadence **awaiting person** when its person is not a member, under either value.
Its detail names them. With `log` the mark shows what `enforce` would hold.

```bash
winter hub chunk list --awaiting-person
winter hub cadence list --json
winter hub member work USER
```

The first lists the chunks. In the second, a cadence that waits has an `awaiting_person` value, which does not say who
the person is. The third counts the unfinished chunks and the cadences that answer to one person, by user id or exact
username, whether or not they are still a member. With the hub flag `sentinels` on (off by default) it counts their
sentinels too. It needs `user:manage` across the tenant.

## Hand work over

A handover gives someone all of a person's unfinished chunks and all their cadences, retired ones included. With
`sentinels` on it gives them the person's sentinels too; while the flag is off, those stay with the person. Finished
chunks keep the person they had.

**While removing them.** In Settings → Members, removing a member shows how much unfinished work they have and asks who
takes over. Choose someone, or leave it waiting. On the CLI:

```bash
winter hub member revoke USER --hand-to TAKER
```

**Later.** Use the CLI, with user ids. The person's id is under `accountable` in `winter hub chunk get CHUNK --json` for
a chunk of theirs, or in `GET /api/cadences/{cadence_id}` for a cadence.

```bash
winter hub handover FROM_USER_ID TO_USER_ID
```

Over HTTP these are `DELETE /api/members/{user_id}?hand_to=USER` and `POST /api/handovers`, which takes `from_user_id`
and `to_user_id`. `GET /api/members/{user_id}/work` counts the work.

The hub refuses a handover unless all of these hold:

- You are a member of the tenant with `user:manage` across it. A hub administrator who is not a member can remove
  someone, but cannot choose who takes over. The work waits for an admin of the tenant.
- You give the work to yourself or to a tenant admin.
- You hold every verb the person taking over holds, in every project.
- For work that [runs as a person or an identity](./agent-operators.md#choose-what-work-runs-as), you also hold the
  access it would run with under them.

Work is handed over in batches, cadences first. If a handover is interrupted, run `winter hub handover` to move the
rest, even if it began with `member revoke --hand-to`. Revoking the person again does not move it. A chunk someone
promotes in the meantime stays theirs.

## Turn enforcement on or off

Before you turn it on, [find what waits](#find-what-waits) and hand it over. Then, as a
[hub administrator](./tenants.md#hub-administrators):

```bash
winter hub admin settings set access.start_check '"enforce"'
winter hub admin settings set access.start_check '"log"'
```

The first turns enforcement on for every tenant on the hub and the second turns it off. Both take effect without a
restart, and after the second, held work may start, except a step that acts on the hub, which still waits.

Do not use the configuration file for this. Once the hub has a stored value for the setting, editing the file neither
turns enforcement on nor off. The hub reads `[access] start_check` from the file only at a start where it has no stored
value yet.

## Work from before the upgrade

The upgrade gives each existing chunk and cadence, finished ones included, to one member of its tenant: the one with the
highest role, then the longest unbroken membership, then the lowest user id. Its history shows the cause `carried-over`.

A hub administrator can give all of that work to another member of the tenant instead:

```bash
winter hub admin carry-over --tenant TENANT_ID USER_ID
```

Over HTTP it is `POST /api/admin/tenants/{tenant_id}/carry-over` with a `user_id`. It moves only work still marked as
carried over. A chunk someone has since promoted, or work already handed over, stays where it is.

## Turning sign-in on

With [sign-in](./human-auth.md#enabling-sso-on-the-hub) off, everyone is the same built-in operator. All work answers to
`operator` and nothing is ever held, whatever the setting.

When the hub starts with sign-in on, work that answers to `operator` passes to a member by the rule above. In a tenant
with no members yet, it waits for the tenant's first admin and passes to them as they join. Either way a hub
administrator can then give it to someone else with `carry-over`.
