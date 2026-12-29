import { errorMessage } from 'fleet/core';
import type { Role, RoleChange } from './roles.domain';

export interface Column extends Role {
  readonly pending: boolean;
}

export function columns(roles: readonly Role[], pending: readonly RoleChange[]): Column[] {
  return roles.map(role => {
    const change = pending.find(item => item.kind !== 'create' && item.role.id === role.id);
    const column = { ...role, pending: !!change };
    if (change?.kind === 'rename') return { ...column, name: change.name };
    if (change?.kind !== 'toggle') return column;
    const verbs = role.verbs.filter(verb => verb !== change.verb);
    return { ...column, verbs: change.checked ? [...verbs, change.verb] : verbs };
  });
}

export function changeFailure(error: unknown): string | null {
  return error ? errorMessage(error, 'Failed to change the role.') : null;
}

export function creatingRole(changes: readonly RoleChange[]): boolean {
  return changes.some(change => change.kind === 'create');
}
