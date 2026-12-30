# Automation identities

An automation identity names a limit on work done for a person. It has one
[role in one area](./tenants.md#members-and-roles). At the start of a step that acts as the identity, the hub keeps only
the verbs that both the accountable person and the identity hold in the same area. The step gets no hub administrator
permissions. The person remains accountable.

For example, a tenant-wide contributor running as a project guest can read that project's work but cannot promote it or
read another project's work. Giving the identity a wider role cannot restore a verb the person lost.

## Manage an identity

Turn on the hub flag `project-access` for Settings → Identities and the identity commands. To create an identity, choose
a name, role and area. You need `user:manage` and the role's verbs in that area. To move or change it, you need them on
both sides of the change.

```sh
winter hub identity create Reporter --role guest --project docs
winter hub identity list
winter hub identity show Reporter
```

Omitting `--project` at creation gives the identity a tenant-wide grant. Use
`winter hub identity edit Reporter --project guides` to move it. Before running `winter hub identity delete Reporter`,
change anything still using it. The hub refuses deletion and lists the uses while any remain.

## Choose who runs a cadence

With `agent-access` on, set `run_as: Reporter` in the cadence's [configuration document](./config-documents.md). You
must hold every verb of the identity in its area as well as the
[verbs to change the cadence](./config-documents.md#who-may-apply). Choosing an identity never grants the person its
role.
