import type { AutomationIdentity } from './identities.domain';

export function identity(overrides: Partial<AutomationIdentity> = {}): AutomationIdentity {
  return {
    id: 'id_1', name: 'Release helper', projectId: 'prj_1', area: 'Winter', roleId: 'r1', role: 'Contributor',
    users: [], assignable: ['r1', 'r2'], revocable: true, ...overrides,
  };
}
