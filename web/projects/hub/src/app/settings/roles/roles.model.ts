import { errorMessage, openWord } from 'fleet/core';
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

export function holds(role: Role, raw: string): boolean {
  return role.verbs.some(verb => openWord(verb) === raw);
}

export interface Failure {
  key: string;
  message: string;
  refusals: readonly string[];
}

export function clearFailure(items: readonly Failure[], change: RoleChange): Failure[] {
  const key = actionKey(change);
  return items.filter(item => item.key !== key);
}

function actionKey(change: RoleChange): string {
  if (change.kind === 'create') return 'create';
  const action = change.kind === 'toggle' ? change.verb : change.kind;
  return `${action}/${change.role.id}`;
}

export function changeFailure(change: RoleChange, error: unknown, refusals: string[]): Failure {
  const action = change.kind === 'toggle' ? change.verb : change.kind;
  const name = change.kind === 'create' ? change.name : change.role.name;
  const message = `${name} (${action}): ${errorMessage(error, 'Failed to change the role.')}`;
  return { key: actionKey(change), message, refusals };
}

export function creatingRole(changes: readonly RoleChange[]): boolean {
  return changes.some(change => change.kind === 'create');
}
