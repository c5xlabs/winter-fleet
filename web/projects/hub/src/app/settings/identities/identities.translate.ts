import type { IdentityCreateRequest, IdentityView, UseRef } from 'fleet/hub-api';
import type { AutomationIdentity, IdentityDraft } from './identities.domain';

function describeUse(user: UseRef): string {
  return `${user.kind}: ${user.name}`;
}

export function fromIdentity(row: IdentityView): AutomationIdentity {
  const { role, area, assignable_role_ids, revocable } = row.grant;
  return {
    id: row.identity_id, name: row.name, roleId: role.role_id, role: role.name,
    projectId: area.project_id ?? '',
    area: area.kind === 'tenant' ? 'Whole tenant' : area.name ?? area.slug ?? area.project_id ?? '',
    users: row.used_by.map(describeUse), assignable: assignable_role_ids, revocable,
  };
}

export function identityBody(draft: IdentityDraft): IdentityCreateRequest {
  return {
    name: draft.name.trim(),
    role_id: draft.roleId,
    area: draft.projectId ? { kind: 'project', project_id: draft.projectId } : { kind: 'tenant' },
  };
}

export function identityPatch(draft: IdentityDraft & { id: string }): Partial<IdentityCreateRequest> {
  const { original } = draft;
  const body = identityBody(draft);
  return {
    ...(body.name !== original.name && { name: body.name }),
    ...(draft.roleId !== original.roleId && { role_id: body.role_id }),
    ...(draft.projectId !== original.projectId && { area: body.area }),
  };
}

export function identityRefusal(error: unknown): unknown {
  if (error && typeof error === 'object' && 'type' in error && error.type === 'urn:blizzard:problem:identity-in-use'
    && 'users' in error && Array.isArray(error.users)) {
    return { ...error, detail: `Still used by ${error.users.map(describeUse).join(', ')}.` };
  }
  return error;
}
