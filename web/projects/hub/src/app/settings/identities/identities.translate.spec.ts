import { fromIdentity, identityPatch, identityRefusal } from './identities.translate';

describe('Identity translation', () => {
  it('sends only fields changed since editing began', () => {
    const row = fromIdentity({
      identity_id: 'id', name: 'Build', usable: false, used_by: [],
      grant: {
        area: { kind: 'project', project_id: 'prj_1', name: 'Winter' },
        role: { role_id: 'r1', name: 'Contributor' }, assignable_role_ids: ['r2'], revocable: true,
      },
    });
    const draft = { ...row, original: row };
    expect(identityPatch({ ...draft, name: ' Release ' })).toEqual({ name: 'Release' });
    expect(identityPatch({ ...draft, roleId: 'r2' })).toEqual({ role_id: 'r2' });
    expect(identityPatch({ ...draft, projectId: '' })).toEqual({ area: { kind: 'tenant' } });
  });

  it('names every use reported at removal time', () => {
    expect(identityRefusal({
      type: 'urn:blizzard:problem:identity-in-use',
      users: [{ kind: 'key', id: 'a', name: 'Build' }, { kind: 'key', id: 'b', name: 'Deploy' }],
    })).toMatchObject({ detail: 'Still used by key: Build, key: Deploy.' });
  });
});
