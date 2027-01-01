# Tenants

A hub holds its fleets as tenants. A tenant is one fleet's whole world: its projects, chunks and graphs, scopes and
routines, work sources, repositories and secrets, its event log, and its runners. Every such record belongs to exactly
one tenant, and nothing crosses between them — a person sees, and a runner works on, only the records of a tenant they
belong to. People's accounts and sign-in identities, the hub administrators, the egress and trace exports, the hub's own
event log, and its signing keys are the hub's own and sit above every tenant.

A tenant is named by its id, `ten_` followed by a ULID, which never changes. Its name is a label: 1 to 64 characters
with no leading or trailing whitespace, never refused for being taken, so two tenants may share one. Every verb and
route names a tenant by its id.

A fresh hub starts with one tenant named `default`, empty but for its `default` project. Every tenant starts with a
project of that slug ([projects.md](./projects.md#the-default-project)). An upgraded hub carries every existing row into
that one tenant ([`upgrade.md`](../upgrade.md#tenants-boundary)).

## Hub administrators

A hub administrator holds the five hub-level permissions. No tenant role holds any of them.

| Permission             | What it allows                                                                                                                                                             |
| ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `tenant:admin`         | Create, list, rename and delete tenants; reconcile the packaged graphs into every tenant (`winter hub graph sync`); read the hub's own event log (`GET /api/admin/events`) |
| `membership:grant-any` | Grant, change and revoke memberships, and issue, list and revoke invitations, in any tenant — one the administrator is no member of included                               |
| `hub-admin:grant`      | List, grant and revoke hub administrators; rotate the hub's signing key (`winter hub rotate-signing-key`)                                                                  |
| `export:admin`         | Operate the egress and trace exports: `winter hub egress status`, `backfill` and `reset`, and `winter hub traces status` and `replay`                                      |
| `settings:admin`       | Read and change hub settings.                                                                                                                                              |

Being a hub administrator grants nothing inside a tenant. To read its board or work its chunks, ask another hub
administrator to grant you the appropriate role. Even `membership:grant-any` does not let you grant yourself a role.

The first hub administrator is the person `[auth].superuser` names, once they sign in
([human-auth.md](./human-auth.md#roles)). After that, administrators are granted by user id:

| Verb                             | Route                                    | Does                                                                 |
| -------------------------------- | ---------------------------------------- | -------------------------------------------------------------------- |
| `winter hub admin list`          | `GET /api/admin/hub-admins`              | Every hub administrator: user id, username, email                    |
| `winter hub admin grant <user>`  | `PUT /api/admin/hub-admins/{user_id}`    | Makes the user a hub administrator; granting a holder writes nothing |
| `winter hub admin revoke <user>` | `DELETE /api/admin/hub-admins/{user_id}` | Revokes the role; the hub's last administrator keeps it (`409`)      |

## Creating, renaming and deleting a tenant

Each verb takes `tenant:admin` and no `--tenant`: it names the tenant it acts on itself.

| Verb                                               | Route                                   |
| -------------------------------------------------- | --------------------------------------- |
| `winter hub tenant create <name> [--admin <user>]` | `POST /api/admin/tenants`               |
| `winter hub tenant list`                           | `GET /api/admin/tenants`                |
| `winter hub tenant rename <tenant_id> <name>`      | `PATCH /api/admin/tenants/{tenant_id}`  |
| `winter hub tenant delete <tenant_id> [--yes]`     | `DELETE /api/admin/tenants/{tenant_id}` |

**Create** makes the tenant in one transaction, its packaged graphs minted, its `default` project created, its one
urgency `standard` written and named its default ([urgencies.md](./urgencies.md)), and, with `--admin <user_id>`
(`admin_user_id` over HTTP), that user granted the `admin` role in it. It answers `201` with the new id, and the tenant
is usable at once. A name that is not a tenant name's shape answers `422`, and an `--admin` that names no user `404`;
neither creates anything. Without `--admin` the tenant has no members until someone who holds `membership:grant-any`
grants one or invites one.

**List** shows every tenant oldest first: the open ones, and those whose deletion is underway with when they closed.

**Rename** changes an open tenant's name and never its id. A runner of the tenant learns the new name at its next
registration. An id that names no open tenant answers `404`.

### Deleting a tenant

Deleting a tenant removes it and every row it holds, and cannot be undone. The CLI asks for confirmation unless `--yes`
is given.

The hub first closes the tenant. From that moment it does not resolve: its people's calls into it answer `404`, its
runners' tokens are refused with a `401`, and nothing more is written there. Then the hub drains the tenant's rows,
children before parents, at most 5,000 rows per transaction, so another tenant's writes wait on at most one batch.
Finally it removes the tenant itself. The hub's event log records `tenant-closed` and `tenant-deleted`.

| Answer | Meaning                                                                                                           |
| ------ | ----------------------------------------------------------------------------------------------------------------- |
| `200`  | `state: deleted`: the request drained the tenant within its own budget of 50,000 rows; `rows_removed` counts them |
| `202`  | `state: deleting`: the tenant is closed and the `tenant_teardown` sweep finishes the drain                        |
| `404`  | No tenant has the id                                                                                              |
| `409`  | `last_tenant`: the tenant is the hub's only open tenant, which cannot be deleted                                  |
| `410`  | The tenant was deleted already; the CLI says so and exits zero                                                    |

The `tenant_teardown` sweep runs every 30 seconds by default. Set
[`sweeps.tenant_teardown.interval_seconds`](./hub-settings.md#sweepstenant_teardowninterval_seconds) to change how often
it runs. Each pass drains up to 50,000 rows per deletion. A hub stopped or killed mid-drain resumes the drain from
wherever the tables stand once it is back. Deleting a tenant whose deletion is underway answers `202` again and changes
nothing. `tenant list` shows the tenant until it is gone.

Deletion removes the tenant's rows from the hub's store, never from an export already written
([egress.md](./egress.md#upgrading-to-tenants)).

## Members and roles

Membership puts a person in a tenant. A **grant** gives them a role (a bundle of verbs) in one area: the whole tenant or
one project. Each area holds at most one role per person. A project grant adds to the tenant grant; it cannot take
anything away. Granting `guest` in one project does not restrict a tenant-wide `contributor`.

### Tenant verbs and built-in roles

Each row says what the verb allows on the board and CLI. The last columns show the built-in roles as shipped. A
**project** verb works in either area. A **tenant** verb counts only across the tenant, even for a project `admin`. No
role grants hub administration.

| Verb              | Area    | Action                                                                                                                               | `guest` | `contributor` | `admin` |
| ----------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------ | ------- | ------------- | ------- |
| `fleet:view`      | project | See work, the queue, the backlog, events, the garden, and configuration.                                                             | yes     | yes           | yes     |
| `transcript:read` | project | Read what a worker saw and did, the analytics drawn from it, and [what sentinels said](./sentinel-access.md#read-its-conversations). | no      | yes           | yes     |
| `chunk:ingest`    | project | Put work forward: ingest a chunk, or create a work item.                                                                             | no      | yes           | yes     |
| `chunk:control`   | project | Promote, pause, resume, requeue, restart, stop, complete, edit, and group work, and run a routine now.                               | no      | yes           | yes     |
| `question:answer` | project | Answer a question a worker asked.                                                                                                    | no      | yes           | yes     |
| `gate:resolve`    | project | Decide an open gate.                                                                                                                 | no      | yes           | yes     |
| `queue:reorder`   | project | Change the order of the queue and the backlog.                                                                                       | no      | yes           | yes     |
| `garden:triage`   | project | Accept, pass on, and edit garden proposals, and settle findings.                                                                     | no      | yes           | yes     |
| `routine:edit`    | project | Change routines and the scopes they sweep.                                                                                           | no      | no            | yes     |
| `cadence:edit`    | project | Change cadences.                                                                                                                     | no      | no            | yes     |
| `link:edit`       | project | Change or remove a project's links to work sources and repositories; held tenant-wide, add one.                                      | no      | no            | yes     |
| `project:edit`    | project | Change a project's own settings; held tenant-wide, create a project.                                                                 | no      | no            | yes     |
| `user:manage`     | project | Grant and revoke roles; held tenant-wide, invite members and define roles.                                                           | no      | no            | yes     |
| `graph:edit`      | tenant  | Change graphs.                                                                                                                       | no      | no            | yes     |
| `config:edit`     | tenant  | Change forges, credentials, secrets, work sources, repositories, urgencies, and settings.                                            | no      | no            | yes     |
| `runner:add`      | tenant  | Add a host or a runner, place a runner under a host, or renew either's token.                                                        | no      | no            | yes     |
| `runner:pause`    | tenant  | Pause and resume a runner.                                                                                                           | no      | no            | yes     |
| `runner:retire`   | tenant  | Retire and reinstate runners and hosts, and revoke their tokens.                                                                     | no      | no            | yes     |
| `analytics:admin` | tenant  | Rebuild analytics.                                                                                                                   | no      | no            | yes     |
| `sentinel:edit`   | tenant  | Define, change, pause, resume, wake, and remove sentinels.                                                                           | no      | no            | yes     |

With `fleet:view` anywhere, use `winter hub verb list` (`GET /api/verbs`) to check the vocabulary. With `user:manage`
anywhere, use `winter hub role list` or `winter hub role show contributor` to check the tenant's current bundles.

### What a project member sees

Give someone the default `guest` role only in `docs` and they see that project's work, queue, backlog and chunk events.
Choosing All projects on the board or leaving the CLI unfiltered does not reveal other projects. They cannot read
transcripts, inspect tenant-wide runner events or [sign in to a runner](./human-auth.md#who-may-sign-in-to-a-runner).
Even a grant in every project is not a tenant grant.

### Managing members

A tenant's members are managed by user id, in the tenant the call acts in:

| Verb                                       | Route                           | Needs                                    |
| ------------------------------------------ | ------------------------------- | ---------------------------------------- |
| `winter hub member list`                   | `GET /api/members`              | `user:manage`                            |
| `winter hub member grant <user_id> <role>` | `PUT /api/members/{user_id}`    | `user:manage`, or `membership:grant-any` |
| `winter hub member revoke <user_id>`       | `DELETE /api/members/{user_id}` | `user:manage`, or `membership:grant-any` |

`grant` sets the tenant role. A tenant manager grants only to existing members; invite newcomers. A hub administrator
can grant directly. A manager cannot change their own grant or remove the last tenant `admin`. **An unqualified revoke
removes the membership**, including project grants. Before you remove someone, decide who
[takes over their work](./accountable-people.md#hand-work-over). On the board use Settings → Members. The deprecated
`GET /api/users` and `POST /api/users/{user_id}/role` answer until 0.9, over the members of the request's tenant only.

### Granting in one area

Turn on the hub flag `project-access` (off by default) for project grants, custom roles and revoking just the tenant
grant. You need `user:manage` and the verbs you give or take in that area. Project managers see only grants in projects
they manage and the members holding them. A project manager can use an existing member's exact username in Settings →
Members, then choose the project and role.

| Task                           | CLI                                                            |
| ------------------------------ | -------------------------------------------------------------- |
| Check who has grants in `docs` | `winter hub member list --project docs`                        |
| Set the member's role there    | `winter hub member grant <user_id> contributor --project docs` |
| Remove just that project grant | `winter hub member revoke <user_id> --project docs`            |
| Remove just the tenant grant   | `winter hub member revoke <user_id> --tenant-role`             |

### Defining and moving roles

With `project-access` on and `user:manage` across the tenant, open Settings → Roles. Create a role by choosing verbs, or
edit its verbs for all holders. You must hold each verb you add or remove across the tenant. The built-in `admin` always
carries every tenant verb and cannot be edited or deleted.

For example, create a reading role, then let its holders read transcripts:

```sh
winter hub role create Reader --verb fleet:view
winter hub role edit Reader --add transcript:read
```

To retire Reader, inspect its holders in Roles. Choose a replacement role and **Move holders**, or run
`winter hub role move Reader contributor`. Check the replacement first: this example also lets readers control work. The
move replaces the role for members, [automation identities](./automation-identities.md) and live invitations in their
existing areas. If any holder cannot move, none move. Once the role has no holders, remove it with
`winter hub role delete Reader`.

## Invitations

An invitation lets one email address into one tenant with one role. It is how a person the hub does not know yet gets
in, since sign-in is invite-only ([human-auth.md](./human-auth.md#who-may-sign-in)).

| Verb                                                                          | Route                                               |
| ----------------------------------------------------------------------------- | --------------------------------------------------- |
| `winter hub invite create --email <address> --role <role> [--expires <days>]` | `POST /api/invitations`                             |
| `winter hub invite list`                                                      | `GET /api/invitations`                              |
| `winter hub invite revoke <invitation_id>`                                    | `POST /api/invitations/{invitation_id}/revocations` |

Each takes `user:manage` in the tenant, or `membership:grant-any` in any tenant.

All invitation controls in Settings → Members require `project-access`. With the flag off, use the CLI to invite someone
to a tenant-wide built-in role, list invitations or revoke one.

The CLI also requires `project-access` to invite into one project, choose a custom role or edit an invitation. For
example, `winter hub invite create --email alice@example.org --role guest --project docs` gives a new member access only
in `docs`. With the flag on, `winter hub invite edit <invitation_id> --role contributor` changes a live invitation's
role without changing its area.

**Issuing** one names the address, the role and how many whole days it stays live: 7 by default, 1 to 30. The CLI prints
its link, `<hub_url>/invite/<token>`. The link is shown that once: the hub keeps only a hash of the token, so it cannot
be shown again, and the hub sends no mail — hand the link to the person yourself.

**Listing** shows every invitation of the tenant, oldest first, with its state — live, accepted and by whom, expired, or
revoked — and who issued it. It never shows a link.

**Revoking** a live or expired invitation stops its link admitting anyone. An invitation the tenant does not hold
answers `404`; one already accepted or revoked answers `409`, and an accepted one stays accepted.

**Accepting.** The person opens the link and signs in from the page it shows. The sign-in is admitted only when an
address the sign-in provider vouches for matches the invited address, ignoring case. It then grants the membership and
lands the person in the tenant. A link admits once. [human-auth.md](./human-auth.md#who-may-sign-in) owns what the
person sees when an invitation is refused.

## Naming the tenant a call acts in

The hub settles the tenant of each call by the first rule that applies:

1. A runner's bearer token names its runner's tenant. A tenant header naming another answers `400`.
2. The `X-Winter-Tenant: <tenant_id>` header names it. The deprecated `X-Blizzard-Tenant` is accepted until 0.9; both
   naming different tenants answers `409`. A tenant that does not exist, one that is closed, and one the caller holds no
   membership in all answer the same `404`.
3. The caller's only membership settles it.
4. Otherwise the call answers `409 tenant_required`.

A signed-in person with no membership at all answers `404` on every tenant route. Under `auth.mode = "none"` the header
names the tenant, or else the hub's only open tenant serves.

The CLI keeps no saved tenant. Every verb that acts in a tenant takes `--tenant <tenant_id>`, by id, never by name, and
sends it as the header. `WH_TENANT` in the shell stands in for the flag, as `WH_URL` does for `--hub-url`, and
`--tenant` overrides it. Without either, a person with one membership acts there; a person with several gets the verb's
refusal and a list of their tenants, ids beside names, to pick from. The hub-level verbs — `tenant`, `admin`,
`graph sync`, `egress`, `traces` and `rotate-signing-key` — take no `--tenant`.

The board settles the tenant once, at sign-in, before any page renders. A person with one membership is placed in it;
one with several picks from a list, the last choice remembered; one with none sees only *You don't have access to
anything here yet. Reach out to your administrator for access.* Someone with several switches tenants from the sidebar's
tenant switcher, or on a phone from the title bar menu ([board.md](./board.md#on-a-phone)).

## A runner belongs to one tenant

A runner belongs to the tenant it was added in, for as long as it exists. `winter hub runner add --tenant <tenant_id>`
or `winter-fleet runner init --tenant <tenant_id>` adds it there, by id; without the flag the operator's only tenant is
used. Its token names that tenant on every fleet call, and it never moves: to serve another tenant, set up a new runner
from a fresh directory. [runner-auth.md](./runner-auth.md#adding-a-runner) owns adding one. Deleting the tenant refuses
its runners' tokens.

## Exports are the hub's

The fact-egress and trace exports are one stream for every tenant: one directory and one cursor per dataset, one trace
endpoint. Operating them takes `export:admin`. Each egress row names its tenant
([egress.md](./egress.md#upgrading-to-tenants)).

## One forge repository, one annotating tenant

Annotate a given forge repository from one tenant only: the hub does not coordinate two tenants whose work sources
annotate the same repository ([work-sources.md](./work-sources.md#forge-status-labels-annotate)).
