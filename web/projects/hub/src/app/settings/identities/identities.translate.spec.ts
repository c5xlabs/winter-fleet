import { fromIdentity, identityBody, identityRefusal } from './identities.translate';

describe('Identity translation', () => {
  it('keeps the grant’s project id when narrowing the role', () => {
    const row = fromIdentity({
      identity_id: 'id', name: 'Build', usable: false, used_by: [],
      grant: {
        area: { kind: 'project', project_id: 'prj_1', name: 'Winter' },
        role: { role_id: 'r1', name: 'Contributor' }, assignable_role_ids: ['r2'], revocable: true,
      },
    });
    expect(identityBody({ ...row, roleId: 'r2' })).toEqual({
      name: 'Build', role_id: 'r2', area: { kind: 'project', project_id: 'prj_1' },
    });
  });

  it('names every use reported at removal time', () => {
    expect(identityRefusal({
      type: 'urn:blizzard:problem:identity-in-use',
      users: [{ kind: 'key', id: 'a', name: 'Build' }, { kind: 'key', id: 'b', name: 'Deploy' }],
    })).toMatchObject({ detail: 'Still used by key: Build, key: Deploy.' });
  });
});
