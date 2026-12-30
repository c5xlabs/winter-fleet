import { openUnknown } from 'fleet/core';
import type { hubApi } from 'fleet/hub-api';
import type { KeyChoices, KeyGrant, KeyIdentity, KeyView, NewKey } from './keys.domain';

function grant(role: hubApi.RoleRef, area: hubApi.GrantAreaRef): KeyGrant {
  return {
    kind: 'person', roleId: role.role_id, role: role.name,
    area: area.kind === 'tenant' ? 'Whole tenant' : area.name ?? area.slug ?? area.project_id ?? area.kind,
    projectId: area.project_id ?? null,
  };
}

function identity(row: hubApi.IdentityKeyView): KeyIdentity {
  return { kind: 'identity', identityId: row.identity_id, name: row.name };
}

export function fromChoices(row: hubApi.KeyChoices): KeyChoices {
  return {
    grants: row.roles.flatMap(({ role, areas }) => areas
      .filter(area => area.kind === 'tenant' || (area.kind === 'project' && !!area.project_id))
      .map(area => grant(role, area))),
    identities: row.identities.map(identity),
    defaultDays: row.default_days, longestDays: row.longest_days,
  };
}

function state(word: string): KeyView['state'] {
  switch (word) {
    case 'live': case 'expiring-soon': case 'expired': case 'ended': return word;
    default: return openUnknown(word);
  }
}

export function fromKey(row: hubApi.KeyView): KeyView {
  const actor = row.acts_as;
  return {
    id: row.key_id, name: row.name, hint: row.hint, person: row.person.name,
    actsAs: actor.kind === 'identity' ? identity(actor) : grant(actor.role, actor.area),
    createdAt: row.created_at, expiresAt: row.expires_at, lastUsedAt: row.last_used_at, state: state(row.state),
  };
}

export function keyBody(draft: NewKey): hubApi.NewKey {
  const actor = draft.actsAs;
  return {
    name: draft.name, expires_in_days: draft.expiresInDays, replaces: draft.replaces,
    acts_as: actor.kind === 'identity' ? { kind: 'identity', identity_id: actor.identityId } : {
      kind: 'person', role_id: actor.roleId,
      area: actor.projectId ? { kind: 'project', project_id: actor.projectId } : { kind: 'tenant' },
    },
  };
}
