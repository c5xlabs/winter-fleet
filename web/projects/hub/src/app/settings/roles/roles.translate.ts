import { openUnknown } from 'fleet/core';
import { permissionOf, permissionsOf } from '../../core/auth/session.translate';
import type { hubApi } from 'fleet/hub-api';
import type { Role, RoleChange, Verb } from './roles.domain';

export function fromRole(row: hubApi.RoleView): Role {
  const holders = row.holders;
  return {
    id: row.role_id, name: row.name, admin: row.builtin === 'admin', revision: row.revision,
    verbs: row.verbs.map(raw => permissionOf(raw) ?? openUnknown(raw)), editable: permissionsOf(row.editable),
    holders: holders === null ? null : (['members', 'identities', 'keys', 'invitations'] as const)
      .flatMap(kind => holders[kind].map(({ name, area }) =>
        `${kind}: ${name} · ${area.kind === 'tenant' ? 'tenant' : area.name ?? area.slug ?? area.project_id ?? area.kind}`)),
  };
}

export function fromVerb(row: hubApi.VerbView): Verb {
  return { verb: permissionOf(row.verb) ?? openUnknown(row.verb), help: row.help, area: row.held_in };
}

export function editBody(change: Extract<RoleChange, { kind: 'rename' | 'toggle' }>): hubApi.RoleEditRequest {
  if (change.kind === 'rename') return { name: change.name };
  return change.checked ? { add: [change.verb] } : { remove: [change.verb] };
}

export function holderRefusals(error: unknown): string[] {
  if (!error || typeof error !== 'object' || !('holders' in error) || !Array.isArray(error.holders)) return [];
  return error.holders.map(({ kind, name, project_id, reason }) =>
    `${kind}: ${name} · ${project_id ?? 'tenant'} — ${reason ?? 'still holds this role'}`);
}
