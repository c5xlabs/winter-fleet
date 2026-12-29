import { session } from '../../core/auth/session.builders';
import { project } from '../../core/project.builders';
import { identity } from './identities.builders';
import { availableRoles, managedAreas } from './identities.domain';

describe('Identity grants', () => {
  it('only offers projects the viewer manages, excluding projects they can merely see', () => {
    const viewer = session({ reach: { tenant: [], projects: { prj_1: ['user:manage'], other: ['fleet:view'] } } });
    expect(managedAreas(viewer, [project(), project({ project_id: 'other' })]))
      .toEqual([{ value: 'prj_1', label: 'Winter' }]);
  });

  it('uses the grant’s assignable roles in its own area', () => {
    const roles = [{ value: 'r1', label: 'Contributor' }, { value: 'r2', label: 'Guest' }];
    expect(availableRoles(roles, identity({ assignable: ['r2'] }), 'prj_1')).toEqual([roles[1]]);
  });
});
