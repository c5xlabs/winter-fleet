import type { Verb } from './roles.domain';
import type { Column } from './roles.model';

export const verbs: Verb[] = [
  { verb: 'fleet:view', area: 'project', help: 'See work in the project.' },
  { verb: 'user:manage', area: 'project', help: 'Manage access.' },
  { verb: 'runner:add', area: 'tenant', help: 'Register runners for the tenant.' },
];

export function manyRoles(): Column[] {
  return Array.from({ length: 18 }, (_, index) => ({
    id: `role-${index}`, name: index ? `Project reviewer ${index}` : 'admin', admin: index === 0,
    revision: 4, pending: false, verbs: index ? ['fleet:view'] : verbs.map(item => item.verb),
    editable: index ? ['fleet:view', 'user:manage'] : [],
    holders: ['members: Ada · Winter', 'keys: build · tenant'],
  }));
}
