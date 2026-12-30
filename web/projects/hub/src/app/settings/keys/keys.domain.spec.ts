import { keyChoiceId, keyStatus, type KeyGrant } from './keys.domain';

describe('Key choices', () => {
  it('distinguishes the same role across areas even when labels coincide', () => {
    const grant: KeyGrant = { kind: 'person', roleId: '1', role: 'Reader', area: 'Fleet', projectId: '2' };
    expect(keyChoiceId(grant)).not.toBe(keyChoiceId({ ...grant, projectId: null }));
  });

  it('preserves unfamiliar states without offering live-key actions', () => {
    expect(keyStatus({ kind: 'unknown', raw: 'suspended' })).toMatchObject({ label: 'suspended', active: false });
  });
});
